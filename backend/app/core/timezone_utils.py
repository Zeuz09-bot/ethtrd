"""IANA timezone conversion engine for America/New_York <-> UTC <-> Africa/Lagos.

Never uses a permanently fixed UTC offset for New York.
All persisted timestamps are UTC; all displayed timestamps are Africa/Lagos (WAT, UTC+1).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Optional
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
WAT_TZ = ZoneInfo("Africa/Lagos")
UTC_TZ = timezone.utc

# Strategy schedule in New York local time
NY_OR_START = time(9, 30)
NY_OR_END = time(10, 0)
NY_ENTRY_CUTOFF = time(11, 0)
NY_EOD_CLOSE = time(16, 0)


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC_TZ)


def to_utc(dt: datetime, assume_tz: Optional[ZoneInfo] = None) -> datetime:
    """Normalize a datetime to UTC."""
    if dt.tzinfo is None:
        if assume_tz is None:
            raise ValueError("Naive datetime passed to to_utc without assume_tz.")
        dt = dt.replace(tzinfo=assume_tz)
    return dt.astimezone(UTC_TZ)


def to_ny(dt: datetime) -> datetime:
    """Convert an aware datetime to America/New_York."""
    return to_utc(dt).astimezone(NY_TZ)


def to_wat(dt: datetime) -> datetime:
    """Convert an aware datetime to Africa/Lagos (WAT, UTC+1)."""
    return to_utc(dt).astimezone(WAT_TZ)


def format_wat(dt: datetime, include_seconds: bool = True) -> str:
    """Format an aware datetime as human-readable Nigerian time."""
    wat_dt = to_wat(dt)
    fmt = "%Y-%m-%d %H:%M:%S WAT" if include_seconds else "%H:%M WAT"
    return wat_dt.strftime(fmt)


def format_wat_time(dt: datetime) -> str:
    return to_wat(dt).strftime("%H:%M")


def format_iso_utc(dt: datetime) -> str:
    return to_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def ny_local_to_utc(target_date: date, local_time: time) -> datetime:
    """Convert a New York calendar date + local time to UTC using IANA DST rules."""
    ny_dt = datetime.combine(target_date, local_time, tzinfo=NY_TZ)
    return ny_dt.astimezone(UTC_TZ)


def is_ny_dst(dt: datetime) -> bool:
    """Return True if America/New_York is observing Daylight Saving Time (EDT) at dt."""
    ny_dt = to_ny(dt)
    dst = ny_dt.dst()
    return bool(dst and dst.total_seconds() != 0)


def ny_utc_offset_hours(dt: datetime) -> float:
    """Return New York UTC offset in hours at dt (-4.0 EDT or -5.0 EST)."""
    offset = to_ny(dt).utcoffset()
    return offset.total_seconds() / 3600.0 if offset else 0.0


def broker_timestamp_to_utc(epoch_seconds: int, broker_offset_hours: float = 0.0) -> datetime:
    """Convert MT5 broker server epoch timestamp to true UTC.

    MT5 Python API returns bar/tick timestamps shifted by broker server UTC offset.
    Subtracting broker_offset_hours restores true UTC.
    """
    return datetime.fromtimestamp(epoch_seconds, tz=UTC_TZ) - timedelta(hours=broker_offset_hours)


@dataclass(frozen=True)
class SessionSchedule:
    ny_date: date
    is_dst: bool
    ny_offset_label: str
    or_start_utc: datetime
    or_end_utc: datetime
    entry_cutoff_utc: datetime
    eod_close_utc: datetime

    def to_dict(self, now_utc: Optional[datetime] = None) -> Dict[str, object]:
        now = to_utc(now_utc) if now_utc else utc_now()
        stage = determine_session_stage(now, self)

        def secs_until(target: datetime) -> int:
            return max(0, int((target - now).total_seconds()))

        return {
            "ny_date": self.ny_date.isoformat(),
            "ny_timezone": "America/New_York",
            "display_timezone": "Africa/Lagos",
            "is_ny_dst": self.is_dst,
            "ny_offset_label": self.ny_offset_label,
            "wat_offset_label": "WAT (UTC+1)",
            "stage": stage,
            "now_utc": format_iso_utc(now),
            "now_wat": format_wat(now),
            "now_ny": to_ny(now).strftime("%Y-%m-%d %H:%M:%S %Z"),
            "is_weekend": self.ny_date.weekday() >= 5,
            "milestones": {
                "opening_range_start": {
                    "label": "Opening Range Begins",
                    "ny": NY_OR_START.strftime("%H:%M"),
                    "wat": format_wat_time(self.or_start_utc),
                    "utc": format_iso_utc(self.or_start_utc),
                    "seconds_remaining": secs_until(self.or_start_utc),
                },
                "opening_range_end": {
                    "label": "Opening Range Finishes / Trading Window Opens",
                    "ny": NY_OR_END.strftime("%H:%M"),
                    "wat": format_wat_time(self.or_end_utc),
                    "utc": format_iso_utc(self.or_end_utc),
                    "seconds_remaining": secs_until(self.or_end_utc),
                },
                "entry_cutoff": {
                    "label": "Trading Entry Cutoff",
                    "ny": NY_ENTRY_CUTOFF.strftime("%H:%M"),
                    "wat": format_wat_time(self.entry_cutoff_utc),
                    "utc": format_iso_utc(self.entry_cutoff_utc),
                    "seconds_remaining": secs_until(self.entry_cutoff_utc),
                },
                "eod_close": {
                    "label": "Mandatory Position Closing",
                    "ny": NY_EOD_CLOSE.strftime("%H:%M"),
                    "wat": format_wat_time(self.eod_close_utc),
                    "utc": format_iso_utc(self.eod_close_utc),
                    "seconds_remaining": secs_until(self.eod_close_utc),
                },
            },
        }


def get_session_schedule(ref_utc: Optional[datetime] = None, ny_date: Optional[date] = None) -> SessionSchedule:
    """Build the exact UTC/WAT session schedule for a New York trading date."""
    now = to_utc(ref_utc) if ref_utc else utc_now()
    target_date = ny_date or to_ny(now).date()

    or_start = ny_local_to_utc(target_date, NY_OR_START)
    or_end = ny_local_to_utc(target_date, NY_OR_END)
    entry_cutoff = ny_local_to_utc(target_date, NY_ENTRY_CUTOFF)
    eod_close = ny_local_to_utc(target_date, NY_EOD_CLOSE)

    dst = is_ny_dst(or_start)
    offset_label = "EDT (UTC-4)" if dst else "EST (UTC-5)"

    return SessionSchedule(
        ny_date=target_date,
        is_dst=dst,
        ny_offset_label=offset_label,
        or_start_utc=or_start,
        or_end_utc=or_end,
        entry_cutoff_utc=entry_cutoff,
        eod_close_utc=eod_close,
    )


def determine_session_stage(now_utc: datetime, schedule: SessionSchedule) -> str:
    """Return high-level session stage for a given UTC moment."""
    now = to_utc(now_utc)
    if schedule.ny_date.weekday() >= 5:
        return "WEEKEND_CLOSED"
    if now < schedule.or_start_utc:
        return "WAITING_FOR_SESSION"
    if schedule.or_start_utc <= now < schedule.or_end_utc:
        return "PREPARING"
    if schedule.or_end_utc <= now < schedule.entry_cutoff_utc:
        return "MONITORING_MARKET"
    if schedule.entry_cutoff_utc <= now < schedule.eod_close_utc:
        return "ENTRY_CUTOFF_ACTIVE"
    return "TRADING_WINDOW_CLOSED"


def verify_wat_conversion_invariant(schedule: SessionSchedule) -> bool:
    """Verify that WAT conversion matches expected UTC+1 delta without drift."""
    for dt_utc in (schedule.or_start_utc, schedule.or_end_utc, schedule.entry_cutoff_utc, schedule.eod_close_utc):
        wat = to_wat(dt_utc)
        if wat.utcoffset() != timedelta(hours=1):
            return False
        if wat.astimezone(UTC_TZ) != dt_utc:
            return False
    return True
