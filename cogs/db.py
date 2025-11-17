# core/db.py
from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from core.config import DB_PATH

@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()

def _ensure_schema():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id   INTEGER NOT NULL,
            amount    INTEGER NOT NULL,
            reason    TEXT,
            added_by  INTEGER,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS rates (
            event_type TEXT PRIMARY KEY,
            kill_win_rate INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            starts_at TEXT
        );
        CREATE TABLE IF NOT EXISTS signups (
            event_id INTEGER,
            user_id  INTEGER,
            UNIQUE(event_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS event_kills (
            event_id INTEGER,
            user_id  INTEGER,
            kills    INTEGER DEFAULT 0
        );
        """)
        conn.commit()

_ensure_schema()
