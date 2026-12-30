"""Google Calendar OAuth 2.0 reminder integration (idempotent, WAT-timezone aware)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.core.config import get_settings
from app.core.database import Database, get_db, utc_now_iso
from app.core.timezone_utils import SessionSchedule, format_iso_utc, format_wat, get_session_schedule, utc_now


class GoogleCalendarReminderService:
    """Manages daily trading reminders in Nigerian time (Africa/Lagos) without duplicates."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.settings = get_settings()
        self.db = db or get_db()

    def get_status(self) -> Dict[str, Any]:
        configured = bool(self.settings.google_client_id and self.settings.google_client_secret)
        return {
            "enabled": self.settings.google_calendar_enabled,
            "configured": configured,
            "calendar_id": self.settings.google_calendar_id,
            "status": "CONNECTED" if (self.settings.google_calendar_enabled and configured) else "NOT_CONFIGURED",
            "oauth_scopes": ["https://www.googleapis.com/auth/calendar.events"],
        }

    def build_daily_reminders(self, schedule: SessionSchedule) -> List[Dict[str, Any]]:
        """Generate idempotent reminder records for a trading day in WAT."""
        d = schedule.ny_date.isoformat()
        specs = [
            ("prep", "ETHUSD Daily Trading Preparation", schedule.or_start_utc - timedelta(minutes=30), schedule.or_start_utc),
            ("or_start", "ETHUSD Opening Range Begins (09:30 NY)", schedule.or_start_utc, schedule.or_start_utc + timedelta(minutes=5)),
            ("or_end", "ETHUSD Opening Range Complete / Entry Window Open", schedule.or_end_utc, schedule.or_end_utc + timedelta(minutes=5)),
            ("entry_cutoff", "ETHUSD Trading Entry Cutoff (11:00 NY)", schedule.entry_cutoff_utc, schedule.entry_cutoff_utc + timedelta(minutes=5)),
            ("eod_close", "ETHUSD Mandatory Position Closing (16:00 NY)", schedule.eod_close_utc, schedule.eod_close_utc + timedelta(minutes=5)),
        ]
        if schedule.ny_date.weekday() == 4:  # Friday weekly review
            specs.append(
                (
                    "weekly_review",
                    "ETHUSD Weekly Trading Journal Review",
                    schedule.eod_close_utc + timedelta(minutes=30),
                    schedule.eod_close_utc + timedelta(minutes=60),
                )
            )

        items: List[Dict[str, Any]] = []
        with self.db.session() as conn:
            for key_suffix, title, start_utc, end_utc in specs:
                event_key = f"ethusd:{d}:{key_suffix}"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO calendar_reminders
                    (event_key, ny_date, title, starts_at_utc, ends_at_utc, enabled)
                    VALUES (?, ?, ?, ?, ?, 1)
                    """,
                    (event_key, d, title, format_iso_utc(start_utc), format_iso_utc(end_utc)),
                )
                row = conn.execute("SELECT * FROM calendar_reminders WHERE event_key = ?", (event_key,)).fetchone()
                rec = dict(row)
                rec["starts_at_wat"] = format_wat(start_utc, include_seconds=False)
                rec["ends_at_wat"] = format_wat(end_utc, include_seconds=False)
                items.append(rec)
        return items

    def set_reminder_enabled(self, event_key: str, enabled: bool, actor: str = "trader") -> Optional[Dict[str, Any]]:
        with self.db.session() as conn:
            cur = conn.execute(
                "UPDATE calendar_reminders SET enabled = ? WHERE event_key = ?",
                (1 if enabled else 0, event_key),
            )
            if not cur.rowcount:
                return None
            row = conn.execute("SELECT * FROM calendar_reminders WHERE event_key = ?", (event_key,)).fetchone()
        self.db.log_audit("INFO", "GCAL", actor, "TOGGLE_REMINDER", {"event_key": event_key, "enabled": enabled})
        return dict(row)

    def mark_synced(self, event_key: str, google_event_id: str) -> None:
        with self.db.session() as conn:
            conn.execute(
                "UPDATE calendar_reminders SET google_event_id = ?, synced_at_utc = ? WHERE event_key = ?",
                (google_event_id, utc_now_iso(), event_key),
            )

    @staticmethod
    def _ics_ts(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def generate_ics_feed(self, days_ahead: int = 30) -> str:
        """Generate an RFC 5545 .ics calendar feed with built-in alarm reminders (VALARM).

        Uses deterministic UIDs so subscribing/re-importing in Google Calendar never creates
        duplicates. Automatically accounts for America/New_York DST/EST transitions while
        labelling event descriptions in Nigerian time (Africa/Lagos, WAT, UTC+1).
        """
        now = utc_now()
        dtstamp = self._ics_ts(now)
        start_ny_date = get_session_schedule(now).ny_date
        lines: List[str] = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//ETHUSD Trading Assistant//WAT Schedule//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            "X-WR-CALNAME:ETHUSD Trading Schedule (WAT)",
            "X-WR-TIMEZONE:Africa/Lagos",
        ]

        for offset in range(max(1, min(days_ahead, 90))):
            target_date = start_ny_date + timedelta(days=offset)
            if target_date.weekday() >= 5:
                continue
            sched = get_session_schedule(ny_date=target_date)
            d_str = target_date.isoformat()
            ny_lbl = sched.ny_offset_label

            events = [
                ("prep", "ETHUSD Daily Trading Preparation", sched.or_start_utc - timedelta(minutes=30), sched.or_start_utc, "Complete daily preparation checklist before NY opening range begins.", 10),
                ("or_start", "ETHUSD Opening Range Begins (09:30 NY)", sched.or_start_utc, sched.or_start_utc + timedelta(minutes=5), f"Collect 6 completed M5 candles ({ny_lbl}).", 5),
                ("or_end", "ETHUSD Entry Window Opens (10:00 NY)", sched.or_end_utc, sched.or_end_utc + timedelta(minutes=5), f"Opening range complete. Monitor M5 closes outside ORH/ORL ({ny_lbl}).", 5),
                ("entry_cutoff", "ETHUSD Trading Entry Cutoff (11:00 NY)", sched.entry_cutoff_utc, sched.entry_cutoff_utc + timedelta(minutes=5), f"No new entries allowed after this time ({ny_lbl}).", 10),
                ("eod_close", "ETHUSD Mandatory Position Close (16:00 NY)", sched.eod_close_utc, sched.eod_close_utc + timedelta(minutes=5), f"Close all remaining intraday strategy positions ({ny_lbl}).", 15),
            ]
            if target_date.weekday() == 4:
                events.append((
                    "weekly_review",
                    "ETHUSD Weekly Trading Journal Review",
                    sched.eod_close_utc + timedelta(minutes=30),
                    sched.eod_close_utc + timedelta(minutes=60),
                    "Review weekly trades, win rate, strategy compliance, and notes.",
                    15,
                ))

            for key_suffix, summary, start_utc, end_utc, desc, alarm_min in events:
                wat_time = format_wat(start_utc, include_seconds=False)
                full_desc = f"{desc}\\nNigerian Time: {wat_time}\\nMode: Manual execution in MT5 only."
                lines.extend([
                    "BEGIN:VEVENT",
                    f"UID:ethusd-{d_str}-{key_suffix}@ethusd-trading-assistant",
                    f"DTSTAMP:{dtstamp}",
                    f"DTSTART:{self._ics_ts(start_utc)}",
                    f"DTEND:{self._ics_ts(end_utc)}",
                    f"SUMMARY:{summary}",
                    f"DESCRIPTION:{full_desc}",
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    f"TRIGGER:-PT{alarm_min}M",
                    f"DESCRIPTION:Reminder: {summary} ({wat_time})",
                    "END:VALARM",
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    "TRIGGER:-PT1M",
                    f"DESCRIPTION:Starting now: {summary}",
                    "END:VALARM",
                    "END:VEVENT",
                ])

        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"
