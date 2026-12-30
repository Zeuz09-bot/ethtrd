"""SQLite database layer with explicit UTC timestamps, audit log, and backup utility."""
from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core.config import get_settings

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'trader',
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_states (
    ny_date TEXT PRIMARY KEY,
    overall_status TEXT NOT NULL,
    or_high REAL,
    or_low REAL,
    or_width REAL,
    adr_14 REAL,
    or_adr_ratio REAL,
    buy_breakout_seen INTEGER NOT NULL DEFAULT 0,
    sell_breakout_seen INTEGER NOT NULL DEFAULT 0,
    trades_taken_today INTEGER NOT NULL DEFAULT 0,
    winning_trades_today INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checklist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ny_date TEXT NOT NULL,
    item_key TEXT NOT NULL,
    item_order INTEGER NOT NULL,
    label TEXT NOT NULL,
    verification_mode TEXT NOT NULL CHECK(verification_mode IN ('AUTO', 'MANUAL')),
    status TEXT NOT NULL CHECK(status IN ('PENDING', 'CONFIRMED', 'FAILED')),
    evidence TEXT DEFAULT '',
    updated_at_utc TEXT NOT NULL,
    UNIQUE(ny_date, item_key)
);

CREATE TABLE IF NOT EXISTS signals (
    signal_id TEXT PRIMARY KEY,
    ny_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
    entry_price REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL NOT NULL,
    risk_reward REAL NOT NULL,
    or_high REAL NOT NULL,
    or_low REAL NOT NULL,
    adr_14 REAL NOT NULL,
    spread_usd REAL NOT NULL,
    confirmation_candle_utc TEXT NOT NULL,
    checklist_completion_pct REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'EXPIRED', 'INVALIDATED')),
    approval_channel TEXT,
    approved_by TEXT,
    decision_at_utc TEXT,
    expires_at_utc TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signal_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    response_text TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    reason TEXT NOT NULL,
    received_at_utc TEXT NOT NULL,
    FOREIGN KEY(signal_id) REFERENCES signals(signal_id)
);

CREATE TABLE IF NOT EXISTS journal_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mt5_ticket TEXT UNIQUE,
    signal_id TEXT,
    match_type TEXT NOT NULL DEFAULT 'UNMATCHED' CHECK(match_type IN ('AUTO_MATCHED', 'MANUAL_LINKED', 'UNMATCHED')),
    ny_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('BUY', 'SELL')),
    entry_price REAL NOT NULL,
    exit_price REAL,
    stop_loss REAL,
    take_profit REAL,
    lot_size REAL NOT NULL,
    profit_loss REAL,
    commission REAL DEFAULT 0.0,
    swap REAL DEFAULT 0.0,
    rr_achieved REAL,
    duration_seconds INTEGER,
    opened_at_utc TEXT NOT NULL,
    closed_at_utc TEXT,
    checklist_snapshot_json TEXT DEFAULT '{}',
    followed_strategy INTEGER,
    notes TEXT DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS economic_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_date TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('CPI', 'FOMC', 'HOLIDAY', 'CUSTOM')),
    title TEXT NOT NULL,
    impact TEXT NOT NULL DEFAULT 'HIGH',
    is_verified INTEGER NOT NULL DEFAULT 0,
    source_note TEXT DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE(event_date, event_type, title)
);

CREATE TABLE IF NOT EXISTS calendar_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    ny_date TEXT NOT NULL,
    google_event_id TEXT,
    title TEXT NOT NULL,
    starts_at_utc TEXT NOT NULL,
    ends_at_utc TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    synced_at_utc TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL,
    category TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS integration_settings (
    key TEXT PRIMARY KEY,
    value_encrypted TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
"""

# Seeded initial 2027 dates — EXPLICITLY marked is_verified=0 (must be verified against official calendars).
INITIAL_2027_EXCLUSIONS = [
    ("2027-01-01", "HOLIDAY", "New Year's Day (Initial Placeholder)", "HIGH"),
    ("2027-01-13", "CPI", "US CPI Release (Initial Estimate — Verify)", "HIGH"),
    ("2027-01-27", "FOMC", "FOMC Rate Decision (Initial Estimate — Verify)", "HIGH"),
    ("2027-02-15", "HOLIDAY", "Presidents' Day (Initial Placeholder)", "HIGH"),
    ("2027-03-17", "FOMC", "FOMC Rate Decision (Initial Estimate — Verify)", "HIGH"),
    ("2027-07-05", "HOLIDAY", "Independence Day Observed (Initial Placeholder)", "HIGH"),
    ("2027-11-25", "HOLIDAY", "Thanksgiving Day (Initial Placeholder)", "HIGH"),
    ("2027-12-25", "HOLIDAY", "Christmas Day (Initial Placeholder)", "HIGH"),
]

_lock = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    def __init__(self, db_path: Optional[Path] = None) -> None:
        settings = get_settings()
        self.db_path = db_path or settings.sqlite_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        with _lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        with self.session() as conn:
            conn.executescript(SCHEMA_SQL)
            now = utc_now_iso()
            for ev_date, ev_type, title, impact in INITIAL_2027_EXCLUSIONS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO economic_events
                    (event_date, event_type, title, impact, is_verified, source_note, created_at_utc, updated_at_utc)
                    VALUES (?, ?, ?, ?, 0, 'Initial seed data — verify against BLS/Fed/NYSE calendar', ?, ?)
                    """,
                    (ev_date, ev_type, title, impact, now, now),
                )

    def log_audit(self, level: str, category: str, actor: str, action: str, details: Optional[Dict[str, Any]] = None) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (level, category, actor, action, details_json, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (level.upper(), category, actor, action, json.dumps(details or {}, default=str), utc_now_iso()),
            )

    def fetch_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                "SELECT id, level, category, actor, action, details_json, created_at_utc FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "level": r["level"],
                "category": r["category"],
                "actor": r["actor"],
                "action": r["action"],
                "details": json.loads(r["details_json"] or "{}"),
                "created_at_utc": r["created_at_utc"],
            }
            for r in rows
        ]

    def backup(self, backup_dir: Optional[Path] = None) -> Path:
        settings = get_settings()
        target_dir = backup_dir or Path(settings.backup_dir)
        if not target_dir.is_absolute():
            target_dir = Path(__file__).resolve().parents[2] / target_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dest = target_dir / f"ethusd_assistant_{stamp}.db"
        with _lock:
            shutil.copy2(self.db_path, dest)
        return dest


_db_instance: Optional[Database] = None


def get_db() -> Database:
    global _db_instance
    if _db_instance is None:
        _db_instance = Database()
    return _db_instance
