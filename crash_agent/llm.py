"""모델 제공자 계층: Claude(Anthropic)와 Gemini(Google)를 같은 인터페이스로 감싼다.

에이전트 루프(agent.py)는 이 인터페이스만 쓴다.
- 대화 이력(history)은 제공자 고유 형식의 JSON 리스트로 저장한다 (재개용 체크포인트).
- step(): 한 번 모델을 호출해 Turn(텍스트, 도구 호출, 종료 사유, 토큰, 비용)을 돌려준다.
- append_*(): 이력에 모델 응답 / 도구 결과 / 사용자 텍스트를 붙인다.
- structured(): JSON 스키마를 강제하는 구조화 출력 (검토, 리포트 복구).

제공자는 모델 이름으로 고른다: "gemini-"로 시작하면 Gemini, 아니면 Claude.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .config import FALLBACK_MODELS, GEMINI_FREE_TIER, UE_DOC_DOMAINS, cost_of, gemini_cost


class LLMError(Exception):
    """재시도 후에도 실패한 API 오류. 실행은 stopped가 되고 이어서 실행할 수 있다."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Turn:
    # stop: "tool_use" | "end" | "refusal" | "max_tokens" | "pause" | "malformed"
    stop: str
    text: str
    tool_calls: list[ToolCall]
    raw: Any  # 이력에 그대로 붙일 제공자 고유 형식
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    server_events: list[dict] = field(default_factory=list)  # Claude web_search 기록
    retries: int = 0  # 429·5xx로 재시도한 횟수 (병목 확인용)


@dataclass
class Usage:
    model: str
    tokens_in: int
    tokens_out: int
    cost: float
    retries: int = 0


def provider_for(model: str) -> "Provider":
    return GeminiProvider() if model.startswith("gemini-") else AnthropicProvider()


class Provider:
    name = "base"
    supports_web_search = False

    def start(self, text: str) -> list[dict]:
        raise NotImplementedError

    def step(self, model: str, system: str, history: list[dict], specs: list[dict], effort: str) -> Turn:
        raise NotImplementedError

    def append_assistant(self, history: list[dict], turn: Turn) -> None:
        raise NotImplementedError

    def pending_tool_calls(self, history: list[dict]) -> list[ToolCall] | None:
        """마지막 메시지가 모델 응답이면 그 안의 도구 호출(없으면 [])을, 아니면 None."""
        raise NotImplementedError

    def append_tool_results(self, history: list[dict], results: list[tuple[ToolCall, dict, bool]]) -> None:
        raise NotImplementedError

    def append_user_text(self, history: list[dict], text: str) -> None:
        raise NotImplementedError

    def structured(self, model: str, system: str, text: str, schema: dict) -> tuple[dict | None, Usage]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------
_anthropic_client = None


def anthropic_client():
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic

        _anthropic_client = anthropic.Anthropic()  # ANTHROPIC_API_KEY
    return _anthropic_client


