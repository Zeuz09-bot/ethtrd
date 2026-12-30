"""Signal lifecycle management: creation, expiry, approval/rejection, duplicate guard.

SAFETY: Approving a signal NEVER triggers an MT5 order. Approval solely records
the trader's acknowledgement for manual MT5 execution.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import Database, get_db, utc_now_iso
from app.core.timezone_utils import SessionSchedule, format_iso_utc, format_wat, to_utc
from app.services.strategy_engine import EvaluationResult


class SignalService:
    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def get_existing_directions_for_day(self, ny_date: str) -> set[str]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT DISTINCT direction FROM signals WHERE ny_date = ?",
                (ny_date,),
            ).fetchall()
        return {r["direction"] for r in rows}

    def create_signal_from_evaluation(
        self,
        *,
        schedule: SessionSchedule,
        evaluation: EvaluationResult,
        checklist_completion_pct: float,
        symbol: str = "ETHUSD",
    ) -> Optional[Dict[str, Any]]:
        if not evaluation.eligible or not evaluation.direction or not evaluation.risk or not evaluation.opening_range or not evaluation.confirmation_candle:
            return None

        ny_date = schedule.ny_date.isoformat()
        existing = self.get_existing_directions_for_day(ny_date)
        if evaluation.direction in existing:
            return None

        sig_id = f"SIG-{schedule.ny_date.strftime('%Y%m%d')}-{evaluation.direction}-{uuid.uuid4().hex[:6].upper()}"
        now_iso = utc_now_iso()
        expires_iso = format_iso_utc(schedule.entry_cutoff_utc)
        conf_iso = format_iso_utc(evaluation.confirmation_candle.time_utc)

        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO signals (
                    signal_id, ny_date, symbol, direction,
                    entry_price, stop_loss, take_profit, risk_reward,
                    or_high, or_low, adr_14, spread_usd,
                    confirmation_candle_utc, checklist_completion_pct,
                    status, expires_at_utc, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?)
                """,
                (
                    sig_id,
                    ny_date,
                    symbol,
                    evaluation.direction,
                    evaluation.risk.entry_price,
                    evaluation.risk.stop_loss,
                    evaluation.risk.take_profit,
                    evaluation.risk.risk_reward,
                    evaluation.opening_range.or_high,
                    evaluation.opening_range.or_low,
                    evaluation.adr_14 or 0.0,
                    evaluation.spread_usd or 0.0,
                    conf_iso,
                    checklist_completion_pct,
                    expires_iso,
                    now_iso,
                ),
            )
        self.db.log_audit(
            "INFO",
            "SIGNAL",
            "strategy_engine",
            "SIGNAL_GENERATED",
            {"signal_id": sig_id, "direction": evaluation.direction, "entry": evaluation.risk.entry_price},
        )
        return self.get_signal(sig_id)

    def _enrich_signal(self, row: Dict[str, Any]) -> Dict[str, Any]:
        created_dt = datetime.fromisoformat(row["created_at_utc"].replace("Z", "+00:00"))
        expires_dt = datetime.fromisoformat(row["expires_at_utc"].replace("Z", "+00:00"))
        conf_dt = datetime.fromisoformat(row["confirmation_candle_utc"].replace("Z", "+00:00"))
        row["created_at_wat"] = format_wat(created_dt)
        row["expires_at_wat"] = format_wat(expires_dt)
        row["confirmation_candle_wat"] = format_wat(conf_dt)
        return row

    def get_signal(self, signal_id: str) -> Optional[Dict[str, Any]]:
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM signals WHERE signal_id = ?", (signal_id,)).fetchone()
        return self._enrich_signal(dict(row)) if row else None

    def get_active_signal(self, ny_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        self.expire_stale_signals()
        with self.db.session() as conn:
            if ny_date:
                row = conn.execute(
                    "SELECT * FROM signals WHERE ny_date = ? ORDER BY created_at_utc DESC LIMIT 1",
                    (ny_date,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM signals ORDER BY created_at_utc DESC LIMIT 1"
                ).fetchone()
        return self._enrich_signal(dict(row)) if row else None

    def list_signals(self, limit: int = 30) -> List[Dict[str, Any]]:
        self.expire_stale_signals()
        with self.db.session() as conn:
            rows = conn.execute("SELECT * FROM signals ORDER BY created_at_utc DESC LIMIT ?", (limit,)).fetchall()
        return [self._enrich_signal(dict(r)) for r in rows]

    def expire_stale_signals(self, now_utc: Optional[datetime] = None) -> int:
        now = to_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        now_iso = format_iso_utc(now)
        with self.db.session() as conn:
            cur = conn.execute(
                """
                UPDATE signals
                SET status = 'EXPIRED', decision_at_utc = ?
                WHERE status = 'PENDING_APPROVAL' AND expires_at_utc <= ?
                """,
                (now_iso, now_iso),
            )
        if cur.rowcount:
            self.db.log_audit("INFO", "SIGNAL", "system", "SIGNALS_EXPIRED", {"count": cur.rowcount})
        return cur.rowcount

    def record_decision(
        self,
        *,
        signal_id: str,
        decision: str,
        channel: str,
        actor: str,
        raw_text: str = "",
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Record APPROVE/REJECT decision with full validation against expiry & duplicates.

        Never executes a trade.
        """
        normalized = decision.strip().upper()
        if normalized in {"CONFIRM", "APPROVE", "APPROVED"}:
            target_status = "APPROVED"
        elif normalized in {"REJECT", "REJECTED", "DECLINE"}:
            target_status = "REJECTED"
        else:
            self._log_response(signal_id, channel, actor, raw_text or decision, False, "Invalid decision keyword.")
            raise ValueError("Decision must be CONFIRM/APPROVE or REJECT.")

        now = to_utc(now_utc) if now_utc else datetime.now(timezone.utc)
        now_iso = format_iso_utc(now)

        sig = self.get_signal(signal_id)
        if not sig:
            raise KeyError(f"Signal '{signal_id}' not found.")

        expires_dt = datetime.fromisoformat(sig["expires_at_utc"].replace("Z", "+00:00"))
        if sig["status"] == "PENDING_APPROVAL" and now >= expires_dt:
            self.expire_stale_signals(now)
            self._log_response(signal_id, channel, actor, raw_text or decision, False, "Signal expired.")
            raise RuntimeError("Signal has expired and cannot be confirmed.")

        if sig["status"] != "PENDING_APPROVAL":
            self._log_response(
                signal_id,
                channel,
                actor,
                raw_text or decision,
                False,
                f"Signal already finalized as {sig['status']}.",
            )
            raise RuntimeError(f"Signal already finalized as {sig['status']}; duplicate response rejected.")

        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE signals
                SET status = ?, approval_channel = ?, approved_by = ?, decision_at_utc = ?
                WHERE signal_id = ?
                """,
                (target_status, channel.upper(), actor, now_iso, signal_id),
            )

        self._log_response(signal_id, channel, actor, raw_text or decision, True, f"Recorded as {target_status}.")
        self.db.log_audit(
            "INFO",
            "SIGNAL",
            actor,
            f"SIGNAL_{target_status}",
            {"signal_id": signal_id, "channel": channel.upper(), "manual_execution_required": True},
        )
        return self.get_signal(signal_id)  # type: ignore[return-value]

    def _log_response(
        self,
        signal_id: str,
        channel: str,
        sender_id: str,
        response_text: str,
        accepted: bool,
        reason: str,
    ) -> None:
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO signal_responses
                (signal_id, channel, sender_id, response_text, accepted, reason, received_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (signal_id, channel.upper(), sender_id, response_text[:200], 1 if accepted else 0, reason, utc_now_iso()),
            )
