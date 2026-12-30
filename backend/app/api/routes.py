"""REST API router for ETHUSD Trading Assistant."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import (
    SlidingWindowRateLimiter,
    create_session_token,
    hash_password,
    verify_hmac_sha256_signature,
    verify_password,
    verify_session_token,
    verify_telegram_secret,
)
from app.core.timezone_utils import get_session_schedule
from app.services.calendar_service import GoogleCalendarReminderService
from app.services.checklist_service import ChecklistService
from app.services.economic_calendar import EconomicCalendarService
from app.services.journal_service import JournalService
from app.services.notification_service import NotificationService
from app.services.signal_service import SignalService

router = APIRouter(prefix="/api")
_auth_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)


def _get_worker(request: Request):
    worker = getattr(request.app.state, "worker", None)
    if worker is None:
        from app.services.monitor_worker import MonitorWorker
        worker = MonitorWorker(ws_broadcast=getattr(request.app.state, "ws_manager", None) and request.app.state.ws_manager.broadcast)
        request.app.state.worker = worker
    return worker


def require_auth(authorization: Optional[str] = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    token = authorization.split(" ", 1)[1].strip()
    payload = verify_session_token(token)
    if not payload or not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session token.")
    return str(payload["sub"])


# ---------- Schemas ----------
class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class SignalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(APPROVE|CONFIRM|REJECT)$")


class ManualChecklistRequest(BaseModel):
    ny_date: str
    item_key: str
    checked: bool


class TradeNoteRequest(BaseModel):
    notes: str = Field(max_length=2000)
    followed_strategy: Optional[bool] = None


class LinkSignalRequest(BaseModel):
    signal_id: str = Field(min_length=4, max_length=64)


class EconomicEventCreate(BaseModel):
    event_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    event_type: str = Field(pattern="^(CPI|FOMC|HOLIDAY|CUSTOM)$")
    title: str = Field(min_length=2, max_length=160)
    impact: str = Field(default="HIGH", pattern="^(HIGH|MEDIUM|LOW)$")
    is_verified: bool = False
    source_note: str = Field(default="", max_length=300)


class EconomicEventUpdate(BaseModel):
    is_verified: Optional[bool] = None
    title: Optional[str] = Field(default=None, max_length=160)
    source_note: Optional[str] = Field(default=None, max_length=300)


class ReminderToggleRequest(BaseModel):
    event_key: str
    enabled: bool


# ---------- Health & Auth ----------
@router.get("/health")
async def health_check() -> Dict[str, Any]:
    return {"status": "ok", "service": "ETHUSD Trading Assistant", "execution_mode": "READ_ONLY"}


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request) -> Dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    if not _auth_limiter.allow(client_ip):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many login attempts.")

    db = get_db()
    settings = get_settings()
    with db.session() as conn:
        user = conn.execute("SELECT username, password_hash FROM users WHERE username = ?", (body.username,)).fetchone()
        if not user:
            # Bootstrap admin user from env on first login check
            if body.username == settings.admin_username and body.password == settings.admin_password:
                pw_hash = hash_password(settings.admin_password)
                from app.core.database import utc_now_iso
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, created_at_utc) VALUES (?, ?, 'trader', ?)",
                    (settings.admin_username, pw_hash, utc_now_iso()),
                )
            else:
                db.log_audit("WARN", "AUTH", body.username, "LOGIN_FAILED", {"ip": client_ip})
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials.")
        elif not verify_password(body.password, user["password_hash"]):
            db.log_audit("WARN", "AUTH", body.username, "LOGIN_FAILED", {"ip": client_ip})
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials.")

    token = create_session_token(body.username)
    db.log_audit("INFO", "AUTH", body.username, "LOGIN_SUCCESS", {"ip": client_ip})
    return {"access_token": token, "token_type": "bearer", "username": body.username}


# ---------- Dashboard State ----------
@router.get("/dashboard")
async def get_dashboard(request: Request, _user: str = Depends(require_auth)) -> Dict[str, Any]:
    worker = _get_worker(request)
    if not worker.last_snapshot:
        return await worker.run_cycle()
    return worker.last_snapshot


@router.get("/session")
async def get_session(_user: str = Depends(require_auth)) -> Dict[str, Any]:
    return get_session_schedule().to_dict()


@router.post("/monitor/refresh")
async def force_refresh(request: Request, _user: str = Depends(require_auth)) -> Dict[str, Any]:
    worker = _get_worker(request)
    snap = await worker.run_cycle()
    ws_mgr = getattr(request.app.state, "ws_manager", None)
    if ws_mgr:
        await ws_mgr.broadcast({"type": "state_update", "data": snap})
    return snap


# ---------- Checklist ----------
@router.get("/checklist")
async def get_checklist(ny_date: Optional[str] = Query(default=None), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    target = ny_date or get_session_schedule().ny_date.isoformat()
    return ChecklistService().get_checklist(target)


@router.post("/checklist/manual")
async def toggle_checklist(body: ManualChecklistRequest, user: str = Depends(require_auth)) -> Dict[str, Any]:
    try:
        return ChecklistService().toggle_manual_item(body.ny_date, body.item_key, body.checked, actor=user)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


# ---------- Signals ----------
@router.get("/signals")
async def list_signals(limit: int = Query(default=30, ge=1, le=200), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    svc = SignalService()
    return {"items": svc.list_signals(limit=limit)}


@router.post("/signals/{signal_id}/decision")
async def decide_signal(
    signal_id: str,
    body: SignalDecisionRequest,
    request: Request,
    user: str = Depends(require_auth),
) -> Dict[str, Any]:
    svc = SignalService()
    try:
        updated = svc.record_decision(
            signal_id=signal_id,
            decision=body.decision,
            channel="WEB",
            actor=user,
            raw_text=body.decision,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    snap = await _get_worker(request).run_cycle()
    ws_mgr = getattr(request.app.state, "ws_manager", None)
    if ws_mgr:
        await ws_mgr.broadcast({"type": "state_update", "data": snap})
    return {
        "signal": updated,
        "notice": "Decision recorded. Reminder: this system NEVER executes MT5 trades automatically.",
    }


# ---------- Journal & MT5 Read-Only Sync ----------
@router.get("/journal/trades")
async def list_journal_trades(limit: int = Query(default=50, ge=1, le=500), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    return {"items": JournalService().list_trades(limit=limit)}


@router.get("/journal/summary")
async def journal_summary(
    period: str = Query(default="daily", pattern="^(daily|weekly|monthly)$"),
    _user: str = Depends(require_auth),
) -> Dict[str, Any]:
    return JournalService().get_summary(period=period)


@router.post("/journal/sync")
async def sync_mt5_journal(request: Request, days: int = Query(default=30, ge=1, le=365), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    worker = _get_worker(request)
    return worker.journal.sync_from_mt5(days=days)


@router.patch("/journal/trades/{trade_id}/notes")
async def update_notes(trade_id: int, body: TradeNoteRequest, user: str = Depends(require_auth)) -> Dict[str, Any]:
    updated = JournalService().update_trade_notes(trade_id, body.notes, body.followed_strategy, actor=user)
    if not updated:
        raise HTTPException(status_code=404, detail="Trade not found.")
    return updated


@router.post("/journal/trades/{trade_id}/link")
async def link_signal(trade_id: int, body: LinkSignalRequest, user: str = Depends(require_auth)) -> Dict[str, Any]:
    try:
        updated = JournalService().link_trade_to_signal(trade_id, body.signal_id, actor=user)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    if not updated:
        raise HTTPException(status_code=404, detail="Trade not found.")
    return updated


# ---------- Economic Calendar Exclusions ----------
@router.get("/economic-calendar")
async def list_economic_events(year: Optional[int] = Query(default=None), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    return {"items": EconomicCalendarService().list_events(year=year)}


@router.post("/economic-calendar")
async def add_economic_event(body: EconomicEventCreate, user: str = Depends(require_auth)) -> Dict[str, Any]:
    try:
        return EconomicCalendarService().add_event(
            event_date=body.event_date,
            event_type=body.event_type,
            title=body.title,
            impact=body.impact,
            is_verified=body.is_verified,
            source_note=body.source_note,
            actor=user,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/economic-calendar/{event_id}")
async def update_economic_event(event_id: int, body: EconomicEventUpdate, user: str = Depends(require_auth)) -> Dict[str, Any]:
    updated = EconomicCalendarService().update_event(
        event_id,
        is_verified=body.is_verified,
        title=body.title,
        source_note=body.source_note,
        actor=user,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Economic event not found.")
    return updated


@router.delete("/economic-calendar/{event_id}")
async def delete_economic_event(event_id: int, user: str = Depends(require_auth)) -> Dict[str, Any]:
    if not EconomicCalendarService().delete_event(event_id, actor=user):
        raise HTTPException(status_code=404, detail="Economic event not found.")
    return {"deleted": True}


# ---------- Google Calendar Reminders & .ics Alarm Feed ----------
@router.get("/calendar/ics")
async def download_ics_calendar(days: int = Query(default=30, ge=1, le=90)) -> Response:
    """Public RFC 5545 .ics calendar feed with built-in alarm reminders (no secrets)."""
    ics_content = GoogleCalendarReminderService().generate_ics_feed(days_ahead=days)
    return Response(
        content=ics_content,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ethusd-trading-schedule.ics"'},
    )


@router.get("/calendar/reminders")
async def get_reminders(_user: str = Depends(require_auth)) -> Dict[str, Any]:
    svc = GoogleCalendarReminderService()
    schedule = get_session_schedule()
    return {"integration": svc.get_status(), "reminders": svc.build_daily_reminders(schedule)}


@router.post("/calendar/reminders/toggle")
async def toggle_reminder(body: ReminderToggleRequest, user: str = Depends(require_auth)) -> Dict[str, Any]:
    updated = GoogleCalendarReminderService().set_reminder_enabled(body.event_key, body.enabled, actor=user)
    if not updated:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    return updated


# ---------- Notifications Status & Webhooks ----------
@router.get("/notifications/status")
async def notification_status(_user: str = Depends(require_auth)) -> Dict[str, Any]:
    return {
        "channels": NotificationService().get_channel_status(),
        "calendar": GoogleCalendarReminderService().get_status(),
    }


@router.post("/webhooks/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    if settings.telegram_webhook_secret:
        if not verify_telegram_secret(x_telegram_bot_api_secret_token or "", settings.telegram_webhook_secret):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid Telegram webhook secret.")
    payload = await request.json()
    message = payload.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    text = str(message.get("text", ""))
    result = NotificationService().handle_incoming_confirmation(channel="TELEGRAM", sender_id=chat_id, text=text)
    if result.get("accepted"):
        snap = await _get_worker(request).run_cycle()
        ws_mgr = getattr(request.app.state, "ws_manager", None)
        if ws_mgr:
            await ws_mgr.broadcast({"type": "state_update", "data": snap})
    return result


@router.get("/webhooks/whatsapp")
async def whatsapp_verify(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    settings = get_settings()
    if hub_mode == "subscribe" and hub_verify_token and hub_verify_token == settings.whatsapp_verify_token:
        return int(hub_challenge) if (hub_challenge and hub_challenge.isdigit()) else (hub_challenge or "")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="WhatsApp verification failed.")


@router.post("/webhooks/whatsapp")
async def whatsapp_webhook(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    settings = get_settings()
    raw_body = await request.body()
    if settings.whatsapp_app_secret:
        if not verify_hmac_sha256_signature(raw_body, x_hub_signature_256 or "", settings.whatsapp_app_secret):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid WhatsApp webhook signature.")
    payload = await request.json()
    results = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in (change.get("value") or {}).get("messages", []):
                sender = str(msg.get("from", ""))
                text = str((msg.get("text") or {}).get("body", ""))
                res = NotificationService().handle_incoming_confirmation(channel="WHATSAPP", sender_id=sender, text=text)
                results.append(res)
                if res.get("accepted"):
                    snap = await _get_worker(request).run_cycle()
                    ws_mgr = getattr(request.app.state, "ws_manager", None)
                    if ws_mgr:
                        await ws_mgr.broadcast({"type": "state_update", "data": snap})
    return {"processed": len(results), "results": results}


# ---------- Audit & Backup ----------
@router.get("/audit-logs")
async def get_audit_logs(limit: int = Query(default=50, ge=1, le=200), _user: str = Depends(require_auth)) -> Dict[str, Any]:
    return {"items": get_db().fetch_audit_logs(limit=limit)}


@router.post("/admin/backup")
async def trigger_backup(user: str = Depends(require_auth)) -> Dict[str, Any]:
    db = get_db()
    path = db.backup()
    db.log_audit("INFO", "ADMIN", user, "DATABASE_BACKUP", {"file": path.name})
    return {"backup_file": path.name}
