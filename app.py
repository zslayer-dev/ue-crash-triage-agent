"""Streamlit 웹앱 (PRD 8.2).

화면: 새 분석 / 실행 상세 / 실행 기록 / 평가 결과
실행: streamlit run app.py
"""
from __future__ import annotations

import datetime as dt
import hmac
import html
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

from crash_agent import agent, db, github_client, log_parser  # noqa: E402
from crash_agent.config import (  # noqa: E402
    ADMIN_PASSWORD, APP_MODE, DAILY_RUN_LIMIT, DEMO_REPO_DIR, GEMINI_FREE_TIER, MAX_LOG_BYTES,
    MODEL_CHOICES, PROJECT_DIRS, ROOT, SAMPLES_DIR, AppConfig, Limits,
)
from crash_agent.report_format import (  # noqa: E402
    CATEGORY_LABELS, issue_body, issue_labels, issue_title, slack_message,
)
from crash_agent.tools import CATEGORIES  # noqa: E402

st.set_page_config(page_title="UE Crash Triage Agent", page_icon="💥", layout="wide")

# ---------------------------------------------------------------------------
# 테마 대응 경량 스타일 & 배지 헬퍼
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
      .block-container { padding-top: 1.6rem; padding-bottom: 2.5rem; max-width: 1320px; }
      .pill {
        display: inline-flex; align-items: center; gap: 0.3rem;
        padding: 0.18rem 0.6rem; border-radius: 999px;
        font-size: 0.78rem; font-weight: 600; line-height: 1.4;
        border: 1px solid transparent; vertical-align: middle; margin-right: 0.3rem;
      }
      .pill-indigo { background: rgba(79,70,229,0.14); color: #6366F1; border-color: rgba(99,102,241,0.35); }
      .pill-green  { background: rgba(16,185,129,0.14); color: #10B981; border-color: rgba(16,185,129,0.35); }
      .pill-amber  { background: rgba(245,158,11,0.15); color: #D97706; border-color: rgba(245,158,11,0.35); }
      .pill-red    { background: rgba(239,68,68,0.14);  color: #EF4444; border-color: rgba(239,68,68,0.35); }
      .pill-blue   { background: rgba(59,130,246,0.14); color: #3B82F6; border-color: rgba(59,130,246,0.35); }
      .pill-purple { background: rgba(168,85,247,0.14); color: #A855F7; border-color: rgba(168,85,247,0.35); }
      .pill-gray   { background: rgba(148,163,184,0.16); color: #64748B; border-color: rgba(148,163,184,0.35); }
      .meta-chip {
        display: inline-block; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 0.76rem; padding: 0.12rem 0.45rem; border-radius: 6px;
        background: rgba(148,163,184,0.14); border: 1px solid rgba(148,163,184,0.25);
        margin-right: 0.3rem;
      }
      .section-sub { color: #64748B; font-size: 0.88rem; margin-top: -0.5rem; margin-bottom: 1rem; }
      div[data-testid="stMetric"] {
        background: rgba(148,163,184,0.06);
        border: 1px solid rgba(148,163,184,0.2);
        border-radius: 10px; padding: 0.7rem 0.9rem;
      }
      div[data-testid="stMetricLabel"] p { font-size: 0.78rem !important; opacity: 0.78; }
      div[data-testid="stMetricValue"] { font-size: 1.35rem !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_BADGE = {
    "queued": "⏳ 대기", "investigating": "🔍 조사 중", "reviewing": "🧐 검토 중",
    "awaiting_approval": "🙋 승인 대기", "filing": "📤 등록 중", "done": "✅ 완료",
    "rejected": "🚫 거절", "failed": "❌ 실패", "stopped": "⏹ 중단",
}
STATUS_TONE = {
    "queued": "gray", "investigating": "blue", "reviewing": "purple",
    "awaiting_approval": "amber", "filing": "indigo", "done": "green",
    "rejected": "gray", "failed": "red", "stopped": "amber",
}
CATEGORY_TONE = {
    "NULL_DEREF": "red", "GC_DANGLING": "purple", "ARRAY_OOB": "amber",
    "ASSERTION": "indigo", "INVALID_LIFECYCLE": "blue", "STACK_OVERFLOW": "red",
    "OTHER": "gray",
}
STEP_ICON = {"llm": "🤖", "check": "✅", "handoff": "🔀", "tool": "🔧"}


def pill(text: str, tone: str = "gray") -> str:
    return f'<span class="pill pill-{tone}">{html.escape(text)}</span>'


def chip(text: str) -> str:
    return f'<span class="meta-chip">{html.escape(text)}</span>'


def fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def is_internal() -> bool:
    return APP_MODE == "internal"


def is_admin() -> bool:
    if is_internal():
        return True
    pw = st.session_state.get("admin_pw", "")
    return bool(ADMIN_PASSWORD) and hmac.compare_digest(pw, ADMIN_PASSWORD)


# ---------------------------------------------------------------------------
# 사이드바
# ---------------------------------------------------------------------------
if "goto" in st.session_state:  # 위젯 생성 전에만 page 값을 바꿀 수 있다
    st.session_state["page"] = st.session_state.pop("goto")

with st.sidebar:
    st.markdown("### 💥 UE Crash Triage")
    st.caption("언리얼 엔진 C++ 크래시 1차 진단 워크플로")
    page = st.radio(
        "화면",
        ["새 분석", "실행 상세", "실행 기록", "평가 결과"],
        key="page",
        label_visibility="collapsed",
    )
    st.divider()

    with st.container(border=True):
        if is_internal():
            st.markdown(pill("사내/개인 모드", "indigo") + pill(f"프로젝트 {len(PROJECT_DIRS)}개", "gray"),
                        unsafe_allow_html=True)
            st.caption("비밀번호·일일 제한 없이 실제 등록/확정 가능")
            if GEMINI_FREE_TIER:
                st.caption("⚠️ `GEMINI_FREE_TIER=true` — 비공개 코드는 유료 키/Claude 권장")
        else:
            today = db.runs_today()
            mode_pill = pill("관리자 · 실제 등록", "green") if is_admin() else pill("공개 데모 · 드라이런", "amber")
            st.markdown(mode_pill, unsafe_allow_html=True)
            st.text_input("관리자 비밀번호", type="password", key="admin_pw", placeholder="실제 이슈 등록 시 입력")
            st.caption(f"오늘 실행 {today} / {DAILY_RUN_LIMIT}")
            st.progress(min(1.0, today / max(1, DAILY_RUN_LIMIT)))

    recent = db.list_runs(4)
    if recent:
        st.caption("최근 실행")
        for rr in recent:
            badge = STATUS_BADGE.get(rr["status"], rr["status"]).split(" ")[0]
            sc = f" · {rr['scenario_id']}" if rr.get("scenario_id") else ""
            if st.button(f"{badge} `{rr['id'][:8]}`{sc}", key=f"nav_{rr['id']}", width="stretch"):
                st.session_state["run_id"] = rr["id"]
                st.session_state["goto"] = "실행 상세"
                st.rerun()


@st.cache_resource
def run_lock() -> threading.Lock:
    """모든 방문자가 공유하는 잠금. 동시에 한 실행만 돌려 Gemini 무료 한도(429)가 겹치지 않게 한다."""
    return threading.Lock()


def run_with_status(run_id: str, cfg: AppConfig, *, handoff: bool = False) -> None:
    lock = run_lock()
    if not lock.acquire(blocking=False):
        st.warning("다른 실행이 진행 중이에요. 잠시 후 '실행 상세'에서 '이어서 실행'을 눌러 주세요.")
        return
    try:
        label = "모델 전환 후 이어서 실행 중…" if handoff else "에이전트 실행 중…"
        with st.status(label, expanded=True) as status:
            fn = agent.handoff_run if handoff else agent.run
            final = fn(run_id, cfg, on_event=st.write)
            status.update(label=f"결과: {STATUS_BADGE.get(final, final)}",
                          state="error" if final in ("failed", "stopped") else "complete")
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# 새 분석
# ---------------------------------------------------------------------------
def _render_parse_preview(log_text: str) -> None:
    """실행 전 결정적 파서로 입력 상태를 미리 보여준다 (API 호출 없음)."""
    if not log_text.strip():
        return
    parsed = log_parser.parse_crash_log(log_text)
    frames = parsed["frames"]
    game_count = sum(1 for f in frames if not f["is_engine"])
    pills = []
    if parsed.get("context"):
        pills.append(pill("CrashContext XML", "indigo"))
    if not frames:
        pills.append(pill("콜스택 미감지", "red"))
    elif parsed.get("unsymbolicated"):
        pills.append(pill("심볼 미해석 (PDB 필요)", "red"))
    else:
        pills.append(pill(parsed["exception"], "blue"))
        pills.append(pill(f"프레임 {len(frames)}개 (게임 {game_count}개)", "green" if game_count else "amber"))
        if parsed.get("address"):
            pills.append(chip(parsed["address"]))
    st.markdown(" ".join(pills), unsafe_allow_html=True)
    if parsed.get("unsymbolicated"):
        st.warning("게임 프레임이 모두 `UnknownFunction`으로 보여요. 실행 시 PDB 심볼 해석 안내 후 즉시 중단됩니다.")


def page_new() -> None:
    st.header("새 크래시 분석")
    st.markdown('<p class="section-sub">UE 크래시 로그(.log) 또는 CrashContext.runtime-xml을 넣으면 소스를 추적해 원인 리포트를 작성합니다.</p>',
                unsafe_allow_html=True)

    col_main, col_cfg = st.columns([2.1, 1], gap="large")

    with col_main:
        input_mode = st.radio(
            "입력 방식",
            ["샘플 선택", "파일 업로드", "직접 붙여넣기"],
            horizontal=True,
            label_visibility="collapsed",
        )
        default = ""
        if input_mode == "샘플 선택":
            samples = {p.name: p for p in sorted(SAMPLES_DIR.glob("*.log"))}
            choice = st.selectbox("샘플 크래시 로그", list(samples))
            if choice in samples:
                default = samples[choice].read_text(encoding="utf-8")
        elif input_mode == "파일 업로드":
            uploaded = st.file_uploader(
                "크래시 파일 업로드 (.log / .txt / CrashContext.runtime-xml)",
                type=["log", "txt", "xml"],
            )
            if uploaded is not None:
                raw = uploaded.getvalue()
                if len(raw) > MAX_LOG_BYTES:
                    st.error("업로드한 파일이 200KB를 넘어요. 크래시 부분만 잘라서 올려 주세요.")
                else:
                    default = raw.decode("utf-8", errors="replace")
                    st.caption(f"📄 `{uploaded.name}` ({len(raw):,} bytes)")

        log_text = st.text_area(
            "크래시 로그 / CrashContext.runtime-xml",
            value=default,
            height=300,
            placeholder="[Callstack] 줄이 포함된 UE 크래시 로그나 CrashContext.runtime-xml 내용을 붙여넣으세요…",
        )
        _render_parse_preview(log_text)
        note = st.text_input("재현 메모 (선택)", placeholder="예: 퀵슬롯 4번 키를 누르면 크래시, 리슨 서버 클라이언트에서만 발생")

    with col_cfg:
        with st.container(border=True):
            st.markdown("#### ⚙️ 실행 설정")
            if len(PROJECT_DIRS) > 1:
                proj_name = st.selectbox("분석 대상 UE 프로젝트", list(PROJECT_DIRS))
                selected_repo = PROJECT_DIRS[proj_name]
            else:
                proj_name, selected_repo = next(iter(PROJECT_DIRS.items()))
                st.markdown(f"**대상 프로젝트**  \n{chip(proj_name)}", unsafe_allow_html=True)
            st.caption(f"`{selected_repo}`")

            model = st.selectbox(
                "조사 모델", MODEL_CHOICES,
                help="gemini-*는 Gemini API(무료 등급은 문서 검색 없음), claude-*는 Claude API(UE 문서 검색 포함)",
            )
            c_eff, c_max = st.columns(2)
            effort = c_eff.selectbox("추론 강도 (effort)", ["low", "medium", "high"], index=1)
            max_calls = c_max.number_input("최대 도구 호출", min_value=4, max_value=20, value=15, step=1)

            with st.expander("고급 옵션"):
                desc = st.radio("도구 description", ["v2", "v1"], horizontal=True)
                use_reviewer = st.checkbox("검토 에이전트 사용", value=True)

            if is_internal() and model.startswith("gemini-") and GEMINI_FREE_TIER:
                st.warning(
                    "현재 `GEMINI_FREE_TIER=true`입니다. 사내/비공개 코드 분석 시 유료 API(`GEMINI_FREE_TIER=false`)나 Claude 모델을 권장합니다."
                )

            start_clicked = st.button(
                "🚀 분석 시작",
                type="primary",
                disabled=not log_text.strip(),
                width="stretch",
            )

    if start_clicked:
        if len(log_text.encode("utf-8")) > MAX_LOG_BYTES:
            st.error("로그가 200KB를 넘어요. 크래시 부분만 잘라서 넣어 주세요.")
            return
        if db.runs_today() >= DAILY_RUN_LIMIT and not is_admin():
            st.error("오늘 실행 한도에 도달했어요. 내일 다시 시도해 주세요.")
            return
        cfg = AppConfig(
            investigator_model=model, effort=effort, tool_description_version=desc,
            use_reviewer=use_reviewer, limits=Limits(max_tool_calls=int(max_calls)),
            repo_dir="" if selected_repo == DEMO_REPO_DIR else str(selected_repo),
        )
        run_id = db.create_run(log_text, note, cfg.label(), agent.config_json(cfg))
        st.session_state["run_id"] = run_id
        run_with_status(run_id, cfg)
        st.session_state["goto"] = "실행 상세"
        st.rerun()


# ---------------------------------------------------------------------------
# 실행 상세
# ---------------------------------------------------------------------------
def show_code(path: str, line: int, repo_dir: Path | None = None, radius: int = 8) -> None:
    base = (repo_dir or DEMO_REPO_DIR).resolve()
    p = (base / path).resolve()
    if base not in p.parents or not p.exists():
        st.warning(f"파일을 찾을 수 없어요: {path}")
        return
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    s, e = max(1, line - radius), min(len(lines), line + radius)
    body = "\n".join(f"{'▶' if i == line else ' '}{i:>4} {lines[i - 1]}" for i in range(s, e + 1))
    st.code(body, language="cpp")


def approval_panel(run: dict, rep: dict) -> None:
    report = dict(rep["body"])
    with st.container(border=True):
        st.markdown("#### 🙋 검토 및 승인")
        if report["confidence"] < 0.5:
            st.warning(f"신뢰도가 낮아요 ({report['confidence']:.2f}). 내용을 확인하고 필요하면 고쳐 주세요.")
        if rep["review_verdict"] in ("fail", "error"):
            st.warning(f"검토 에이전트가 문제를 지적했어요: {rep['review_notes']}")
        if report.get("duplicate_of"):
            st.info(f"기존 이슈 #{report['duplicate_of']}와 중복일 수 있어요.")
        if not any(s["tool_name"] == "search_issues" and not s["error"] for s in db.list_steps(run["id"])):
            st.caption("ℹ️ 중복 이슈 확인이 생략되었거나 실패했어요.")

        with st.form("approve", border=False):
            fc1, fc2 = st.columns([1, 2])
            report["category"] = fc1.selectbox("분류", CATEGORIES, index=CATEGORIES.index(report["category"]))
            report["summary"] = fc2.text_input("요약", report["summary"])
            report["root_cause"] = st.text_area("원인", report["root_cause"], height=130)
            report["suggested_fix"] = st.text_area("수정 제안", report["suggested_fix"], height=110)

            b1, b2, b3 = st.columns([1.4, 1.2, 0.8])
            approve_label = "승인 및 GitHub 이슈 등록" if is_admin() else "승인 미리보기 (드라이런)"
            approve = b1.form_submit_button(approve_label, type="primary", width="stretch")
            save_only = (
                b2.form_submit_button("리포트만 확정", width="stretch")
                if is_admin() else False
            )
            reject = b3.form_submit_button("거절", width="stretch")

    if reject:
        db.update_run(run["id"], status="rejected")
        st.rerun()
    if save_only:
        db.save_human_edit(rep["id"], report)
        db.update_run(run["id"], status="done")
        st.rerun()
    if approve:
        title, body, labels = issue_title(report), issue_body(report, run), issue_labels(report)
        if not is_admin():
            st.success("드라이런: 실제로 등록하지 않았어요. 등록될 이슈는 아래와 같아요.")
            with st.container(border=True):
                st.markdown(f"**{title}**  \n라벨: {', '.join(labels)}")
                st.markdown(body)
            return
        db.save_human_edit(rep["id"], report)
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
        st.info("아직 실행이 없어요. '새 분석' 화면에서 첫 크래시를 분석해 보세요.")
        return

    ids = [r["id"] for r in runs]
    cur = st.session_state.get("run_id", ids[0])
    by_id = {r["id"]: r for r in runs}
    run_id = st.selectbox(
        "실행 선택",
        ids,
        index=ids.index(cur) if cur in ids else 0,
        format_func=lambda i: (
            f"{i} · {STATUS_BADGE.get(by_id[i]['status'], by_id[i]['status'])}"
            f" · {by_id[i]['config_label']} · {fmt_time(by_id[i]['created_at'])}"
        ),
    )
    st.session_state["run_id"] = run_id
    run = db.get_run(run_id)
    cfg = agent.config_from_json(run["config_json"])

    # 헤더
    status_text = STATUS_BADGE.get(run["status"], run["status"])
    status_tone = STATUS_TONE.get(run["status"], "gray")
    st.markdown(
        f"## 실행 `{run_id}` &nbsp; {pill(status_text, status_tone)}",
        unsafe_allow_html=True,
    )
    meta_html = (
        chip(cfg.investigator_model)
        + chip(f"effort:{cfg.effort}")
        + chip(cfg.resolved_repo_dir().name)
        + chip(fmt_time(run["created_at"]))
    )
    if run.get("scenario_id"):
        meta_html += pill(run["scenario_id"], "indigo")
    st.markdown(meta_html, unsafe_allow_html=True)

    if run["stop_reason"]:
        if run["status"] == "failed":
            st.error(f"중단 사유: {run['stop_reason']}")
        else:
            st.warning(f"중단 사유: {run['stop_reason']}")

    # KPI 카드
    m = st.columns(5)
    m[0].metric("소요 시간", f"{run['total_ms'] / 1000:.1f}초")
    m[1].metric("비용", f"${run['total_cost']:.4f}")
    m[2].metric("입력 토큰", f"{run['total_tokens_in']:,}")
    m[3].metric("출력 토큰", f"{run['total_tokens_out']:,}")
    m[4].metric("도구 호출", f"{run['tool_calls']} / {cfg.limits.max_tool_calls}")

    # 재개 / 핸드오프 컨트롤 (PRD 5.2, 6)
    if run["status"] in db.RESUMABLE:
        with st.container(border=True):
            st.markdown("**실행 이어가기**")
            c1, c2, c3 = st.columns([1, 1.2, 1.8])
            if c1.button("▶️ 이어서 실행", type="primary", width="stretch"):
                run_with_status(run_id, cfg)
                st.rerun()
            if run["status"] == "stopped" and c2.button("⏫ 한도 2배로 재개", width="stretch"):
                lim = cfg.limits
                cfg = replace(cfg, limits=replace(
                    lim,
                    max_tool_calls=lim.max_tool_calls * 2,
                    max_cost_usd=lim.max_cost_usd * 2,
                    max_seconds=lim.max_seconds * 2,
                    max_same_call_repeats=lim.max_same_call_repeats * 2,
                ))
                db.update_run(run_id, config_json=agent.config_json(cfg))
                run_with_status(run_id, cfg)
                st.rerun()
            if run["status"] == "stopped":
                with c3.popover("🔀 다른 모델로 핸드오프", width="stretch"):
                    other_models = [x for x in MODEL_CHOICES if x != cfg.investigator_model] or MODEL_CHOICES
                    target_model = st.selectbox("전환할 모델", other_models, key=f"handoff_model_{run_id}")
                    st.caption("이미 읽은 코드 범위와 도구 이력을 요약해 새 모델에 인계합니다.")
                    if st.button("이 모델로 이어서 실행", type="primary", key=f"handoff_btn_{run_id}",
                                 width="stretch"):
                        new_cfg = AppConfig(
                            investigator_model=target_model,
                            effort=cfg.effort,
                            tool_description_version=cfg.tool_description_version,
                            use_reviewer=cfg.use_reviewer,
                            limits=cfg.limits,
                            repo_dir=cfg.repo_dir,
                        )
                        run_with_status(run_id, new_cfg, handoff=True)
                        st.rerun()

    tab_report, tab_trace, tab_log = st.tabs(["📋 진단 리포트", "🔎 실행 Trace", "🧾 파싱 · 원본 로그"])

    with tab_report:
        rep = db.latest_report(run_id)
        if not rep:
            st.info("아직 제출된 리포트가 없어요.")
        else:
            r = rep["body"]
            cat = r["category"]
            cat_label = CATEGORY_LABELS.get(cat, "")
            verdict = rep["review_verdict"] or "-"
            verdict_tone = {"pass": "green", "fail": "red", "error": "amber", "skipped": "gray"}.get(verdict, "gray")

            with st.container(border=True):
                badges = (
                    pill(f"{cat} · {cat_label}", CATEGORY_TONE.get(cat, "gray"))
                    + pill(f"검토: {verdict}", verdict_tone)
                    + (pill("✏️ 사람 수정됨", "indigo") if rep.get("human_edited") else "")
                )
                st.markdown(badges, unsafe_allow_html=True)
                st.markdown(f"### {r['summary']}")
                conf_col, link_col = st.columns([2, 1])
                with conf_col:
                    st.caption(f"신뢰도 **{r['confidence']:.0%}** ({r['confidence']:.2f})")
                    st.progress(max(0.0, min(1.0, float(r["confidence"]))))
                with link_col:
                    if rep.get("issue_url"):
                        st.link_button("🔗 GitHub 이슈 열기", rep["issue_url"], width="stretch")

            if rep.get("human_edited") and rep.get("original_body"):
                with st.expander("AI 원본 초안 보기 (사람 수정 전)"):
                    orig = rep["original_body"]
                    st.markdown(f"**분류:** `{orig['category']}`  \n**요약:** {orig['summary']}")
                    st.markdown("**원인:**\n" + orig["root_cause"])
                    st.markdown("**수정 제안:**\n" + orig["suggested_fix"])

            d1, d2 = st.columns(2, gap="medium")
            with d1:
                with st.container(border=True):
                    st.markdown("#### 🔍 원인 분석")
                    st.markdown(r["root_cause"])
            with d2:
                with st.container(border=True):
                    st.markdown("#### 🛠️ 수정 제안")
                    st.markdown(r["suggested_fix"])
                    if r.get("repro_hint"):
                        st.divider()
                        st.markdown("**🔁 재현 힌트**")
                        st.markdown(r["repro_hint"])

            st.markdown("#### 📌 근거 코드")
            repo_dir = cfg.resolved_repo_dir()
            for ev in r["evidence"]:
                with st.container(border=True):
                    ev_loc = f"{ev['path']}:{ev['line']}"
                    st.markdown(f"{chip(ev_loc)} {html.escape(ev['reason'])}", unsafe_allow_html=True)
                    show_code(ev["path"], ev["line"], repo_dir=repo_dir)

            with st.expander("📋 공유용 복사 (GitHub / Jira Markdown · Slack)"):
                t_md, t_slack = st.tabs(["Markdown (GitHub / Jira / Notion)", "Slack / 메신저"])
                with t_md:
                    st.code(f"# {issue_title(r)}\n\n{issue_body(r, run)}", language="markdown")
                with t_slack:
                    st.code(slack_message(r, run, rep.get("issue_url")), language="text")

            if run["status"] == "awaiting_approval":
                approval_panel(run, rep)

    with tab_trace:
        steps = db.list_steps(run_id)
        if not steps:
            st.info("기록된 실행 단계가 없어요.")
        else:
            import pandas as pd

            df = pd.DataFrame(steps)
            df["label"] = df["agent"] + ":" + df["tool_name"].fillna(df["type"])
            with st.container(border=True):
                st.markdown("**단계별 소요 시간 (ms)** — 병목 확인")
                st.bar_chart(df.groupby("label")["ms"].sum(), height=220)

            step_filter = st.radio(
                "단계 필터", ["전체", "LLM", "도구", "오류만"], horizontal=True, label_visibility="collapsed"
            )
            for s in steps:
                if step_filter == "LLM" and s["type"] != "llm":
                    continue
                if step_filter == "도구" and s["type"] != "tool":
                    continue
                if step_filter == "오류만" and not s["error"]:
                    continue
                icon = STEP_ICON.get(s["type"], "🔧")
                err_mark = " ⚠️" if s["error"] else ""
                title = (
                    f"{s['seq']}. {icon} {s['agent']} · {s['tool_name'] or s['type']} · "
                    f"{s['ms']:.0f}ms · ${s['cost']:.4f}{err_mark}"
                )
                with st.expander(title):
                    if s["reason"]:
                        st.markdown(f"**이유:** {s['reason']}")
                    st.caption(f"토큰 in {s['tokens_in']:,} / out {s['tokens_out']:,}")
                    if s["input"]:
                        st.markdown("**입력**")
                        st.code(s["input"], language="json")
                    if s["output"]:
                        st.markdown("**출력**")
                        st.code(s["output"][:5000], language="json")
                    if s["error"]:
                        st.error(s["error"])

    with tab_log:
        if run.get("parsed_json"):
            parsed = json.loads(run["parsed_json"])
            with st.container(border=True):
                st.markdown("#### 파싱 요약")
                info_html = pill(parsed.get("exception", "UNKNOWN"), "blue")
                if parsed.get("address"):
                    info_html += chip(parsed["address"])
                for ck, cv in (parsed.get("context") or {}).items():
                    info_html += chip(f"{ck}:{cv}")
                st.markdown(info_html, unsafe_allow_html=True)
                if parsed.get("message"):
                    st.caption(parsed["message"])
                if parsed.get("frames"):
                    frame_rows = [
                        {
                            "#": f["index"],
                            "영역": "🎮 게임" if not f["is_engine"] else "⚙️ 엔진",
                            "모듈": f["module"],
                            "함수": f["function"],
                            "위치": f"{f['file']}:{f['line']}" if f.get("file") else "-",
                        }
                        for f in parsed["frames"]
                    ]
                    st.dataframe(frame_rows, width="stretch", hide_index=True)
        with st.expander("원본 크래시 로그 보기", expanded=not bool(run.get("parsed_json"))):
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

    # 요약 KPI
    total = len(runs)
    done_ok = sum(1 for r in runs if r["status"] in ("awaiting_approval", "done"))
    avg_sec = sum(r["total_ms"] for r in runs) / total / 1000
    done_with_rep = [r for r in runs if r["status"] == "done" and r["latest_report"]]
    edit_rate_str = (
        f"{100 * sum(1 for r in done_with_rep if r.get('latest_human_edited')) / len(done_with_rep):.0f}%"
        if done_with_rep else "-"
    )
    k = st.columns(4)
    k[0].metric("전체 실행", f"{total}건")
    k[1].metric("리포트 도달률", f"{100 * done_ok / total:.0f}%")
    k[2].metric("평균 소요 시간", f"{avg_sec:.1f}초")
    k[3].metric("사람 수정률 (Edit Rate)", edit_rate_str)

    # 필터 바
    f1, f2, f3 = st.columns([1.2, 1, 1.3])
    status_opts = sorted({r["status"] for r in runs})
    sel_status = f1.multiselect("상태 필터", status_opts, format_func=lambda s: STATUS_BADGE.get(s, s))
    sel_cat = f2.selectbox("분류 필터", ["전체"] + CATEGORIES)
    keyword = f3.text_input("검색", placeholder="실행 ID, 설정, 시나리오…").strip().lower()

    filtered = []
    for r in runs:
        rep = r["latest_report"]
        cat = rep["category"] if rep else "-"
        if sel_status and r["status"] not in sel_status:
            continue
        if sel_cat != "전체" and cat != sel_cat:
            continue
        if keyword and keyword not in f"{r['id']} {r['config_label']} {r['scenario_id'] or ''} {cat}".lower():
            continue
        filtered.append(r)

    rows = [
        {
            "id": r["id"],
            "시각": fmt_time(r["created_at"]),
            "상태": STATUS_BADGE.get(r["status"], r["status"]),
            "분류": r["latest_report"]["category"] if r["latest_report"] else "-",
            "수정": "✏️" if r.get("latest_human_edited") else "-",
            "설정": r["config_label"],
            "시나리오": r["scenario_id"] or "-",
            "비용($)": round(r["total_cost"], 4),
            "시간(초)": round(r["total_ms"] / 1000, 1),
            "도구": r["tool_calls"],
        }
        for r in filtered
    ]

    event = st.dataframe(
        rows,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
    )
    selected_rows = event.selection.rows if event and hasattr(event, "selection") else []
    if selected_rows:
        picked_id = rows[selected_rows[0]]["id"]
        if st.button(f"🔍 선택한 실행 `{picked_id}` 상세 보기", type="primary"):
            st.session_state["run_id"] = picked_id
            st.session_state["goto"] = "실행 상세"
            st.rerun()
    else:
        st.caption("행을 클릭하면 해당 실행의 상세 화면으로 바로 이동할 수 있어요.")


def page_eval() -> None:
    st.header("평가 결과")
    results_md = ROOT / "eval" / "results.md"
    results_csv = ROOT / "eval" / "results.csv"
    if not results_md.exists():
        st.info("아직 평가 결과가 없어요. `python -m eval.run_eval` 로 실행하세요.")
        return

    if results_csv.exists():
        import pandas as pd

        df = pd.read_csv(results_csv)
        if not df.empty:
            k = st.columns(4)
            k[0].metric("평가 실행 수", f"{len(df)}건")
            k[1].metric("비교 세팅 수", f"{df['config'].nunique()}개")
            k[2].metric("전체 완료율", f"{100 * df['completed'].mean():.0f}%")
            k[3].metric("환각 근거", f"{int(df['hallucinated'].sum())}건")
        t_md, t_csv = st.tabs(["📊 요약 리포트 (results.md)", "🗂️ 원자료 (results.csv)"])
        with t_md:
            st.markdown(results_md.read_text(encoding="utf-8"))
        with t_csv:
            st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.markdown(results_md.read_text(encoding="utf-8"))


{"새 분석": page_new, "실행 상세": page_detail, "실행 기록": page_history, "평가 결과": page_eval}[page]()
