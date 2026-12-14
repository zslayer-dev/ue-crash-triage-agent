"""에이전트 루프와 오케스트레이션 (PRD 5).

상태 머신:
  queued -> investigating -> reviewing -> awaiting_approval -> (app.py) done | rejected
  어느 단계에서든 -> failed | stopped

재개: 단계마다 대화 이력을 runs.messages_json에 저장한다. run()을 다시 부르면
마지막 체크포인트부터 이어서 진행한다. 마지막 메시지가 결과를 못 받은 도구 호출이면
그 도구부터 실행한다.

모델 호출은 llm.py의 Provider(Claude / Gemini)를 거친다.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from . import db, llm, prompts, tools
from .config import DEMO_REPO_DIR, AppConfig, Limits
from .log_parser import parse_crash_log

EventFn = Callable[[str], None]


class StopRun(Exception):
    """종료 조건 도달 → stopped (한도를 늘려 이어서 실행 가능)."""


class FailRun(Exception):
    """복구할 수 없는 실패 → failed."""


def _call_key(name: str, args: dict) -> str:
    """반복 감지용 키. reason은 매번 달라지므로 뺀다."""
    core = {k: v for k, v in args.items() if k != "reason"}
    return f"{name}:{json.dumps(core, ensure_ascii=False, sort_keys=True)}"


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------
def run(run_id: str, cfg: AppConfig, on_event: EventFn | None = None) -> str:
    """현재 상태에서 다음 사람 개입 지점이나 종료 상태까지 진행하고 최종 상태를 돌려준다."""
    emit = on_event or (lambda _m: None)
    r = db.get_run(run_id)
    if r is None:
        raise ValueError(f"run {run_id} not found")
    provider = llm.provider_for(cfg.investigator_model)

    try:
        if r["status"] == "queued":
            _start(run_id, r, provider, emit)
        if db.get_run(run_id)["status"] in ("investigating", "stopped"):
            db.update_run(run_id, status="investigating", stop_reason=None)
            _investigate(run_id, cfg, provider, emit)
        if db.get_run(run_id)["status"] == "reviewing":
            _review(run_id, cfg, provider, emit)
            # 검토에서 되돌아간 경우 한 번 더 조사
            if db.get_run(run_id)["status"] == "investigating":
                _investigate(run_id, cfg, provider, emit)
                if db.get_run(run_id)["status"] == "reviewing":
                    _review(run_id, cfg, provider, emit)
    except FailRun as e:
        db.update_run(run_id, status="failed", stop_reason=str(e))
        emit(f"❌ 실패: {e}")
    except StopRun as e:
        db.update_run(run_id, status="stopped", stop_reason=str(e))
        emit(f"⏹ 종료 조건 도달: {e}")
    except llm.LLMError as e:
        # 재시도한 뒤에도 실패. 체크포인트가 남아 있어 이어서 실행 가능.
        db.update_run(run_id, status="stopped", stop_reason=f"API 오류: {e}")
        emit(f"⚠️ API 오류로 멈췄어요. '이어서 실행'으로 재개할 수 있어요: {e}")
    return db.get_run(run_id)["status"]


# ---------------------------------------------------------------------------
# 1. 로그 파싱 (결정적 도구)
# ---------------------------------------------------------------------------
def _start(run_id: str, r: dict, provider: llm.Provider, emit: EventFn) -> None:
    t0 = time.perf_counter()
    parsed = parse_crash_log(r["crash_log"])
    ms = (time.perf_counter() - t0) * 1000
    db.add_step(run_id, "system", "tool", tool_name="parse_crash_log",
                reason="실행 시작 시 자동 파싱", input_={"bytes": len(r["crash_log"])},
                output=parsed, ms=ms)
    db.add_metrics(run_id, ms=ms)
    if not parsed["frames"]:
        db.update_run(run_id, status="failed", parsed_json=json.dumps(parsed, ensure_ascii=False),
                      stop_reason="콜스택을 찾지 못했어요. 크래시 부분([Callstack] 줄) 또는 CrashContext.runtime-xml을 넣어 주세요.")
        emit("❌ 콜스택이 없는 로그예요.")
        return
    if parsed.get("unsymbolicated"):
        db.update_run(
            run_id, status="failed", parsed_json=json.dumps(parsed, ensure_ascii=False),
            stop_reason="콜스택 심볼(함수명·파일:라인)이 해석되지 않은 로그예요(UnknownFunction). "
                        "PDB 심볼 서버나 MinidumpDiagnostics로 심볼을 해석한 뒤 넣어 주세요.",
        )
        emit("❌ 심볼 미해석 로그예요 (PDB 심볼 해석 필요).")
        return
    db.save_messages(run_id, provider.start(prompts.initial_user_message(parsed, r["note"] or "")))
    db.update_run(run_id, status="investigating", parsed_json=json.dumps(parsed, ensure_ascii=False))
    emit(f"🧾 파싱 완료: {parsed['exception']}, 프레임 {len(parsed['frames'])}개")


# ---------------------------------------------------------------------------
# 2~6. 조사 루프
# ---------------------------------------------------------------------------
def _check_limits(run_id: str, limits: Limits, session_start: float, base_ms: float) -> None:
    r = db.get_run(run_id)
    elapsed = base_ms / 1000 + (time.perf_counter() - session_start)
    if r["tool_calls"] >= limits.max_tool_calls:
        raise StopRun(f"도구 호출 {r['tool_calls']}회 (한도 {limits.max_tool_calls})")
    if r["total_cost"] >= limits.max_cost_usd:
        raise StopRun(f"비용 ${r['total_cost']:.3f} (한도 ${limits.max_cost_usd})")
    if elapsed >= limits.max_seconds:
        raise StopRun(f"시간 {elapsed:.0f}초 (한도 {limits.max_seconds:.0f}초)")


def _call_counts(run_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in db.list_steps(run_id):
        if s["agent"] == "investigator" and s["type"] == "tool" and s["tool_name"] not in ("submit_report", "web_search"):
            key = _call_key(s["tool_name"], json.loads(s["input"] or "{}"))
            counts[key] = counts.get(key, 0) + 1
    return counts


def _investigate(run_id: str, cfg: AppConfig, provider: llm.Provider, emit: EventFn) -> None:
    limits = cfg.limits
    specs = tools.tool_specs(cfg.tool_description_version)
    history = db.load_messages(run_id)
    session_start = time.perf_counter()
    base_ms = db.get_run(run_id)["total_ms"]
    nudges = 0

    while True:
        # 재개: 마지막 모델 응답에 결과를 못 받은 도구 호출이 있으면 먼저 실행
        pending = provider.pending_tool_calls(history)
        if pending is not None:
            if not pending:  # 텍스트만 있는 응답 (재개 직후 등)
                provider.append_user_text(history, "계속 진행하세요. 끝났다면 submit_report를 호출하세요.")
                db.save_messages(run_id, history)
                continue
            done = _handle_tool_calls(run_id, cfg, provider, history, pending, emit)
            db.save_messages(run_id, history)
            if done:
                return
            continue

        _check_limits(run_id, limits, session_start, base_ms)

        t0 = time.perf_counter()
        system_prompt = prompts.investigator_system(provider.supports_web_search)
        turn = provider.step(cfg.investigator_model, system_prompt, history, specs, cfg.effort)
        ms = (time.perf_counter() - t0) * 1000
        db.add_step(run_id, "investigator", "llm", reason=turn.text[:2000] or None,
                    output={"stop": turn.stop, "model": turn.model, "retries": turn.retries,
                            "tool_calls": [c.name for c in turn.tool_calls]},
                    tokens_in=turn.tokens_in, tokens_out=turn.tokens_out, cost=turn.cost, ms=ms,
                    error=f"한도 초과 등으로 {turn.retries}회 재시도 후 성공" if turn.retries else None)
        db.add_metrics(run_id, turn.tokens_in, turn.tokens_out, turn.cost, ms)
        if turn.retries:
            emit(f"⏳ 모델 호출 재시도 {turn.retries}회 ({ms / 1000:.0f}초)")
        for ev in turn.server_events:  # Claude 서버 측 web_search
            db.add_step(run_id, "investigator", "tool", tool_name="web_search", reason="(서버 도구) UE 문서 검색",
                        input_=ev["input"], output=ev["output"], error=ev["error"])
            db.add_metrics(run_id, tool_calls=1)
            emit(f"🔎 web_search {ev['input'].get('query', '')!r}" + (f" 실패: {ev['error']}" if ev["error"] else ""))

        if turn.stop in ("max_tokens", "malformed"):
            # 잘리거나 형식이 깨진 응답은 이력에 넣지 않고 다시 요청한다
            provider.append_user_text(history, "응답이 잘렸거나 도구 호출 형식이 잘못됐어요. "
                                               "도구 호출 하나씩, 인자를 짧게 해서 다시 진행하세요.")
            db.save_messages(run_id, history)
            emit(f"↩️ 응답 재요청 ({turn.stop})")
            continue

        if turn.stop == "refusal":
            db.update_run(run_id, status="failed", stop_reason="모델이 요청을 거절했어요 (refusal/safety).")
            emit("❌ 모델 거절")
            return

        provider.append_assistant(history, turn)
        db.save_messages(run_id, history)

        if turn.stop == "pause":  # 서버 도구 진행 중 일시정지 → 그대로 다시 보냄
            continue
        if not turn.tool_calls:
            # 리포트 없이 끝냈다 → 한 번만 재촉하고, 또 그러면 실패
            nudges += 1
            if nudges > 1:
                db.update_run(run_id, status="failed", stop_reason="리포트를 제출하지 않고 끝났어요 (중간 포기).")
                emit("❌ 리포트 없이 종료")
                return
            provider.append_user_text(history, "조사를 마쳤다면 submit_report 도구로 리포트를 제출하세요. "
                                               "아직이라면 도구로 조사를 계속하세요.")
            db.save_messages(run_id, history)
        # 도구 호출이 있으면 다음 반복 맨 위에서 실행된다


def _handle_tool_calls(run_id: str, cfg: AppConfig, provider: llm.Provider, history: list,
                       calls: list[llm.ToolCall], emit: EventFn) -> bool:
    """도구 호출을 실행하고 결과를 이력에 붙인다. 리포트가 제출되면 True."""
    limits = cfg.limits
    counts = _call_counts(run_id)
    results: list[tuple[llm.ToolCall, dict, bool]] = []
    pending_report: tuple[llm.ToolCall, dict, float] | None = None

    for c in calls:
        name, args = c.name, c.args if isinstance(c.args, dict) else {}
        reason = args.get("reason")
        t0 = time.perf_counter()

        if name == "submit_report":
            problems = tools.validate_report(args)
            if problems and tools.markup_leak_fields(args):
                # 대체 경로 (PRD 4.3): 다시 제출하라고 하면 같은 오류가 반복돼서(실측),
                # 구조화 출력으로 필드를 다시 나눈다.
                repaired = _repair_report(run_id, cfg, args, emit)
                if repaired is not None and not tools.validate_report(repaired):
                    args, problems = repaired, []
            if problems:
                r = db.get_run(run_id)
                if r["report_retries"] >= limits.max_report_retries:
                    raise FailRun("리포트 형식 오류가 반복됐어요: " + "; ".join(problems))
                db.update_run(run_id, report_retries=r["report_retries"] + 1)
                out, is_err = {"error": "리포트 검증 실패: " + "; ".join(problems)}, True
                db.add_step(run_id, "investigator", "tool", tool_name=name, reason="최종 리포트 제출",
                            input_=args, output=out, ms=(time.perf_counter() - t0) * 1000,
                            error=out.get("error"))
                results.append((c, out, is_err))
            else:
                # 같은 턴의 다른 도구에서 StopRun이 나도 고아 리포트가 남지 않도록 배치 끝에서 저장한다
                pending_report = (c, args, (time.perf_counter() - t0) * 1000)
                results.append((c, {}, False))
        else:
            key = _call_key(name, args)
            prior = counts.get(key, 0)
            if prior >= limits.max_same_call_repeats:
                raise StopRun(f"같은 호출 반복: {name}")
            if prior >= 1:
                out, is_err = {"error": "이미 같은 입력으로 호출했어요. 이전 결과를 참고하고 다른 방법을 쓰세요."}, True
            else:
                out, is_err = tools.execute(run_id, name, args, repo_dir=cfg.resolved_repo_dir())
            counts[key] = prior + 1
            ms = (time.perf_counter() - t0) * 1000
            db.add_step(run_id, "investigator", "tool", tool_name=name, reason=reason,
                        input_=args, output=out, ms=ms, error=out.get("error") if is_err else None)
            db.add_metrics(run_id, ms=ms, tool_calls=1)
            emit(f"🔧 {name} — {reason or ''}" + (" ⚠️" if is_err else ""))
            results.append((c, out, is_err))

    submitted = False
    if pending_report is not None:
        c, args, ms = pending_report
        report_id = db.save_report(run_id, args)
        out = {"report_id": report_id}
        db.add_step(run_id, "investigator", "tool", tool_name="submit_report", reason="최종 리포트 제출",
                    input_=args, output=out, ms=ms)
        emit(f"📝 리포트 제출: [{args['category']}] {args['summary']}")
        results = [(call, out if call is c else res, is_err) for call, res, is_err in results]
        submitted = True

    provider.append_tool_results(history, results)
    if submitted:
        db.update_run(run_id, status="reviewing" if cfg.use_reviewer else "awaiting_approval")
        if not cfg.use_reviewer:
            rep = db.latest_report(run_id)
            db.update_report(rep["id"], review_verdict="skipped")
    return submitted


def _structured(run_id: str, agent_name: str, reason: str, model: str, system: str, text: str,
                schema: dict, input_=None) -> dict | None:
    """구조화 출력 호출 + trace 기록. 실패하면 None."""
    provider = llm.provider_for(model)
    t0 = time.perf_counter()
    try:
        data, usage = provider.structured(model, system, text, schema)
    except llm.LLMError as e:
        db.add_step(run_id, agent_name, "llm", reason=reason, input_=input_, error=str(e),
                    ms=(time.perf_counter() - t0) * 1000)
        return None
    ms = (time.perf_counter() - t0) * 1000
    db.add_step(run_id, agent_name, "llm", reason=reason, input_=input_, output=data,
                tokens_in=usage.tokens_in, tokens_out=usage.tokens_out, cost=usage.cost, ms=ms,
                error=None if data is not None else "구조화 출력 실패")
    db.add_metrics(run_id, usage.tokens_in, usage.tokens_out, usage.cost, ms)
    return data


def _repair_report(run_id: str, cfg: AppConfig, broken: dict, emit: EventFn) -> dict | None:
    repaired = _structured(
        run_id, "repair", f"리포트 필드 복구 (오염 필드: {', '.join(tools.markup_leak_fields(broken))})",
        cfg.reviewer_model, prompts.REPAIR_SYSTEM, json.dumps(broken, ensure_ascii=False, indent=2),
        tools.report_schema(), input_=broken)
    ok = repaired is not None and not tools.validate_report(repaired)
    emit("🩹 리포트 필드 복구 " + ("성공" if ok else "실패"))
    return repaired


# ---------------------------------------------------------------------------
# 7. 검토 에이전트
# ---------------------------------------------------------------------------
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "notes": {"type": "string"},
    },
    "required": ["verdict", "notes"],
    "additionalProperties": False,
}


def evidence_problems(run_id: str, report: dict) -> list[str]:
    """결정적 검사: evidence가 이번 실행에서 실제로 읽은 범위 안에 있는가 (환각 검출)."""
    ranges = db.list_read_ranges(run_id)
    problems = []
    for ev in report.get("evidence", []):
        path = ev["path"].replace("\\", "/").lstrip("/")
        if not any(p == path and s <= ev["line"] <= e for p, s, e in ranges):
            problems.append(f"{path}:{ev['line']} 는 조사 중 읽지 않은 위치예요.")
    return problems


def _excerpt(report: dict, repo_dir: Path | None = None, radius: int = 6) -> str:
    base = (repo_dir or DEMO_REPO_DIR).resolve()
    parts = []
    for ev in report.get("evidence", [])[:6]:
        p = (base / ev["path"]).resolve()
        if base not in p.parents or not p.exists():
            continue
        lines = Path(p).read_text(encoding="utf-8", errors="replace").splitlines()
        s, e = max(1, ev["line"] - radius), min(len(lines), ev["line"] + radius)
        body = "\n".join(f"{i:>5}: {lines[i - 1]}" for i in range(s, e + 1))
        parts.append(f"### {ev['path']}:{ev['line']}\n```cpp\n{body}\n```")
    return "\n\n".join(parts)


def _review(run_id: str, cfg: AppConfig, provider: llm.Provider, emit: EventFn) -> None:
    rep = db.latest_report(run_id)
    report = rep["body"]
    problems = evidence_problems(run_id, report)

    if problems:
        verdict, notes = "fail", " ".join(problems)
        db.add_step(run_id, "reviewer", "check", reason="근거 위치 결정적 검사", output={"problems": problems})
    else:
        r = db.get_run(run_id)
        data = _structured(
            run_id, "reviewer", "리포트 검토", cfg.reviewer_model, prompts.REVIEWER_SYSTEM,
            f"## 크래시 파싱 결과\n```json\n{r['parsed_json']}\n```\n\n"
            f"## 리포트\n```json\n{json.dumps(report, ensure_ascii=False, indent=2)}\n```\n\n"
            f"## 근거 코드 발췌\n{_excerpt(report, cfg.resolved_repo_dir())}",
            REVIEW_SCHEMA)
        if data is None or data.get("verdict") not in ("pass", "fail"):
            # 검토 자체가 실패하면 사람에게 넘긴다 (승인 화면에 경고)
            verdict, notes = "error", "검토 모델 호출이 실패했어요. 사람이 직접 확인해 주세요."
        else:
            verdict, notes = data["verdict"], data.get("notes", "")

    db.update_report(rep["id"], review_verdict=verdict, review_notes=notes)
    emit(f"🧐 검토: {verdict} {notes}")

    if verdict in ("pass", "error"):
        db.update_run(run_id, status="awaiting_approval")
        return

    r = db.get_run(run_id)
    if r["review_rounds"] < cfg.limits.max_review_rounds:
        # 조사 단계로 1회 되돌림
        db.update_run(run_id, status="investigating", review_rounds=r["review_rounds"] + 1)
        history = db.load_messages(run_id)
        provider.append_user_text(history, f"검토 결과 리포트에 문제가 있어요: {notes}\n"
                                           "필요한 코드를 read_source로 직접 읽어 확인한 뒤 submit_report를 다시 호출하세요.")
        db.save_messages(run_id, history)
    else:
        # 다시 불일치 → 신뢰도를 낮추고 사람에게 넘김
        report["confidence"] = min(report.get("confidence", 0.3), 0.3)
        db.update_report(rep["id"], body_json=json.dumps(report, ensure_ascii=False))
        db.update_run(run_id, status="awaiting_approval")


def _handoff_summary(run_id: str) -> str:
    """다른 모델/제공자로 전환해 이어서 실행할 때 넘길 이전 조사 요약."""
    ranges = db.list_read_ranges(run_id)
    steps = db.list_steps(run_id)
    lines = ["## 이전 조사 요약 (모델 전환 핸드오프)"]
    if ranges:
        unique_ranges = sorted(set(ranges))
        lines.append("이미 읽은 코드 구간:")
        for p, s, e in unique_ranges[:20]:
            lines.append(f"- `{p}:{s}-{e}`")
    recent_tools = [
        s for s in steps
        if s["agent"] == "investigator" and s["type"] == "tool" and s["tool_name"] != "submit_report"
    ][-8:]
    if recent_tools:
        lines.append("\n이전 도구 호출 기록:")
        for s in recent_tools:
            status = f"오류: {s['error']}" if s["error"] else "성공"
            lines.append(f"- `{s['tool_name']}` ({s['reason'] or '-'}) → {status}")
    lines.append("\n필요한 파일만 read_source로 확인한 뒤 submit_report로 리포트를 제출하세요.")
    return "\n".join(lines)


def handoff_run(run_id: str, new_cfg: AppConfig, on_event: EventFn | None = None) -> str:
    """중단된 실행을 다른 모델/제공자로 요약 핸드오프해 이어서 실행한다."""
    emit = on_event or (lambda _m: None)
    r = db.get_run(run_id)
    if r is None:
        raise ValueError(f"run {run_id} not found")
    old_cfg = config_from_json(r["config_json"])
    if not new_cfg.repo_dir and old_cfg.repo_dir:
        new_cfg = AppConfig(**{**asdict(new_cfg), "limits": new_cfg.limits, "repo_dir": old_cfg.repo_dir})

    parsed = json.loads(r["parsed_json"]) if r.get("parsed_json") else parse_crash_log(r["crash_log"])
    provider = llm.provider_for(new_cfg.investigator_model)
    handoff_prompt = prompts.initial_user_message(parsed, r["note"] or "") + "\n\n" + _handoff_summary(run_id)
    db.save_messages(run_id, provider.start(handoff_prompt))
    db.update_run(
        run_id,
        status="investigating",
        stop_reason=None,
        config_label=new_cfg.label(),
        config_json=config_json(new_cfg),
    )
    db.add_step(
        run_id, "system", "handoff",
        reason=f"모델 전환 핸드오프: {old_cfg.investigator_model} → {new_cfg.investigator_model}",
        input_={"from": old_cfg.investigator_model, "to": new_cfg.investigator_model},
    )
    emit(f"🔀 모델 핸드오프: {old_cfg.investigator_model} → {new_cfg.investigator_model}")
    return run(run_id, new_cfg, on_event=on_event)


def config_json(cfg: AppConfig) -> str:
    return json.dumps(asdict(cfg))


def config_from_json(s: str | None) -> AppConfig:
    if not s:
        return AppConfig()
    d = json.loads(s)
    d["limits"] = Limits(**d.get("limits", {}))
    valid = {f for f in AppConfig.__dataclass_fields__}
    return AppConfig(**{k: v for k, v in d.items() if k in valid})
