"""Telegram Bot API (primary) and WhatsApp Business Cloud API (optional) notifications.

Security rules:
- Bot tokens & access tokens live strictly server-side in environment variables.
- Every incoming CONFIRM/REJECT reply verifies sender identity, matches the signal ID,
  rejects expired signals, prevents duplicate confirmation, and audits every response.
- CONFIRM never triggers an MT5 trade.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import get_settings
from app.core.database import Database, get_db
from app.core.timezone_utils import format_wat
from app.services.signal_service import SignalService

from datetime import datetime


def format_signal_message(signal: Dict[str, Any]) -> str:
    created_wat = signal.get("created_at_wat") or format_wat(
        datetime.fromisoformat(signal["created_at_utc"].replace("Z", "+00:00"))
    )
    return (
        "ETHUSD TRADE OPPORTUNITY\n\n"
        f"Signal ID: {signal['signal_id']}\n"
        f"Direction: {signal['direction']}\n"
        f"Entry: ${signal['entry_price']:.2f}\n"
        f"Stop Loss: ${signal['stop_loss']:.2f}\n"
        f"Take Profit: ${signal['take_profit']:.2f}\n"
        f"R:R: ~{signal['risk_reward']}R\n"
        f"Time: {created_wat}\n"
        "Status: Awaiting your approval.\n\n"
        f"Reply with:\nCONFIRM {signal['signal_id']}\nor\nREJECT {signal['signal_id']}\n\n"
        "(Approving acknowledges manual execution in MT5 only. No automated order is sent.)"
    )


def parse_confirmation_reply(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Parse 'CONFIRM [SIGNAL_ID]' or 'REJECT [SIGNAL_ID]' from incoming message text."""
    if not text:
        return None, None
    cleaned = text.strip().upper()
    m = re.match(r"^(CONFIRM|APPROVE|REJECT)\b(?:\s+(SIG-[A-Z0-9\-]+))?", cleaned)
    if not m:
        return None, None
    action = m.group(1)
    if action == "APPROVE":
        action = "CONFIRM"
    signal_id = m.group(2)
    return action, signal_id


class NotificationService:
    def __init__(self, db: Optional[Database] = None, signal_service: Optional[SignalService] = None) -> None:
        self.settings = get_settings()
        self.db = db or get_db()
        self.signals = signal_service or SignalService(self.db)

    def get_channel_status(self) -> Dict[str, Any]:
        return {
            "telegram": {
                "enabled": self.settings.telegram_enabled,
                "configured": bool(self.settings.telegram_bot_token and self.settings.telegram_chat_id_set),
                "role": "Primary",
                "status": "CONNECTED" if (self.settings.telegram_enabled and self.settings.telegram_bot_token and self.settings.telegram_chat_id_set) else "NOT_CONFIGURED",
            },
            "whatsapp": {
                "enabled": self.settings.whatsapp_enabled,
                "configured": bool(self.settings.whatsapp_access_token and self.settings.whatsapp_phone_number_id and self.settings.whatsapp_sender_set),
                "role": "Optional Alternative",
                "status": "CONNECTED" if (self.settings.whatsapp_enabled and self.settings.whatsapp_access_token and self.settings.whatsapp_phone_number_id and self.settings.whatsapp_sender_set) else "NOT_CONFIGURED",
            },
        }

    async def send_signal_alert(self, signal: Dict[str, Any]) -> Dict[str, Any]:
        text = format_signal_message(signal)
        results: Dict[str, Any] = {"telegram": "skipped", "whatsapp": "skipped"}

        if self.settings.telegram_enabled and self.settings.telegram_bot_token:
            for chat_id in self.settings.telegram_chat_id_set:
                ok, err = await self._send_telegram(chat_id, text)
                results["telegram"] = "sent" if ok else f"failed: {err}"
                if not ok:
                    self.db.log_audit("ERROR", "NOTIFICATION", "telegram", "SEND_FAILED", {"chat_id": chat_id, "error": err})

        if self.settings.whatsapp_enabled and self.settings.whatsapp_access_token and self.settings.whatsapp_phone_number_id:
            for number in self.settings.whatsapp_sender_set:
                ok, err = await self._send_whatsapp(number, text)
                results["whatsapp"] = "sent" if ok else f"failed: {err}"
                if not ok:
                    self.db.log_audit("ERROR", "NOTIFICATION", "whatsapp", "SEND_FAILED", {"to": number, "error": err})

        return results

    async def _send_telegram(self, chat_id: str, text: str) -> Tuple[bool, str]:
        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json={"chat_id": chat_id, "text": text})
            if resp.status_code == 200:
                return True, ""
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            return False, str(exc)

    async def _send_whatsapp(self, recipient: str, text: str) -> Tuple[bool, str]:
        url = f"https://graph.facebook.com/v20.0/{self.settings.whatsapp_phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {self.settings.whatsapp_access_token}"}
        payload = {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "text",
            "text": {"body": text},
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
            if 200 <= resp.status_code < 300:
                return True, ""
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            return False, str(exc)

    def handle_incoming_confirmation(
        self,
        *,
        channel: str,
        sender_id: str,
        text: str,
    ) -> Dict[str, Any]:
        """Validate sender identity, signal ID binding, expiry, and record CONFIRM/REJECT."""
        ch = channel.upper()
        normalized_sender = sender_id.strip().lstrip("+")

        if ch == "TELEGRAM":
            if not self.settings.telegram_chat_id_set or normalized_sender not in self.settings.telegram_chat_id_set:
                self.db.log_audit("WARN", "SECURITY", normalized_sender, "UNAUTHORIZED_TELEGRAM_REPLY", {"text": text[:100]})
                return {"accepted": False, "reason": "Sender is not authorized for Telegram confirmations."}
        elif ch == "WHATSAPP":
            if not self.settings.whatsapp_sender_set or normalized_sender not in self.settings.whatsapp_sender_set:
                self.db.log_audit("WARN", "SECURITY", normalized_sender, "UNAUTHORIZED_WHATSAPP_REPLY", {"text": text[:100]})
                return {"accepted": False, "reason": "Sender is not authorized for WhatsApp confirmations."}
        else:
            return {"accepted": False, "reason": f"Unsupported channel: {ch}"}

        action, signal_id = parse_confirmation_reply(text)
        if not action:
            return {"accepted": False, "reason": "Reply must begin with CONFIRM or REJECT."}

        if not signal_id:
            active = self.signals.get_active_signal()
            if not active or active["status"] != "PENDING_APPROVAL":
                return {"accepted": False, "reason": "No pending signal found. Include explicit signal ID."}
            signal_id = active["signal_id"]

        try:
            updated = self.signals.record_decision(
                signal_id=signal_id,
                decision=action,
                channel=ch,
                actor=normalized_sender,
                raw_text=text,
            )
            return {
                "accepted": True,
                "signal_id": updated["signal_id"],
                "status": updated["status"],
                "message": (
                    f"Signal {updated['signal_id']} marked {updated['status']}. "
                    "Remember: execute manually in MT5 if approved."
                ),
            }
        except (KeyError, RuntimeError, ValueError) as exc:
            return {"accepted": False, "reason": str(exc)}
