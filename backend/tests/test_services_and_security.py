"""Integration tests for signals, confirmation parsing, journal summaries, and security."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.core.database import Database
from app.core.security import (
    SlidingWindowRateLimiter,
    create_session_token,
    hash_password,
    verify_hmac_sha256_signature,
    verify_password,
    verify_session_token,
)
from app.core.timezone_utils import get_session_schedule
from app.services.economic_calendar import EconomicCalendarService
from app.services.journal_service import JournalService
from app.services.notification_service import parse_confirmation_reply
from app.services.signal_service import SignalService
from app.services.strategy_engine import Candle, EvaluationResult, OpeningRangeResult, RiskCalculation


def test_password_hash_and_session_token():
    hashed = hash_password("StrongP@ssword123!")
    assert verify_password("StrongP@ssword123!", hashed)
    assert not verify_password("WrongPassword", hashed)

    token = create_session_token("trader", ttl_minutes=5)
    payload = verify_session_token(token)
    assert payload is not None
    assert payload["sub"] == "trader"


def test_rate_limiter_and_webhook_hmac():
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    assert limiter.allow("ip1") is True
    assert limiter.allow("ip1") is True
    assert limiter.allow("ip1") is False

    import hashlib, hmac
    body = b'{"hello":"world"}'
    secret = "test_secret"
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert verify_hmac_sha256_signature(body, sig, secret) is True
    assert verify_hmac_sha256_signature(body, "sha256=deadbeef", secret) is False


def test_parse_confirmation_reply():
    assert parse_confirmation_reply("CONFIRM") == ("CONFIRM", None)
    assert parse_confirmation_reply("confirm SIG-20270114-BUY-ABC123") == ("CONFIRM", "SIG-20270114-BUY-ABC123")
    assert parse_confirmation_reply("REJECT SIG-20270114-SELL-999999") == ("REJECT", "SIG-20270114-SELL-999999")
    assert parse_confirmation_reply("maybe later") == (None, None)


def test_signal_lifecycle_expiry_and_duplicate_guard(tmp_path: Path):
    db = Database(db_path=tmp_path / "test.db")
    svc = SignalService(db=db)
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    ev = EvaluationResult(
        eligible=True,
        reason="ok",
        direction="BUY",
        confirmation_candle=Candle(sched.or_end_utc, 2019, 2026, 2018, 2025),
        opening_range=OpeningRangeResult(2020, 1990, 30, 6, ()),
        adr_14=100.0,
        or_adr_ratio=0.30,
        spread_usd=1.0,
        risk=RiskCalculation("BUY", 2025.0, 1990.0, 2097.0, 35.0, 1.728, 2.0, 2.0, True),
    )

    sig = svc.create_signal_from_evaluation(schedule=sched, evaluation=ev, checklist_completion_pct=100.0)
    assert sig is not None
    assert sig["status"] == "PENDING_APPROVAL"

    # Duplicate direction same day blocked
    dup = svc.create_signal_from_evaluation(schedule=sched, evaluation=ev, checklist_completion_pct=100.0)
    assert dup is None

    # Approve before expiry
    approved = svc.record_decision(
        signal_id=sig["signal_id"],
        decision="CONFIRM",
        channel="TELEGRAM",
        actor="123456",
        now_utc=sched.or_end_utc + timedelta(minutes=15),
    )
    assert approved["status"] == "APPROVED"

    # Second confirmation rejected
    try:
        svc.record_decision(
            signal_id=sig["signal_id"],
            decision="CONFIRM",
            channel="TELEGRAM",
            actor="123456",
            now_utc=sched.or_end_utc + timedelta(minutes=20),
        )
        assert False, "Duplicate confirmation should raise RuntimeError"
    except RuntimeError:
        pass


def test_economic_calendar_crud_and_journal_summary(tmp_path: Path):
    db = Database(db_path=tmp_path / "test2.db")
    econ = EconomicCalendarService(db=db)
    added = econ.add_event("2027-05-12", "CPI", "US CPI Test", is_verified=False)
    restricted, events = econ.check_date(date(2027, 5, 12))
    assert restricted is True
    assert len(events) == 1
    econ.update_event(added["id"], is_verified=True)
    assert econ.delete_event(added["id"]) is True

    journal = JournalService(db=db)
    summary = journal.get_summary("daily", ref_ny_date="2027-01-14")
    assert summary["total_trades"] == 0
    assert summary["win_rate_pct"] is None
