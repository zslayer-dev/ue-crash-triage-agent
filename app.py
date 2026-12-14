"""Streamlit 웹앱 (PRD 8.2).

화면: 새 분석 / 실행 상세 / 실행 기록 / 평가 결과
실행: streamlit run app.py
"""
from __future__ import annotations

import hmac
import json
import os
import threading
from dataclasses import replace
from pathlib import Path

import streamlit as st

# Streamlit Secrets → 환경변수 (config가 환경변수만 읽도록 통일)
try:
    for k, v in st.secrets.items():
        if isinstance(v, str):
            os.environ.setdefault(k, v)
except Exception:  # 로컬에 secrets.toml이 없으면 .env 사용
    from dotenv import load_dotenv

    load_dotenv()

from crash_agent import agent, db, github_client  # noqa: E402
from crash_agent.config import (  # noqa: E402
    ADMIN_PASSWORD, DAILY_RUN_LIMIT, DEMO_REPO_DIR, MAX_LOG_BYTES, MODEL_CHOICES, ROOT, SAMPLES_DIR,
    AppConfig, Limits,
)
from crash_agent.report_format import issue_body, issue_labels, issue_title  # noqa: E402
from crash_agent.tools import CATEGORIES  # noqa: E402

st.set_page_config(page_title="UE Crash Triage Agent", page_icon="💥", layout="wide")

STATUS_BADGE = {
    "queued": "⏳ 대기", "investigating": "🔍 조사 중", "reviewing": "🧐 검토 중",
    "awaiting_approval": "🙋 승인 대기", "filing": "📤 등록 중", "done": "✅ 완료",
    "rejected": "🚫 거절", "failed": "❌ 실패", "stopped": "⏹ 중단",
}


def is_admin() -> bool:
    pw = st.session_state.get("admin_pw", "")
    return bool(ADMIN_PASSWORD) and hmac.compare_digest(pw, ADMIN_PASSWORD)


# ---------------------------------------------------------------------------
# 사이드바
# ---------------------------------------------------------------------------
if "goto" in st.session_state:  # 위젯 생성 전에만 page 값을 바꿀 수 있다
    st.session_state["page"] = st.session_state.pop("goto")

with st.sidebar:
    st.title("💥 UE Crash Triage")
    page = st.radio("화면", ["새 분석", "실행 상세", "실행 기록", "평가 결과"],
                    key="page", label_visibility="collapsed")
    st.divider()
    st.text_input("관리자 비밀번호 (실제 이슈 등록용)", type="password", key="admin_pw")
    st.caption("관리자 모드: " + ("켜짐 — 승인 시 실제 이슈 등록" if is_admin() else "꺼짐 — 드라이런"))
    st.caption(f"오늘 실행 {db.runs_today()} / {DAILY_RUN_LIMIT}")


@st.cache_resource
def run_lock() -> threading.Lock:
    """모든 방문자가 공유하는 잠금. 동시에 한 실행만 돌려 Gemini 무료 한도(429)가 겹치지 않게 한다."""
    return threading.Lock()


def run_with_status(run_id: str, cfg: AppConfig) -> None:
    lock = run_lock()
    if not lock.acquire(blocking=False):
        st.warning("다른 방문자의 실행이 진행 중이에요. 잠시 후 '실행 상세'에서 '이어서 실행'을 눌러 주세요.")
        return
    try:
        with st.status("에이전트 실행 중…", expanded=True) as status:
            final = agent.run(run_id, cfg, on_event=st.write)
            status.update(label=f"결과: {STATUS_BADGE.get(final, final)}",
                          state="error" if final in ("failed", "stopped") else "complete")
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# 새 분석
# ---------------------------------------------------------------------------
def page_new() -> None:
    st.header("새 크래시 분석")
    st.caption(f"분석 대상 저장소: `{DEMO_REPO_DIR.name}` (직접 작성한 데모 UE 프로젝트)")

    samples = {p.name: p for p in sorted(SAMPLES_DIR.glob("*.log"))}
    choice = st.selectbox("샘플 크래시", ["(직접 붙여넣기)"] + list(samples))
    uploaded = st.file_uploader(
        "또는 크래시 파일 업로드 (.log / .txt / CrashContext.runtime-xml)",
        type=["log", "txt", "xml"],
    )
    if uploaded is not None:
        raw = uploaded.getvalue()
        if len(raw) > MAX_LOG_BYTES:
            st.error("업로드한 파일이 200KB를 넘어요. 크래시 부분만 잘라서 올려 주세요.")
            default = ""
        else:
            default = raw.decode("utf-8", errors="replace")
            st.caption(f"업로드됨: `{uploaded.name}` ({len(raw):,} bytes)")
    else:
        default = samples[choice].read_text(encoding="utf-8") if choice in samples else ""
    log_text = st.text_area("크래시 로그 / CrashContext.runtime-xml", value=default, height=300)
    note = st.text_input("재현 메모 (선택)")

    with st.expander("실행 설정"):
        model = st.selectbox("조사 모델", MODEL_CHOICES,
                             help="gemini-*는 Gemini 무료 등급(문서 검색 없음), claude-*는 Claude API(유료, UE 문서 검색 포함)")
        effort = st.selectbox("effort", ["low", "medium", "high"], index=1)
        desc = st.radio("도구 description", ["v2", "v1"], horizontal=True)
        use_reviewer = st.checkbox("검토 에이전트 사용", value=True)
        max_calls = st.slider("최대 도구 호출", 4, 20, 15)

    if st.button("분석 시작", type="primary", disabled=not log_text.strip()):
        if len(log_text.encode("utf-8")) > MAX_LOG_BYTES:
            st.error("로그가 200KB를 넘어요. 크래시 부분만 잘라서 넣어 주세요.")
            return
        if db.runs_today() >= DAILY_RUN_LIMIT and not is_admin():
            st.error("오늘 실행 한도에 도달했어요. 내일 다시 시도해 주세요.")
            return
        cfg = AppConfig(investigator_model=model, effort=effort, tool_description_version=desc,
                        use_reviewer=use_reviewer, limits=Limits(max_tool_calls=max_calls))
        run_id = db.create_run(log_text, note, cfg.label(), agent.config_json(cfg))
        st.session_state["run_id"] = run_id
        run_with_status(run_id, cfg)
        st.session_state["goto"] = "실행 상세"
        st.rerun()


