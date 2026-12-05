"""SQLite 放行记录：按申请号幂等，重试直接返回原回执。"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from .config import settings


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or settings.db_path
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS approvals (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                request_no   TEXT NOT NULL UNIQUE,
                pool         TEXT NOT NULL,
                status       TEXT NOT NULL CHECK (status IN ('APPROVED', 'REJECTED')),
                payload      TEXT NOT NULL,
                created_at   TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_approvals_pool ON approvals(pool, id)")


def get_receipt(request_no: str, db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT payload FROM approvals WHERE request_no = ?", (request_no,)
        ).fetchone()
    return json.loads(row["payload"]) if row else None


def save_receipt(request_no: str, pool: str, status: str, payload: dict[str, Any],
                 db_path: Optional[str] = None) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO approvals (request_no, pool, status, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (request_no, pool, status, json.dumps(payload, ensure_ascii=False),
             datetime.now(timezone.utc).isoformat()),
        )


def latest_approved(pool: str, db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """同池最近一次 APPROVED 回执（id 自增保证顺序），用于下一批闸门。"""
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT payload FROM approvals WHERE pool = ? AND status = 'APPROVED' ORDER BY id DESC LIMIT 1",
            (pool,),
        ).fetchone()
    return json.loads(row["payload"]) if row else None
