"""리포트 → GitHub 이슈 마크다운."""
from __future__ import annotations

CATEGORY_LABELS = {
    "NULL_DEREF": "null 포인터 접근",
    "GC_DANGLING": "GC된 UObject 접근",
    "ARRAY_OOB": "배열 범위 초과",
    "ASSERTION": "check 실패",
    "INVALID_LIFECYCLE": "생명주기 위반",
    "STACK_OVERFLOW": "스택 오버플로",
    "OTHER": "기타",
}


def issue_title(report: dict) -> str:
    return f"[Crash][{report['category']}] {report['summary']}"[:200]


def issue_labels(report: dict) -> list[str]:
    return ["crash", f"crash:{report['category'].lower()}"]


def issue_body(report: dict, run: dict) -> str:
    ev = "\n".join(f"- `{e['path']}:{e['line']}` — {e['reason']}" for e in report["evidence"])
    dup = f"\n> 중복 의심: #{report['duplicate_of']}\n" if report.get("duplicate_of") else ""
    return f"""## 요약
{report['summary']}

- 분류: **{report['category']}** ({CATEGORY_LABELS.get(report['category'], '')})
- 신뢰도: {report['confidence']:.2f}
{dup}
## 원인
{report['root_cause']}

## 근거
{ev}

## 수정 제안
{report['suggested_fix']}

## 재현 힌트
{report['repro_hint']}

---
_UE Crash Triage Agent가 작성하고 사람이 승인한 이슈입니다. 실행 ID: `{run['id']}`, 비용 ${run['total_cost']:.3f}, 소요 {run['total_ms'] / 1000:.1f}초_
"""


def slack_message(report: dict, run: dict, issue_url: str | None = None) -> str:
    """Slack/Discord/사내 메신저 공유용 요약 텍스트."""
    label = CATEGORY_LABELS.get(report["category"], "")
    ev = "\n".join(f"• `{e['path']}:{e['line']}` — {e['reason']}" for e in report["evidence"])
    parts = [
        f"*[Crash][{report['category']}] {report['summary']}*",
        f"• 분류: `{report['category']}` ({label}) | 신뢰도: `{report['confidence']:.2f}` | 실행 ID: `{run['id']}`",
        f"• *원인*: {report['root_cause']}",
        f"• *근거*:\n{ev}",
        f"• *수정 제안*: {report['suggested_fix']}",
    ]
    if report.get("repro_hint"):
        parts.append(f"• *재현 힌트*: {report['repro_hint']}")
    if issue_url:
        parts.append(f"• *이슈*: {issue_url}")
    return "\n".join(parts)
