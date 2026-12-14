"""에이전트 도구: 정의(스키마 + description)와 실행기.

권한 원칙 (PRD 4.1)
- 소스 도구는 DEMO_REPO_DIR 아래 Source/ 만 읽는다. 쓰기 없음.
- 문서 검색은 Anthropic 서버 측 web_search 도구에 도메인 허용 목록을 건다 (llm.py, Claude 전용).
- create_issue는 여기 없다. 승인 후 app.py가 github_client를 직접 호출한다.
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from . import db, github_client
from .config import DEMO_REPO_DIR

MAX_READ_LINES = 200
MAX_SEARCH_RESULTS = 30
SOURCE_SUFFIXES = {".h", ".hpp", ".cpp", ".inl", ".cs", ".ini"}

CATEGORIES = ["NULL_DEREF", "GC_DANGLING", "ARRAY_OOB", "ASSERTION",
              "INVALID_LIFECYCLE", "STACK_OVERFLOW", "OTHER"]

# ---------------------------------------------------------------------------
# description 버전 (실험 E2). v1은 한 줄, v2는 언제 쓰는지와 예시까지.
# ---------------------------------------------------------------------------
DESCRIPTIONS = {
    "v1": {
        "read_source": "소스 파일의 일부를 읽는다.",
        "search_code": "코드에서 문자열을 검색한다.",
        "search_issues": "기존 이슈를 검색한다.",
        "submit_report": "진단 리포트를 제출한다.",
    },
    "v2": {
        "read_source": (
            "프로젝트의 소스 파일 일부를 줄 번호와 함께 읽는다 (읽기 전용, 한 번에 최대 200줄). "
            "콜스택의 원인 프레임 파일을 볼 때, 멤버 변수 선언(UPROPERTY 여부)을 확인하려고 헤더(.h)를 볼 때, "
            "잘못된 값을 넘긴 호출자 코드를 볼 때 쓴다. path는 'Source/' 또는 'Plugins/<플러그인>/Source/'로 시작하는 "
            "저장소 상대 경로다. 엔진 파일(Engine/...)은 읽을 수 없으니 게임·플러그인 코드만 요청한다. "
            "리포트의 evidence에는 이 도구로 실제로 읽은 줄만 인용할 수 있다."
        ),
        "search_code": (
            "프로젝트의 Source/ 및 Plugins/*/Source/에서 심볼이나 문자열을 검색해 파일·줄·스니펫을 돌려준다 (최대 30건). "
            "포인터가 어디서 할당되거나 해제되는지, 함수가 어디서 호출되는지, 파일 경로를 모를 때 쓴다. "
            "예: query='InventoryItems', file_glob='*.cpp'. file_glob이 빈 문자열이면 모든 소스 파일."
        ),
        "search_issues": (
            "데모 저장소의 기존 GitHub 이슈를 검색해 같은 크래시가 이미 보고됐는지 확인한다 (읽기 전용). "
            "원인을 어느 정도 좁힌 뒤, 리포트를 제출하기 전에 함수 이름이나 클래스 이름으로 1~2회 검색한다."
        ),
        "submit_report": (
            "조사를 마치면 마지막에 반드시 한 번 호출해 최종 진단 리포트를 제출한다. "
            "evidence에는 read_source로 실제로 읽은 줄만 넣는다. 확신이 낮으면 confidence를 낮게 적고, "
            "추측과 확인된 사실을 root_cause에서 구분한다. duplicate_of는 중복 이슈 번호이고, "
            "중복이 없거나 확인하지 못했으면 0이다. 각 문자열 필드에는 그 필드 내용만 넣는다."
        ),
    },
}


def tool_specs(version: str = "v2") -> list[dict[str, Any]]:
    """제공자 중립 도구 명세: name, description, input_schema.
    제공자별 형식(Anthropic strict/서버 도구, Gemini function_declarations)은 llm.py에서 변환한다."""
    d = DESCRIPTIONS[version]
    return [
        {
            "name": "read_source",
            "description": d["read_source"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 왜 필요한지 한 문장"},
                    "path": {"type": "string", "description": "예: Source/CrashDemo/Private/Foo.cpp"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["reason", "path", "start_line", "end_line"],
                "additionalProperties": False,
            },
        },
        {
            "name": "search_code",
            "description": d["search_code"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 왜 필요한지 한 문장"},
                    "query": {"type": "string"},
                    "file_glob": {"type": "string", "description": "예: *.h, 빈 문자열이면 전체"},
                },
                "required": ["reason", "query", "file_glob"],
                "additionalProperties": False,
            },
        },
        {
            "name": "search_issues",
            "description": d["search_issues"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "이 호출이 왜 필요한지 한 문장"},
                    "query": {"type": "string"},
                },
                "required": ["reason", "query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "submit_report",
            "description": d["submit_report"],
            "input_schema": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": CATEGORIES},
                    "summary": {"type": "string", "description": "한 줄 요약"},
                    "root_cause": {"type": "string", "description": "5문장 이내. 확인한 사실과 추측을 구분"},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "line": {"type": "integer"},
                                "reason": {"type": "string"},
                            },
                            "required": ["path", "line", "reason"],
                            "additionalProperties": False,
                        },
                    },
                    "confidence": {"type": "number", "description": "0~1"},
                    "suggested_fix": {"type": "string"},
                    "repro_hint": {"type": "string"},
                    "duplicate_of": {"type": "integer", "description": "중복 이슈 번호, 없으면 0"},
                },
                "required": ["category", "summary", "root_cause", "evidence", "confidence",
                             "suggested_fix", "repro_hint", "duplicate_of"],
                "additionalProperties": False,
            },
        },
    ]


# ---------------------------------------------------------------------------
# 실행기. 모든 실행기는 (결과 dict, is_error) 를 돌려준다.
# 예외를 던지지 않고 오류를 결과로 돌려줘서 에이전트가 대체 경로를 고르게 한다.
# ---------------------------------------------------------------------------
class ToolError(Exception):
    pass


def _is_allowed_rel_path(rel: str) -> bool:
    return rel.startswith("Source/") or (rel.startswith("Plugins/") and "/Source/" in rel)


def _safe_path(rel: str, repo_dir: Path | None = None) -> Path:
    base = (repo_dir or DEMO_REPO_DIR).resolve()
    rel = rel.replace("\\", "/").lstrip("/")
    if not _is_allowed_rel_path(rel):
        raise ToolError("path는 'Source/' 또는 'Plugins/<플러그인>/Source/'로 시작해야 해요. 엔진 파일은 읽을 수 없어요.")
    p = (base / rel).resolve()
    if base not in p.parents:
        raise ToolError("저장소 밖 경로는 읽을 수 없어요.")
    if p.suffix.lower() not in SOURCE_SUFFIXES:
        raise ToolError(f"허용되지 않는 파일 형식이에요: {p.suffix}")
    return p


def _source_roots(base: Path) -> list[Path]:
    roots = []
    main_src = base / "Source"
    if main_src.is_dir():
        roots.append(main_src)
    plugins_dir = base / "Plugins"
    if plugins_dir.is_dir():
        for src in sorted(plugins_dir.rglob("Source")):
            if src.is_dir() and base in src.resolve().parents:
                roots.append(src)
    return roots


def read_source(run_id: str, path: str, start_line: int, end_line: int, repo_dir: Path | None = None) -> dict:
    base = (repo_dir or DEMO_REPO_DIR).resolve()
    p = _safe_path(path, base)
    if not p.exists():
        raise ToolError(
            f"파일이 없어요: {path}. 콜스택 경로가 저장소 구조와 다를 수 있어요. "
            "search_code로 파일 이름이나 함수 이름을 검색해 실제 경로를 찾으세요."
        )
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start_line)
    end = min(len(lines), end_line, start + MAX_READ_LINES - 1)
    if start > len(lines):
        raise ToolError(f"파일은 {len(lines)}줄이에요. start_line을 줄이세요.")
    numbered = "\n".join(f"{i:>5}: {lines[i - 1]}" for i in range(start, end + 1))
    rel = p.relative_to(base).as_posix()
    db.add_read_range(run_id, rel, start, end)
    return {"path": rel, "start_line": start, "end_line": end, "total_lines": len(lines), "content": numbered}


def search_code(query: str, file_glob: str, repo_dir: Path | None = None) -> dict:
    if not query.strip():
        raise ToolError("query가 비어 있어요.")
    base = (repo_dir or DEMO_REPO_DIR).resolve()
    files = [
        f for root in _source_roots(base) for f in sorted(root.rglob("*"))
        if f.is_file() and f.suffix.lower() in SOURCE_SUFFIXES
        and (not file_glob or fnmatch.fnmatch(f.name, file_glob))
    ]

    def _scan(ignore_case: bool) -> tuple[list[dict], bool]:
        needle = query.lower() if ignore_case else query
        found = []
        trunc = False
        for f in files:
            rel = f.relative_to(base).as_posix()
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                hay = line.lower() if ignore_case else line
                if needle in hay:
                    if len(found) >= MAX_SEARCH_RESULTS:
                        trunc = True
                        return found, trunc
                    found.append({"path": rel, "line": i, "snippet": line.strip()[:200]})
        return found, trunc

    matches, truncated = _scan(ignore_case=False)
    case_insensitive = False
    if not matches:
        matches, truncated = _scan(ignore_case=True)
        case_insensitive = bool(matches)
    out = {"matches": matches, "truncated": truncated}
    if case_insensitive:
        out["case_insensitive"] = True
    return out


def search_issues(query: str) -> dict:
    try:
        return {"issues": github_client.search_issues(query)}
    except github_client.GitHubUnavailable as e:
        # PRD 4.3: 실패해도 진행. 승인 화면에서 "중복 확인 생략" 경고를 띄운다.
        raise ToolError(f"이슈 검색을 할 수 없어요({e}). 중복 확인 없이 진행하고 리포트에 그 사실을 적으세요.")


# 도구 호출 마크업이 문자열 필드 안으로 새어 들어온 흔적.
# 첫 실제 실행(Haiku)에서 리포트 5개 중 4개가 root_cause 안에 다음 필드를 통째로 담았다.
_MARKUP_LEAK = re.compile(r"</?(parameter|invoke|function_calls)\b|</(category|summary|root_cause|evidence|"
                          r"suggested_fix|repro_hint|duplicate_of|confidence)>")


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def markup_leak_fields(report: dict) -> list[str]:
    return [k for k, v in report.items() if any(_MARKUP_LEAK.search(s) for s in _strings(v))]


def report_schema() -> dict:
    """submit_report 입력 스키마 (구조화 출력 복구에도 그대로 쓴다)."""
    return next(t for t in tool_specs("v2") if t["name"] == "submit_report")["input_schema"]


def validate_report(report: dict) -> list[str]:
    """submit_report 입력의 의미 검증 (스키마는 strict 도구가 보장하지만 문자열 내용은 보장하지 않는다)."""
    problems = []
    leaked = markup_leak_fields(report)
    if leaked:
        problems.append(
            f"{', '.join(leaked)} 필드 값 안에 다른 필드의 태그(<parameter ...>, </root_cause> 등)가 섞였어요. "
            "각 필드에는 그 필드의 내용만 넣고, evidence는 JSON 배열 필드로 따로 채워 다시 제출하세요. "
            "root_cause는 5문장 이내로 짧게 쓰세요.")
    if report.get("category") not in CATEGORIES:
        problems.append("category가 허용 값이 아니에요.")
    if not report.get("evidence"):
        problems.append("evidence가 최소 1개 필요해요.")
    c = report.get("confidence")
    if not isinstance(c, (int, float)) or not 0 <= c <= 1:
        problems.append("confidence는 0~1 사이 숫자여야 해요.")
    return problems


def execute(run_id: str, name: str, args: dict, repo_dir: Path | None = None) -> tuple[dict, bool]:
    args = {k: v for k, v in args.items() if k != "reason"}  # reason은 trace용
    try:
        if name == "read_source":
            return read_source(run_id, **args, repo_dir=repo_dir), False
        if name == "search_code":
            return search_code(**args, repo_dir=repo_dir), False
        if name == "search_issues":
            return search_issues(**args), False
        raise ToolError(f"알 수 없는 도구예요: {name}")
    except ToolError as e:
        return {"error": str(e)}, True
    except TypeError as e:  # 인자 형식 불일치
        return {"error": f"인자가 잘못됐어요: {e}"}, True


def to_content(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)
