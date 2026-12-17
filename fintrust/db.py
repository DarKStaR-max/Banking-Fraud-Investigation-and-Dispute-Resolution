from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .schemas import utcnow

GENESIS_HASH = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    complaint_text TEXT NOT NULL,
    allegation_type TEXT,
    reported_location TEXT,
    intake_json TEXT,
    status TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_by_role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    latest_run_id TEXT,
    final_route TEXT,
    review_priority TEXT
);

CREATE TABLE IF NOT EXISTS investigations (
    run_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    runtime TEXT NOT NULL,
    status TEXT NOT NULL,
    report_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    finalized_at TEXT
);

CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL UNIQUE REFERENCES cases(case_id),
    run_id TEXT NOT NULL REFERENCES investigations(run_id),
    reviewer_id TEXT NOT NULL,
    reviewer_role TEXT NOT NULL,
    decision TEXT NOT NULL,
    recommended_route TEXT NOT NULL,
    final_route TEXT NOT NULL,
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    case_id TEXT,
    ts TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_events(case_id);

CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS reviews_no_update BEFORE UPDATE ON reviews
BEGIN SELECT RAISE(ABORT, 'reviews are immutable'); END;
CREATE TRIGGER IF NOT EXISTS reviews_no_delete BEFORE DELETE ON reviews
BEGIN SELECT RAISE(ABORT, 'reviews are immutable'); END;
"""


def _event_hash(prev_hash: str, record: dict[str, Any]) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------ cases

    def insert_case(self, record: dict[str, Any]) -> None:
        now = utcnow()
        row = {**record, "created_at": now, "updated_at": now}
        cols = ", ".join(row)
        params = ", ".join(f":{k}" for k in row)
        with self.connect() as conn:
            conn.execute(f"INSERT INTO cases ({cols}) VALUES ({params})", row)

    def update_case(self, case_id: str, **fields: Any) -> None:
        fields["updated_at"] = utcnow()
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        with self.connect() as conn:
            conn.execute(f"UPDATE cases SET {assignments} WHERE case_id = :case_id", {**fields, "case_id": case_id})

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        return dict(row) if row else None

    def list_cases(self, customer_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM cases WHERE 1=1", []
        if customer_id:
            sql, args = sql + " AND customer_id = ?", [*args, customer_id]
        if status:
            sql, args = sql + " AND status = ?", [*args, status]
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY created_at DESC", args)]

    def next_case_id(self) -> str:
        with self.connect() as conn:
            rows = conn.execute("SELECT case_id FROM cases WHERE case_id LIKE 'BFS-FRD-%'").fetchall()
        nums = [int(r["case_id"].split("-")[-1]) for r in rows]
        return f"BFS-FRD-{max([5000, *nums]) + 1:04d}"

    # ------------------------------------------------------------ investigations

    def insert_investigation(self, run_id: str, case_id: str, runtime: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO investigations (run_id, case_id, runtime, status, created_at) VALUES (?, ?, ?, ?, ?)",
                (run_id, case_id, runtime, "RUNNING", utcnow()),
            )

    def update_investigation(self, run_id: str, **fields: Any) -> None:
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        with self.connect() as conn:
            conn.execute(f"UPDATE investigations SET {assignments} WHERE run_id = :run_id", {**fields, "run_id": run_id})

    def get_investigation(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM investigations WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_investigations(self, case_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM investigations WHERE case_id = ? ORDER BY created_at", (case_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ reviews

    def insert_review(self, record: dict[str, Any]) -> None:
        cols = ", ".join(record)
        params = ", ".join(f":{k}" for k in record)
        with self.connect() as conn:
            conn.execute(f"INSERT INTO reviews ({cols}) VALUES ({params})", record)

    def get_review(self, case_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM reviews WHERE case_id = ?", (case_id,)).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------ audit

    def append_audit(
        self, event_type: str, actor_id: str, actor_role: str, case_id: str | None = None, payload: dict | None = None
    ) -> str:
        event_id = f"EVT-{uuid.uuid4().hex[:16].upper()}"
        record = {
            "event_id": event_id,
            "case_id": case_id,
            "ts": utcnow(),
            "actor_id": actor_id,
            "actor_role": actor_role,
            "event_type": event_type,
            "payload_json": json.dumps(payload or {}, sort_keys=True, default=str),
        }
        with self.connect() as conn:
            last = conn.execute("SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
            prev_hash = last["hash"] if last else GENESIS_HASH
            record["prev_hash"] = prev_hash
            record["hash"] = _event_hash(prev_hash, {k: v for k, v in record.items() if k != "prev_hash"})
            cols = ", ".join(record)
            params = ", ".join(f":{k}" for k in record)
            conn.execute(f"INSERT INTO audit_events ({cols}) VALUES ({params})", record)
        return event_id

    def audit_events(self, case_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM audit_events", ()
        if case_id:
            sql, args = sql + " WHERE case_id = ?", (case_id,)
        with self.connect() as conn:
            rows = conn.execute(sql + " ORDER BY seq", args).fetchall()
        events = []
        for r in rows:
            e = dict(r)
            e["payload"] = json.loads(e.pop("payload_json"))
            events.append(e)
        return events

    def verify_audit_chain(self) -> dict[str, Any]:
        with self.connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM audit_events ORDER BY seq")]
        prev = GENESIS_HASH
        for r in rows:
            expected = _event_hash(
                prev, {k: r[k] for k in ("event_id", "case_id", "ts", "actor_id", "actor_role", "event_type", "payload_json")}
            )
            if r["prev_hash"] != prev or r["hash"] != expected:
                return {"valid": False, "events_checked": len(rows), "broken_at_seq": r["seq"]}
            prev = r["hash"]
        return {"valid": True, "events_checked": len(rows), "head_hash": prev}
