# core/db.py
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

# Lies DB_PATH aus core.config, aber ohne zirkuläre Importe
try:
    from core.config import DB_PATH
except Exception:
    # Fallback: gleiche Datei im Projekt-Root
    DB_PATH = "regbot.db"

_DB_LOCK = threading.RLock()

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(
        DB_PATH,
        timeout=30,             # Grund-Timeout
        check_same_thread=False # erlaubt Zugriff aus mehreren Tasks/Threads
    )
    conn.row_factory = sqlite3.Row
    # Robustere Settings für parallele Zugriffe
    conn.execute("PRAGMA journal_mode=WAL;")   # Write-Ahead Logging
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=10000;") # bis zu 10s warten, statt sofort 'locked'
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn

@contextmanager
def db():
    """
    Thread-sicherer Context-Manager.
    Nutzt eine globale RLock, um Kollisionen beim Verbindungsaufbau
    und bei schnellen Folge-Statements zu vermeiden.
    """
    with _DB_LOCK:
        conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass

def exec_retry(conn: sqlite3.Connection, sql: str, params=(), *, retries: int = 10, delay: float = 0.25):
    """
    Führt ein Statement mit Retry bei 'database is locked' aus.
    Nutze das für CREATE/INSERT/UPDATE/DELETE – überall wo's eng werden kann.
    """
    attempt = 0
    while True:
        try:
            cur = conn.execute(sql, params)
            return cur
        except sqlite3.OperationalError as e:
            msg = str(e).lower()
            if "database is locked" in msg or "database is busy" in msg or "database table is locked" in msg:
                attempt += 1
                if attempt > retries:
                    raise
                time.sleep(delay)
                continue
            raise

def init_schema_minimal():
    """
    Optional: ein paar Tabellen anlegen, falls sie fehlen.
    Aufrufen kannst du das in main.py vor dem Bot-Start – ist idempotent.
    """
    with db() as conn:
        # Beispiel-Tabellen, nur wenn ihr sie nutzt:
        exec_retry(conn, """
            CREATE TABLE IF NOT EXISTS registrations_app (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                fullname TEXT NOT NULL,
                gamer_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)
        exec_retry(conn, """
            CREATE TABLE IF NOT EXISTS payouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL
            )
        """)
        exec_retry(conn, """
            CREATE TABLE IF NOT EXISTS sanctions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                amount INTEGER NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL
            )
        """)