def _claude_tokens_in(usage) -> int:
    """Gemini의 prompt_token_count와 비교할 수 있게 캐시 쓰기·읽기 토큰까지 합친 전체 입력 토큰."""
    return sum((getattr(usage, k, 0) or 0) for k in
               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


class AnthropicProvider(Provider):
    name = "anthropic"
    supports_web_search = True

    @staticmethod
    def _create(model: str, **kw):
        """폴백을 지원하는 모델은 서버 측 거절 폴백("default")을 켠다."""
        if model in FALLBACK_MODELS:
            return anthropic_client().beta.messages.create(
                model=model, betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
        return anthropic_client().messages.create(model=model, **kw)

    @staticmethod
    def _tools(specs: list[dict]) -> list[dict]:
        out = [{**s, "strict": True} for s in specs]
        # 문서 검색: 서버 측 도구, 허용 도메인만 (= PRD의 search_ue_docs)
        out.append({"type": "web_search_20260318", "name": "web_search", "max_uses": 3,
                    "allowed_domains": UE_DOC_DOMAINS})
        return out

    def start(self, text):
        return [{"role": "user", "content": text}]

    def step(self, model, system, history, specs, effort):
        import anthropic

        try:
            resp = self._create(model, max_tokens=16000, system=system, tools=self._tools(specs),
                                messages=history, output_config={"effort": effort},
                                cache_control={"type": "ephemeral"})
        except anthropic.APIError as e:  # SDK가 기본 2회 재시도한 뒤
            raise LLMError(f"{e.__class__.__name__}: {e}") from e

        stop = {"tool_use": "tool_use", "end_turn": "end", "refusal": "refusal",
                "max_tokens": "max_tokens", "pause_turn": "pause"}.get(resp.stop_reason, "end")
        calls = [ToolCall(b.id, b.name, b.input) for b in resp.content if b.type == "tool_use"]
        if calls and stop == "end":
            stop = "tool_use"
        return Turn(
            stop=stop,
            text=" ".join(b.text for b in resp.content if b.type == "text").strip(),
            tool_calls=calls,
            raw=[b.model_dump(exclude_none=True) for b in resp.content],  # thinking 블록도 그대로 보존
            model=resp.model,
            tokens_in=_claude_tokens_in(resp.usage),
            tokens_out=resp.usage.output_tokens,
            cost=cost_of(resp.model, resp.usage),
            server_events=self._server_events(resp.content),
        )

    @staticmethod
    def _server_events(content) -> list[dict]:
        queries = {b.id: b.input for b in content if b.type == "server_tool_use"}
        events = []
        for b in content:
            if b.type != "web_search_tool_result":
                continue
            if isinstance(b.content, list):
                events.append({"input": queries.get(b.tool_use_id, {}),
                               "output": [{"title": r.title, "url": r.url} for r in b.content][:5], "error": None})
            else:  # 오류는 예외가 아니라 결과 객체로 온다
                events.append({"input": queries.get(b.tool_use_id, {}), "output": None,
                               "error": getattr(b.content, "error_code", "unknown")})
        return events

    def append_assistant(self, history, turn):
        history.append({"role": "assistant", "content": turn.raw})

    def pending_tool_calls(self, history):
        if not history or history[-1]["role"] != "assistant":
            return None
        return [ToolCall(b["id"], b["name"], b["input"]) for b in history[-1]["content"] if b.get("type") == "tool_use"]

    def append_tool_results(self, history, results):
        # 여러 tool_result는 반드시 한 user 메시지에 모아서 보낸다
        history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": json.dumps(out, ensure_ascii=False),
             "is_error": is_err} for c, out, is_err in results]})

    def append_user_text(self, history, text):
        history.append({"role": "user", "content": text})

    def structured(self, model, system, text, schema):
        import anthropic

        try:
            resp = anthropic_client().messages.create(
                model=model, max_tokens=8000, system=system,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": text}])
        except anthropic.APIError as e:
            raise LLMError(f"{e.__class__.__name__}: {e}") from e
        usage = Usage(resp.model, _claude_tokens_in(resp.usage), resp.usage.output_tokens, cost_of(resp.model, resp.usage))
        if resp.stop_reason in ("refusal", "max_tokens"):
            return None, usage
        return json.loads(next(b.text for b in resp.content if b.type == "text")), usage


# ---------------------------------------------------------------------------
# Gemini (google-genai, generate_content)
# 주의: 무료 등급에서는 Google 검색 그라운딩을 쓸 수 없어 문서 검색 도구가 없다.
# ---------------------------------------------------------------------------
_gemini_client = None


def gemini_client():
    global _gemini_client
    if _gemini_client is None:
        from google import genai

        _gemini_client = genai.Client()  # GEMINI_API_KEY 또는 GOOGLE_API_KEY
    return _gemini_client


_RETRYABLE = {429, 500, 502, 503, 504}
_EFFORT_TO_THINKING_LEVEL = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}


