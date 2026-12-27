"""SQLite persistence. One connection, serialised by a lock: simple and safe for a single-process deployment."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Any, Iterable

from . import clock
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    api_key TEXT NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ndrs (
    tenant_id TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    brand TEXT,
    reason_code TEXT,
    payload TEXT NOT NULL,
    source TEXT,
    received_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, ndr_id)
);
CREATE INDEX IF NOT EXISTS ix_ndrs_awb ON ndrs(tenant_id, awb);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    ndr_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    brand TEXT,
    reason_code TEXT,
    language TEXT,
    status TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'bot',
    stage TEXT,
    draft TEXT NOT NULL DEFAULT '{}',
    outcome TEXT,
    customer_token TEXT,
    phone_hash TEXT,
    redirects INTEGER NOT NULL DEFAULT 0,
    pin_failures INTEGER NOT NULL DEFAULT 0,
    reminders INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    first_reply_at TEXT,
    last_customer_at TEXT,
    last_bot_at TEXT,
    resolved_at TEXT,
    close_reason TEXT,
    assignee TEXT,
    needs_attention INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_conv_awb ON conversations(tenant_id, awb);
CREATE INDEX IF NOT EXISTS ix_conv_status ON conversations(status);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    language TEXT,
    meta TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    conversation_id TEXT,
    type TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_awb ON events(tenant_id, awb, id);
CREATE TABLE IF NOT EXISTS tms_writes (
    idempotency_key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    awb TEXT NOT NULL,
    conversation_id TEXT,
    action TEXT NOT NULL,
    request TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    response TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS optouts (
    tenant_id TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, scope_key)
);
CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_inr REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


class DB:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            if path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, tuple(params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self.lock:
            row = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def insert(self, table: str, row: dict, or_ignore: bool = False) -> int:
        cols = ",".join(row)
        qs = ",".join("?" for _ in row)
        verb = "INSERT OR IGNORE" if or_ignore else "INSERT"
        with self.lock:
            cur = self.conn.execute(f"{verb} INTO {table} ({cols}) VALUES ({qs})", tuple(row.values()))
            return cur.lastrowid

    def update(self, table: str, key: str, key_val: Any, fields: dict) -> None:
        sets = ",".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE {table} SET {sets} WHERE {key}=?", (*fields.values(), key_val))

    # --- domain helpers -------------------------------------------------
    def add_event(self, tenant_id: str, awb: str, type_: str, detail: Any = None, conversation_id: str | None = None) -> None:
        self.insert(
            "events",
            {
                "tenant_id": tenant_id,
                "awb": awb,
                "conversation_id": conversation_id,
                "type": type_,
                "detail": json.dumps(detail, ensure_ascii=False) if detail is not None else None,
                "created_at": clock.iso(),
            },
        )


_db: DB | None = None


def get_db() -> DB:
    global _db
    if _db is None:
        _db = DB(settings.db_path)
    return _db


def reset_db(path: str | None = None) -> DB:
    """Used by tests and the eval harness to get a clean database."""
    global _db
    _db = DB(path or settings.db_path)
    return _db
