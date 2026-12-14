"""평가 실행기 (PRD 9).

사용법:
  python -m eval.run_eval                       # 기본 세팅으로 전체 시나리오
  python -m eval.run_eval --configs base haiku no-review desc-v1
  python -m eval.run_eval --scenarios S01 S03 --configs base

결과: eval/results.md (세팅별 비교 표 + 실패 사례 표), eval/results.csv (실행별 원자료)
실제 API를 호출하므로 비용이 든다. 세팅 수 × 시나리오 수만큼 실행된다.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
sys.stdout.reconfigure(encoding="utf-8")  # Windows 콘솔(cp949)에서 이모지 출력 오류 방지

from crash_agent import agent, db, tools  # noqa: E402
from crash_agent.config import ROOT, AppConfig, Limits  # noqa: E402

EVAL_DIR = ROOT / "eval"

PRESETS: dict[str, AppConfig] = {
    "base": AppConfig(),  # 기본값: gemini-3.5-flash-lite (무료 등급)
    "gemini-hydrogen": AppConfig(investigator_model="gemini-4-hydrogen"),
    "haiku": AppConfig(investigator_model="claude-haiku-5-5"),
    "sonnet": AppConfig(investigator_model="claude-sonnet-5-5"),
    "opus": AppConfig(investigator_model="claude-opus-5-5"),
    "desc-v1": AppConfig(tool_description_version="v1"),
    "no-review": AppConfig(use_reviewer=False),
    "max8": AppConfig(limits=Limits(max_tool_calls=8)),
}

LINE_TOLERANCE = 5


def grade(run: dict, scenario: dict) -> dict:
    rep = db.latest_report(run["id"])
    report = rep["body"] if rep else None
    completed = run["status"] == "awaiting_approval" and rep is not None and rep["review_verdict"] in ("pass", "skipped")
    category_ok = bool(report) and report["category"] == scenario["expected_category"]
    location_ok = False
    hallucinated = False
    if report:
        for path, line in scenario["expected_locations"]:
            for ev in report["evidence"]:
                if ev["path"].replace("\\", "/").lstrip("/") == path and abs(ev["line"] - line) <= LINE_TOLERANCE:
                    location_ok = True
        hallucinated = bool(agent.evidence_problems(run["id"], report))
    has_report = report is not None
    format_ok = (not tools.validate_report(report)) if has_report else None
    return {
        "completed": completed, "has_report": has_report, "category_ok": category_ok,
        "location_ok": location_ok, "hallucinated": hallucinated, "format_ok": format_ok,
        "category": report["category"] if report else "-",
        "verdict": rep["review_verdict"] if rep else "-",
    }


def run_one(name: str, cfg: AppConfig, scenario: dict, trial: int = 1) -> dict:
    log_text = (ROOT / scenario["log"]).read_text(encoding="utf-8")
    run_id = db.create_run(log_text, scenario.get("note", ""), cfg.label(), agent.config_json(cfg),
                           scenario_id=scenario["id"])
    t0 = time.perf_counter()
    agent.run(run_id, cfg, on_event=lambda m: print(f"  [{scenario['id']}#{trial}] {m}"))
    wall = time.perf_counter() - t0
    run = db.get_run(run_id)
    g = grade(run, scenario)
    return {"config": name, "scenario": scenario["id"], "trial": trial, "run_id": run_id, "status": run["status"],
            "stop_reason": run["stop_reason"] or "", "seconds": round(wall, 1),
            "cost": round(run["total_cost"], 4), "tool_calls": run["tool_calls"],
            "tokens_in": run["total_tokens_in"], "tokens_out": run["total_tokens_out"], **g}


def summarize(rows: list[dict]) -> str:
    by_cfg: dict[str, list[dict]] = {}
    by_cfg_sc: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        by_cfg.setdefault(r["config"], []).append(r)
        by_cfg_sc.setdefault((r["config"], r["scenario"]), []).append(r)

    max_trials = max((len(v) for v in by_cfg_sc.values()), default=1)
    multi = max_trials > 1

    def pct(xs, key):
        return f"{100 * sum(1 for x in xs if x[key]) / len(xs):.0f}%"

    def format_pct(xs):
        submitted = [x for x in xs if x.get("has_report", x.get("format_ok") is not None)]
        if not submitted:
            return "-"
        return f"{100 * sum(1 for x in submitted if x['format_ok']) / len(submitted):.0f}%"

    def consistency_pct(cfg_name: str) -> str:
        groups = [v for (c, _s), v in by_cfg_sc.items() if c == cfg_name]
        all_ok = sum(
            1 for g in groups
            if all(x["completed"] and x["category_ok"] and x["location_ok"] and not x["hallucinated"] for x in g)
        )
        return f"{100 * all_ok / len(groups):.0f}%" if groups else "-"

    header_trials = f" × {max_trials}회" if multi else ""
    out = [f"# 평가 결과\n\n_{time.strftime('%Y-%m-%d %H:%M')} · 시나리오 {len({r['scenario'] for r in rows})}개{header_trials}_\n",
           "## 세팅별 비교\n"]
    if multi:
        out += [
            "| 세팅 | 실행 수 | 완료율 | 분류 정확도 | 위치 정확도 | 환각률 | 형식 정상률 | 전회 통과율 | 시간 평균(범위, 초) | 평균 비용($) | 평균 도구 호출 |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    else:
        out += [
            "| 세팅 | 실행 수 | 완료율 | 분류 정확도 | 위치 정확도 | 환각률 | 형식 정상률 | 평균 시간(초) | 평균 비용($) | 평균 도구 호출 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    for name, xs in by_cfg.items():
        n = len(xs)
        avg_s = sum(x["seconds"] for x in xs) / n
        if multi:
            lo_s, hi_s = min(x["seconds"] for x in xs), max(x["seconds"] for x in xs)
            out.append(
                f"| {name} | {n} | {pct(xs, 'completed')} | {pct(xs, 'category_ok')} | {pct(xs, 'location_ok')} | "
                f"{pct(xs, 'hallucinated')} | {format_pct(xs)} | {consistency_pct(name)} | "
                f"{avg_s:.1f} ({lo_s:.1f}~{hi_s:.1f}) | {sum(x['cost'] for x in xs) / n:.4f} | "
                f"{sum(x['tool_calls'] for x in xs) / n:.1f} |"
            )
        else:
            out.append(
                f"| {name} | {n} | {pct(xs, 'completed')} | {pct(xs, 'category_ok')} | {pct(xs, 'location_ok')} | "
                f"{pct(xs, 'hallucinated')} | {format_pct(xs)} | {avg_s:.1f} | "
                f"{sum(x['cost'] for x in xs) / n:.4f} | {sum(x['tool_calls'] for x in xs) / n:.1f} |"
            )

    if multi:
        out += [
            "\n## 반복 실행 편차 (시나리오별)\n",
            "| 세팅 | 시나리오 | 시도 | 완료 | 분류 정답 | 위치 정답 | 시간(초, min~max) | 도구 호출(min~max) | 분류 분포 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for (cfg_name, sc_id), g in by_cfg_sc.items():
            n = len(g)
            cats: dict[str, int] = {}
            for x in g:
                cats[x["category"]] = cats.get(x["category"], 0) + 1
            dist = ", ".join(f"{k}:{v}" for k, v in sorted(cats.items()))
            out.append(
                f"| {cfg_name} | {sc_id} | {n} | {sum(1 for x in g if x['completed'])}/{n} | "
                f"{sum(1 for x in g if x['category_ok'])}/{n} | {sum(1 for x in g if x['location_ok'])}/{n} | "
                f"{min(x['seconds'] for x in g):.1f}~{max(x['seconds'] for x in g):.1f} | "
                f"{min(x['tool_calls'] for x in g)}~{max(x['tool_calls'] for x in g)} | {dist} |"
            )

    fails = [r for r in rows
             if not (r["completed"] and r["category_ok"] and r["location_ok"] and r["format_ok"] is True)
             or r["hallucinated"]]
    out += ["\n## 실패 사례\n",
            "| 실행 ID | 세팅 | 시나리오 | 상태 | 분류(예측) | 문제 | 원인 단계 (직접 기입) | 개선 조치 (직접 기입) |",
            "|---|---|---|---|---|---|---|---|"]
    for r in fails:
        problems = []
        if not r["completed"]:
            problems.append(f"미완료({r['status']}: {r['stop_reason'][:60]})")
        if r.get("has_report", r.get("format_ok") is not None):
            if not r["category_ok"]:
                problems.append("분류 오답")
            if not r["location_ok"]:
                problems.append("위치 누락")
            if r["hallucinated"]:
                problems.append("환각 근거")
            if r["format_ok"] is False:
                problems.append("필드 형식 오염")
        sc_label = f"{r['scenario']} (#{r.get('trial', 1)})" if multi else r["scenario"]
        out.append(f"| {r['run_id']} | {r['config']} | {sc_label} | {r['status']} | {r['category']} | "
                   f"{', '.join(problems)} | | |")
    if not fails:
        out.append("| - | - | - | - | - | 없음 | | |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="+", default=["base"], choices=list(PRESETS))
    ap.add_argument("--scenarios", nargs="*")
    ap.add_argument("--runs", type=int, default=1, help="시나리오당 반복 실행 횟수 (기본 1)")
    args = ap.parse_args()
    if args.runs < 1:
        ap.error("--runs는 1 이상이어야 합니다.")

    scenarios = json.loads((EVAL_DIR / "scenarios.json").read_text(encoding="utf-8"))
    if args.scenarios:
        scenarios = [s for s in scenarios if s["id"] in args.scenarios]

    rows = []
    for name in args.configs:
        cfg = replace(PRESETS[name])
        for sc in scenarios:
            for trial in range(1, args.runs + 1):
                suffix = f" (시도 {trial}/{args.runs})" if args.runs > 1 else ""
                print(f"▶ {name} / {sc['id']} {sc['title']}{suffix}")
                rows.append(run_one(name, cfg, sc, trial=trial))

    with open(EVAL_DIR / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (EVAL_DIR / "results.md").write_text(summarize(rows), encoding="utf-8")
    print((EVAL_DIR / "results.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