# ---------------------------------------------------------------------------
# 실행 상세
# ---------------------------------------------------------------------------
def show_code(path: str, line: int, radius: int = 8) -> None:
    p = (DEMO_REPO_DIR / path).resolve()
    if DEMO_REPO_DIR not in p.parents or not p.exists():
        st.warning(f"파일을 찾을 수 없어요: {path}")
        return
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    s, e = max(1, line - radius), min(len(lines), line + radius)
    body = "\n".join(f"{'▶' if i == line else ' '}{i:>4} {lines[i - 1]}" for i in range(s, e + 1))
    st.code(body, language="cpp")


def approval_panel(run: dict, rep: dict) -> None:
    report = dict(rep["body"])
    st.subheader("🙋 승인")
    if report["confidence"] < 0.5:
        st.warning(f"신뢰도가 낮아요 ({report['confidence']:.2f}). 내용을 확인하고 필요하면 고쳐 주세요.")
    if rep["review_verdict"] in ("fail", "error"):
        st.warning(f"검토 에이전트가 문제를 지적했어요: {rep['review_notes']}")
    if report.get("duplicate_of"):
        st.info(f"기존 이슈 #{report['duplicate_of']}와 중복일 수 있어요.")
    if not any(s["tool_name"] == "search_issues" and not s["error"] for s in db.list_steps(run["id"])):
        st.info("중복 이슈 확인이 되지 않았어요 (검색 생략 또는 실패).")

    with st.form("approve"):
        report["category"] = st.selectbox("분류", CATEGORIES, index=CATEGORIES.index(report["category"]))
        report["summary"] = st.text_input("요약", report["summary"])
        report["root_cause"] = st.text_area("원인", report["root_cause"], height=150)
        report["suggested_fix"] = st.text_area("수정 제안", report["suggested_fix"], height=120)
        c1, c2 = st.columns(2)
        approve = c1.form_submit_button("승인", type="primary")
        reject = c2.form_submit_button("거절")

    if reject:
        db.update_run(run["id"], status="rejected")
        st.rerun()
    if approve:
        title, body, labels = issue_title(report), issue_body(report, run), issue_labels(report)
        if not is_admin():
            st.success("드라이런: 실제로 등록하지 않았어요. 등록될 이슈는 아래와 같아요.")
            st.markdown(f"**{title}**  \n라벨: {', '.join(labels)}")
            st.markdown(body)
            return
        db.update_report(rep["id"], body_json=json.dumps(report, ensure_ascii=False))
        db.update_run(run["id"], status="filing")
        try:
            url = github_client.create_issue(title, body, labels)
        except github_client.GitHubUnavailable as e:
            db.update_run(run["id"], status="awaiting_approval")
            st.error(f"이슈 등록 실패: {e}. 아래 마크다운을 복사해 직접 등록할 수 있어요.")
            st.code(body, language="markdown")
            return
        db.update_report(rep["id"], issue_url=url)
        db.update_run(run["id"], status="done")
        st.rerun()


