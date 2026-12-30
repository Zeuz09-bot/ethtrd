"""Maintainable economic-news and holiday exclusion calendar service.

Seeded 2027 dates are marked is_verified=False so the trader can verify, edit, add,
or remove dates as official BLS / Federal Reserve / NYSE schedules are released.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import Database, get_db, utc_now_iso


class EconomicCalendarService:
    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def list_events(self, year: Optional[int] = None) -> List[Dict[str, Any]]:
        with self.db.session() as conn:
            if year:
                rows = conn.execute(
                    "SELECT * FROM economic_events WHERE event_date LIKE ? ORDER BY event_date ASC, event_type ASC",
                    (f"{year}-%",),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM economic_events ORDER BY event_date ASC, event_type ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def check_date(self, target_date: date) -> Tuple[bool, List[Dict[str, Any]]]:
        """Return (is_restricted, matching_events) for a given NY trading date."""
        iso = target_date.isoformat()
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM economic_events WHERE event_date = ? AND impact = 'HIGH' ORDER BY event_type ASC",
                (iso,),
            ).fetchall()
        events = [dict(r) for r in rows]
        return (len(events) > 0, events)

    def add_event(
        self,
        event_date: str,
        event_type: str,
        title: str,
        impact: str = "HIGH",
        is_verified: bool = False,
        source_note: str = "",
        actor: str = "trader",
    ) -> Dict[str, Any]:
        # Validate ISO date format
        date.fromisoformat(event_date)
        ev_type = event_type.upper()
        if ev_type not in {"CPI", "FOMC", "HOLIDAY", "CUSTOM"}:
            raise ValueError("event_type must be CPI, FOMC, HOLIDAY, or CUSTOM.")
        now = utc_now_iso()
        with self.db.session() as conn:
            cur = conn.execute(
                """
                INSERT INTO economic_events
                (event_date, event_type, title, impact, is_verified, source_note, created_at_utc, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (event_date, ev_type, title.strip(), impact.upper(), 1 if is_verified else 0, source_note.strip(), now, now),
            )
            row = conn.execute("SELECT * FROM economic_events WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.db.log_audit("INFO", "CALENDAR", actor, "ADD_ECONOMIC_EVENT", {"date": event_date, "type": ev_type, "title": title})
        return dict(row)

    def update_event(
        self,
        event_id: int,
        *,
        is_verified: Optional[bool] = None,
        title: Optional[str] = None,
        source_note: Optional[str] = None,
        actor: str = "trader",
    ) -> Optional[Dict[str, Any]]:
        with self.db.session() as conn:
            existing = conn.execute("SELECT * FROM economic_events WHERE id = ?", (event_id,)).fetchone()
            if not existing:
                return None
            new_verified = existing["is_verified"] if is_verified is None else (1 if is_verified else 0)
            new_title = existing["title"] if title is None else title.strip()
            new_note = existing["source_note"] if source_note is None else source_note.strip()
            conn.execute(
                """
                UPDATE economic_events
                SET title = ?, is_verified = ?, source_note = ?, updated_at_utc = ?
                WHERE id = ?
                """,
                (new_title, new_verified, new_note, utc_now_iso(), event_id),
            )
            row = conn.execute("SELECT * FROM economic_events WHERE id = ?", (event_id,)).fetchone()
        self.db.log_audit("INFO", "CALENDAR", actor, "UPDATE_ECONOMIC_EVENT", {"id": event_id, "verified": bool(new_verified)})
        return dict(row)

    def delete_event(self, event_id: int, actor: str = "trader") -> bool:
        with self.db.session() as conn:
            cur = conn.execute("DELETE FROM economic_events WHERE id = ?", (event_id,))
        if cur.rowcount:
            self.db.log_audit("INFO", "CALENDAR", actor, "DELETE_ECONOMIC_EVENT", {"id": event_id})
        return cur.rowcount > 0
