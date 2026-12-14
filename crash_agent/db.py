"""SQLite 상태 저장소 (PRD 5.2).

- runs: 실행 단위 상태와 누적 지표, 대화 이력 체크포인트(messages_json)
- steps: trace (LLM 호출, 도구 호출 한 건씩)
- reports: 최종 리포트와 검토 결과, 이슈 링크
- read_ranges: 이번 실행에서 실제로 읽은 코드 범위 (검토 근거)
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import DB_PATH
from .log_parser import mask_user_paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    crash_log TEXT NOT NULL,
    note TEXT,
    config_label TEXT,
    config_json TEXT,
    messages_json TEXT,
    parsed_json TEXT,
    stop_reason TEXT,
    review_rounds INTEGER DEFAULT 0,
    report_retries INTEGER DEFAULT 0,
    tool_calls INTEGER DEFAULT 0,
    total_tokens_in INTEGER DEFAULT 0,
    total_tokens_out INTEGER DEFAULT 0,
    total_cost REAL DEFAULT 0,
    total_ms REAL DEFAULT 0,
    scenario_id TEXT,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS steps (
    run_id TEXT, seq INTEGER, agent TEXT, type TEXT, tool_name TEXT,
    reason TEXT, input TEXT, output TEXT,
    tokens_in INTEGER, tokens_out INTEGER, cost REAL, ms REAL, error TEXT,
    created_at REAL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY, run_id TEXT, body_json TEXT,
    review_verdict TEXT, review_notes TEXT, issue_url TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS read_ranges (
    run_id TEXT, path TEXT, start_line INTEGER, end_line INTEGER
);
CREATE INDEX IF NOT EXISTS idx_reports_run_created ON reports(run_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_read_ranges_run ON read_ranges(run_id);
"""

# 진행 중으로 보고 "이어서 실행"을 허용하는 상태
RESUMABLE = {"queued", "investigating", "reviewing", "stopped"}
TERMINAL = {"done", "rejected", "failed"}

_init_lock = threading.Lock()
_initialized_dbs: set[Path] = set()


def _ensure_initialized(conn: sqlite3.Connection, resolved: Path) -> None:
    if resolved in _initialized_dbs and resolved.exists():
        return
    with _init_lock:
        if resolved not in _initialized_dbs or not resolved.exists():
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            _initialized_dbs.add(resolved)


@contextmanager
def connect(path: Path | None = None):
    target = path if path is not None else DB_PATH
    resolved = target.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        _ensure_initialized(conn, resolved)
        yield conn
        conn.commit()
    finally:
        conn.close()


def create_run(crash_log: str, note: str, config_label: str, config_json: str,
               scenario_id: str | None = None) -> str:
    run_id = uuid.uuid4().hex[:12]
    masked_log = mask_user_paths(crash_log)
    with connect() as c:
        c.execute(
            "INSERT INTO runs (id, status, crash_log, note, config_label, config_json,"
            " scenario_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, "queued", masked_log, note, config_label, config_json, scenario_id, time.time()),
        )
    return run_id


def get_run(run_id: str) -> dict[str, Any] | None:
    with connect() as c:
        row = c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as c:
        rows = c.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def list_runs_with_latest_report(limit: int = 200) -> list[dict[str, Any]]:
    """실행 목록과 각 실행의 최신 리포트 본문을 단일 쿼리로 조회한다 (N+1 방지)."""
    sql = """
        SELECT r.*, rep.body_json AS latest_report_json,
               rep.review_verdict AS latest_review_verdict,
               rep.issue_url AS latest_issue_url
        FROM runs r
        LEFT JOIN (
            SELECT run_id, body_json, review_verdict, issue_url,
                   ROW_NUMBER() OVER (PARTITION BY run_id ORDER BY created_at DESC, rowid DESC) AS rn
            FROM reports
        ) rep ON rep.run_id = r.id AND rep.rn = 1
        ORDER BY r.created_at DESC
        LIMIT ?
    """
    with connect() as c:
        rows = c.execute(sql, (limit,)).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        raw = d.pop("latest_report_json", None)
        d["latest_report"] = json.loads(raw) if raw else None
        out.append(d)
    return out


def update_run(run_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))


def add_metrics(run_id: str, tokens_in: int = 0, tokens_out: int = 0,
                cost: float = 0.0, ms: float = 0.0, tool_calls: int = 0) -> None:
    with connect() as c:
        c.execute(
            "UPDATE runs SET total_tokens_in=total_tokens_in+?, total_tokens_out=total_tokens_out+?,"
            " total_cost=total_cost+?, total_ms=total_ms+?, tool_calls=tool_calls+? WHERE id=?",
            (tokens_in, tokens_out, cost, ms, tool_calls, run_id),
        )


def save_messages(run_id: str, messages: list[dict]) -> None:
    update_run(run_id, messages_json=json.dumps(messages, ensure_ascii=False))


def load_messages(run_id: str) -> list[dict]:
    run = get_run(run_id)
    return json.loads(run["messages_json"]) if run and run["messages_json"] else []


def add_step(run_id: str, agent: str, type_: str, *, tool_name: str | None = None,
             reason: str | None = None, input_: Any = None, output: Any = None,
             tokens_in: int = 0, tokens_out: int = 0, cost: float = 0.0,
             ms: float = 0.0, error: str | None = None) -> None:
    def dump(v: Any) -> str | None:
        if v is None or isinstance(v, str):
            return v
        return json.dumps(v, ensure_ascii=False)

    with connect() as c:
        seq = c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM steps WHERE run_id=?", (run_id,)).fetchone()[0]
        c.execute(
            "INSERT INTO steps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, seq, agent, type_, tool_name, reason, dump(input_), dump(output),
             tokens_in, tokens_out, cost, ms, error, time.time()),
        )


def list_steps(run_id: str) -> list[dict[str, Any]]:
    with connect() as c:
        rows = c.execute("SELECT * FROM steps WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    return [dict(r) for r in rows]


def add_read_range(run_id: str, path: str, start: int, end: int) -> None:
    with connect() as c:
        c.execute("INSERT INTO read_ranges VALUES (?,?,?,?)", (run_id, path, start, end))


def list_read_ranges(run_id: str) -> list[tuple[str, int, int]]:
    with connect() as c:
        rows = c.execute("SELECT path, start_line, end_line FROM read_ranges WHERE run_id=?", (run_id,)).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def save_report(run_id: str, body: dict) -> str:
    report_id = uuid.uuid4().hex[:12]
    with connect() as c:
        c.execute(
            "INSERT INTO reports (id, run_id, body_json, created_at) VALUES (?,?,?,?)",
            (report_id, run_id, json.dumps(body, ensure_ascii=False), time.time()),
        )
    return report_id


def latest_report(run_id: str) -> dict[str, Any] | None:
    with connect() as c:
        row = c.execute(
            "SELECT * FROM reports WHERE run_id=? ORDER BY created_at DESC LIMIT 1", (run_id,)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["body"] = json.loads(d["body_json"])
    return d


def update_report(report_id: str, **fields: Any) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE reports SET {cols} WHERE id=?", (*fields.values(), report_id))


def runs_today() -> int:
    since = time.time() - 24 * 3600
    with connect() as c:
        return c.execute("SELECT COUNT(*) FROM runs WHERE created_at>?", (since,)).fetchone()[0]