def page_detail() -> None:
    runs = db.list_runs(50)
    if not runs:
        st.info("아직 실행이 없어요.")
        return
    ids = [r["id"] for r in runs]
    cur = st.session_state.get("run_id", ids[0])
    run_id = st.selectbox("실행", ids, index=ids.index(cur) if cur in ids else 0,
                          format_func=lambda i: next(f"{i} · {STATUS_BADGE.get(r['status'])} · {r['config_label']}"
                                                     for r in runs if r["id"] == i))
    st.session_state["run_id"] = run_id
    run = db.get_run(run_id)
    cfg = agent.config_from_json(run["config_json"])

    st.header(f"실행 {run_id}  {STATUS_BADGE.get(run['status'], run['status'])}")
    if run["stop_reason"]:
        st.caption(f"사유: {run['stop_reason']}")

    m = st.columns(5)
    m[0].metric("소요 시간", f"{run['total_ms'] / 1000:.1f}초")
    m[1].metric("비용", f"${run['total_cost']:.4f}")
    m[2].metric("입력 토큰", f"{run['total_tokens_in']:,}")
    m[3].metric("출력 토큰", f"{run['total_tokens_out']:,}")
    m[4].metric("도구 호출", run["tool_calls"])

    # 재개 (PRD 5.2, 6)
    if run["status"] in db.RESUMABLE:
        c1, c2 = st.columns(2)
        if c1.button("이어서 실행"):
            run_with_status(run_id, cfg)
            st.rerun()
        if run["status"] == "stopped" and c2.button("한도 2배로 이어서 실행"):
            lim = cfg.limits
            cfg = replace(cfg, limits=replace(lim, max_tool_calls=lim.max_tool_calls * 2,
                                              max_cost_usd=lim.max_cost_usd * 2,
                                              max_seconds=lim.max_seconds * 2,
                                              max_same_call_repeats=lim.max_same_call_repeats * 2))
            db.update_run(run_id, config_json=agent.config_json(cfg))
            run_with_status(run_id, cfg)
            st.rerun()

    tab_report, tab_trace, tab_log = st.tabs(["리포트", "Trace", "원본 로그"])

    with tab_report:
        rep = db.latest_report(run_id)
        if not rep:
            st.info("아직 리포트가 없어요.")
        else:
            r = rep["body"]
            st.markdown(f"### [{r['category']}] {r['summary']}")
            st.markdown(f"신뢰도 **{r['confidence']:.2f}** · 검토 **{rep['review_verdict'] or '-'}**")
            if rep["issue_url"]:
                st.success(f"등록된 이슈: {rep['issue_url']}")
            st.markdown("#### 원인\n" + r["root_cause"])
            st.markdown("#### 수정 제안\n" + r["suggested_fix"])
            st.markdown("#### 재현 힌트\n" + r["repro_hint"])
            st.markdown("#### 근거 코드")
            for ev in r["evidence"]:
                st.markdown(f"`{ev['path']}:{ev['line']}` — {ev['reason']}")
                show_code(ev["path"], ev["line"])
            if run["status"] == "awaiting_approval":
                approval_panel(run, rep)

    with tab_trace:
        steps = db.list_steps(run_id)
        if steps:
            import pandas as pd

            df = pd.DataFrame(steps)
            df["label"] = df["agent"] + ":" + df["tool_name"].fillna(df["type"])
            st.markdown("**단계별 소요 시간 (ms)** — 병목 확인")
            st.bar_chart(df.groupby("label")["ms"].sum())
            for s in steps:
                icon = "🤖" if s["type"] == "llm" else ("✅" if s["type"] == "check" else "🔧")
                title = f"{s['seq']}. {icon} {s['agent']} · {s['tool_name'] or s['type']} · " \
                        f"{s['ms']:.0f}ms · ${s['cost']:.4f}" + (" ⚠️" if s["error"] else "")
                with st.expander(title):
                    if s["reason"]:
                        st.markdown(f"**이유:** {s['reason']}")
                    st.caption(f"토큰 in {s['tokens_in']} / out {s['tokens_out']}")
                    if s["input"]:
                        st.markdown("입력")
                        st.code(s["input"], language="json")
                    if s["output"]:
                        st.markdown("출력")
                        st.code(s["output"][:5000], language="json")
                    if s["error"]:
                        st.error(s["error"])

    with tab_log:
        st.code(run["crash_log"], language="log")


# ---------------------------------------------------------------------------
# 실행 기록 / 평가 결과
# ---------------------------------------------------------------------------
def page_history() -> None:
    st.header("실행 기록")
    runs = db.list_runs_with_latest_report(200)
    if not runs:
        st.info("아직 실행이 없어요.")
        return
    rows = []
    for r in runs:
        rep = r["latest_report"]
        rows.append({
            "id": r["id"], "상태": STATUS_BADGE.get(r["status"], r["status"]),
            "분류": rep["category"] if rep else "-", "설정": r["config_label"],
            "시나리오": r["scenario_id"] or "-", "비용($)": round(r["total_cost"], 4),
            "시간(초)": round(r["total_ms"] / 1000, 1), "도구 호출": r["tool_calls"],
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)


def page_eval() -> None:
    st.header("평가 결과")
    results = ROOT / "eval" / "results.md"
    if results.exists():
        st.markdown(results.read_text(encoding="utf-8"))
    else:
        st.info("아직 평가 결과가 없어요. `python -m eval.run_eval` 로 실행하세요.")


{"새 분석": page_new, "실행 상세": page_detail, "실행 기록": page_history, "평가 결과": page_eval}[page]()