class GeminiProvider(Provider):
    name = "gemini"
    supports_web_search = False

    @classmethod
    def _call(cls, **kw) -> tuple[Any, int]:
        """429(무료 한도)·5xx는 지수 백오프로 최대 3회 재시도 (PRD 4.3). (응답, 재시도 횟수)를 돌려준다."""
        from google.genai import errors

        last = None
        for attempt in range(4):
            try:
                return gemini_client().models.generate_content(**kw), attempt
            except errors.APIError as e:
                last = e
                if "PerDay" in str(e):
                    # 일일 한도는 기다려도 풀리지 않는다. 재시도로 시간 한도만 쓰지 말고 바로 멈춘다 (F11).
                    raise LLMError("Gemini 무료 등급 일일 요청 한도를 모두 썼어요. 한도가 초기화된 뒤 '이어서 실행'하세요.") from e
                if getattr(e, "code", None) not in _RETRYABLE or attempt == 3:
                    break
                time.sleep(cls._retry_wait(e, attempt))
        raise LLMError(f"Gemini {getattr(last, 'code', '')}: {last}")

    @staticmethod
    def _retry_wait(e, attempt: int) -> float:
        """서버가 429 응답에 retryDelay(예: '36s')를 주면 그만큼 기다린다. 없으면 지수 백오프.

        무료 등급 분당 한도는 30~50초 뒤에 풀리는데, 고정 백오프(4·8·16초)는 그 전에 재시도를
        다 써 버려 실행이 중단됐다 (eval/failure_log.md F10).
        """
        m = re.search(r"retryDelay['\"]?\s*:\s*['\"](\d+(?:\.\d+)?)s", str(e))
        if m:
            return min(60.0, float(m.group(1)) + 1)
        return min(30.0, 4 * 2 ** attempt)

    @staticmethod
    def _usage(resp) -> tuple[int, int]:
        u = resp.usage_metadata
        if u is None:
            return 0, 0
        out = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
        return u.prompt_token_count or 0, out

    def start(self, text):
        return [{"role": "user", "parts": [{"text": text}]}]

    def step(self, model, system, history, specs, effort):
        from google.genai import types

        thinking_level = _EFFORT_TO_THINKING_LEVEL.get(effort)
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=s["name"], description=s["description"],
                                          parameters_json_schema=s["input_schema"]) for s in specs])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            max_output_tokens=16000,
            thinking_config=types.ThinkingConfig(thinking_level=thinking_level) if thinking_level else None,
        )
        resp, retries = self._call(model=model, contents=[types.Content.model_validate(h) for h in history], config=config)
        tin, tout = self._usage(resp)
        cost = 0.0 if GEMINI_FREE_TIER else gemini_cost(model, tin, tout)

        cand = resp.candidates[0] if resp.candidates else None
        reason = cand.finish_reason.name if cand and cand.finish_reason else "BLOCKED"
        content = cand.content if cand else None
        parts = (content.parts or []) if content else []
        calls = [ToolCall(p.function_call.id or f"call_{uuid.uuid4().hex[:8]}", p.function_call.name,
                          dict(p.function_call.args or {}))
                 for p in parts if p.function_call]
        # id가 비어 있던 호출은 생성한 id를 이력에도 넣어 결과와 짝을 맞춘다
        raw = None
        if content is not None:
            raw = content.model_dump(mode="json", exclude_none=True)
            i = 0
            for p in raw.get("parts", []):
                if "function_call" in p:
                    p["function_call"]["id"] = calls[i].id
                    i += 1

        if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "BLOCKED"):
            stop = "refusal"
        elif reason == "MAX_TOKENS":
            stop = "max_tokens"
        elif reason in ("MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "MALFORMED_RESPONSE"):
            stop = "malformed"
        else:
            stop = "tool_use" if calls else "end"
        text = " ".join(p.text for p in parts if p.text and not p.thought).strip()
        return Turn(stop=stop, text=text, tool_calls=calls, raw=raw, model=model,
                    tokens_in=tin, tokens_out=tout, cost=cost, retries=retries)

    def append_assistant(self, history, turn):
        # 모델 응답 Content를 통째로 붙인다 (thought_signature 보존 필수)
        history.append(turn.raw or {"role": "model", "parts": [{"text": turn.text or "(빈 응답)"}]})

    def pending_tool_calls(self, history):
        if not history or history[-1].get("role") != "model":
            return None
        return [ToolCall(p["function_call"]["id"], p["function_call"]["name"], p["function_call"].get("args") or {})
                for p in history[-1].get("parts", []) if "function_call" in p]

    def append_tool_results(self, history, results):
        history.append({"role": "user", "parts": [
            {"function_response": {"id": c.id, "name": c.name, "response": out}} for c, out, _ in results]})

    def append_user_text(self, history, text):
        # 연속된 user 턴은 하나로 합친다 (도구 결과 바로 뒤의 검토 피드백 등)
        if history and history[-1].get("role") == "user":
            history[-1].setdefault("parts", []).append({"text": text})
        else:
            history.append({"role": "user", "parts": [{"text": text}]})

    def structured(self, model, system, text, schema):
        from google.genai import types

        resp, retries = self._call(model=model, contents=text, config=types.GenerateContentConfig(
            system_instruction=system, response_mime_type="application/json",
            response_json_schema=schema, max_output_tokens=8000))
        tin, tout = self._usage(resp)
        usage = Usage(model, tin, tout, 0.0 if GEMINI_FREE_TIER else gemini_cost(model, tin, tout),
                      retries=retries)
        try:
            return json.loads(resp.text), usage
        except (TypeError, ValueError):
            return None, usage
