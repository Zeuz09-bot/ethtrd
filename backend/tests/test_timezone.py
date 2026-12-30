"""Unit tests for America/New_York <-> UTC <-> Africa/Lagos timezone & DST transitions."""
from datetime import date, datetime, time, timezone

from app.core.timezone_utils import (
    broker_timestamp_to_utc,
    format_wat_time,
    get_session_schedule,
    is_ny_dst,
    ny_local_to_utc,
    verify_wat_conversion_invariant,
)


def test_winter_est_schedule_to_wat():
    # January is EST (UTC-5); Africa/Lagos is WAT (UTC+1) -> +6h difference
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    assert not sched.is_dst
    assert sched.ny_offset_label == "EST (UTC-5)"
    assert format_wat_time(sched.or_start_utc) == "15:30"
    assert format_wat_time(sched.or_end_utc) == "16:00"
    assert format_wat_time(sched.entry_cutoff_utc) == "17:00"
    assert format_wat_time(sched.eod_close_utc) == "22:00"
    assert verify_wat_conversion_invariant(sched)


def test_summer_edt_schedule_to_wat():
    # July is EDT (UTC-4); Africa/Lagos is WAT (UTC+1) -> +5h difference
    sched = get_session_schedule(ny_date=date(2027, 7, 15))
    assert sched.is_dst
    assert sched.ny_offset_label == "EDT (UTC-4)"
    assert format_wat_time(sched.or_start_utc) == "14:30"
    assert format_wat_time(sched.or_end_utc) == "15:00"
    assert format_wat_time(sched.entry_cutoff_utc) == "16:00"
    assert format_wat_time(sched.eod_close_utc) == "21:00"
    assert verify_wat_conversion_invariant(sched)


def test_us_dst_spring_forward_transition_2027():
    # US DST 2027 starts Sunday March 14, 2027 at 02:00 EST -> 03:00 EDT
    before_fri = get_session_schedule(ny_date=date(2027, 3, 12))
    after_mon = get_session_schedule(ny_date=date(2027, 3, 15))
    assert not before_fri.is_dst
    assert format_wat_time(before_fri.or_start_utc) == "15:30"
    assert after_mon.is_dst
    assert format_wat_time(after_mon.or_start_utc) == "14:30"


def test_us_dst_fall_back_transition_2027():
    # US DST 2027 ends Sunday November 7, 2027 at 02:00 EDT -> 01:00 EST
    before_fri = get_session_schedule(ny_date=date(2027, 11, 5))
    after_mon = get_session_schedule(ny_date=date(2027, 11, 8))
    assert before_fri.is_dst
    assert format_wat_time(before_fri.or_start_utc) == "14:30"
    assert not after_mon.is_dst
    assert format_wat_time(after_mon.or_start_utc) == "15:30"


def test_broker_server_offset_normalization():
    utc_ref = datetime(2027, 1, 14, 14, 30, 0, tzinfo=timezone.utc)
    broker_epoch = int((utc_ref.timestamp()) + 2 * 3600)  # Broker is UTC+2
    restored = broker_timestamp_to_utc(broker_epoch, broker_offset_hours=2.0)
    assert restored == utc_ref
