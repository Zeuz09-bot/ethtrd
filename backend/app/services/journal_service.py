"""Automatic trading journal service backed by SQLite and read-only MT5 history sync."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.core.database import Database, get_db, utc_now_iso
from app.core.timezone_utils import format_wat, to_ny
from app.services.mt5_bridge import ReadOnlyMT5Bridge


class JournalService:
    def __init__(self, db: Optional[Database] = None, mt5: Optional[ReadOnlyMT5Bridge] = None) -> None:
        self.db = db or get_db()
        self.mt5 = mt5

    def sync_from_mt5(self, days: int = 30) -> Dict[str, Any]:
        """Pull completed trades from MT5 read-only bridge and auto-match approved signals."""
        if self.mt5 is None or not self.mt5.connected:
            return {"synced": False, "imported": 0, "message": "MT5 is disconnected. Cannot synchronize trade history."}

        trades = self.mt5.get_closed_trades(days=days)
        imported = 0
        now = utc_now_iso()

        with self.db.session() as conn:
            for t in trades:
                existing = conn.execute(
                    "SELECT id FROM journal_trades WHERE mt5_ticket = ?",
                    (t["mt5_ticket"],),
                ).fetchone()
                if existing:
                    continue

                opened_dt = datetime.fromisoformat(t["opened_at_utc"].replace("Z", "+00:00"))
                ny_date = to_ny(opened_dt).date().isoformat()
                matched_signal_id, match_type = self._auto_match_signal(
                    conn, ny_date, t["symbol"], t["direction"], t["entry_price"], opened_dt
                )

                conn.execute(
                    """
                    INSERT INTO journal_trades (
                        mt5_ticket, signal_id, match_type, ny_date, symbol, direction,
                        entry_price, exit_price, lot_size, profit_loss, commission, swap,
                        duration_seconds, opened_at_utc, closed_at_utc,
                        followed_strategy, verified, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        t["mt5_ticket"],
                        matched_signal_id,
                        match_type,
                        ny_date,
                        t["symbol"],
                        t["direction"],
                        t["entry_price"],
                        t["exit_price"],
                        t["lot_size"],
                        t["profit_loss"],
                        t["commission"],
                        t["swap"],
                        t["duration_seconds"],
                        t["opened_at_utc"],
                        t["closed_at_utc"],
                        1 if matched_signal_id else None,
                        now,
                        now,
                    ),
                )
                imported += 1

        self.db.log_audit("INFO", "JOURNAL", "mt5_sync", "SYNC_COMPLETE", {"imported": imported, "scanned": len(trades)})
        return {"synced": True, "imported": imported, "scanned": len(trades), "message": f"Synchronized {imported} new trade(s) from MT5."}

    def _auto_match_signal(
        self,
        conn: Any,
        ny_date: str,
        symbol: str,
        direction: str,
        entry_price: float,
        opened_dt: datetime,
    ) -> tuple[Optional[str], str]:
        rows = conn.execute(
            """
            SELECT signal_id, entry_price, created_at_utc
            FROM signals
            WHERE ny_date = ? AND symbol = ? AND direction = ? AND status = 'APPROVED'
            ORDER BY created_at_utc DESC
            """,
            (ny_date, symbol, direction),
        ).fetchall()
        for r in rows:
            sig_dt = datetime.fromisoformat(r["created_at_utc"].replace("Z", "+00:00"))
            time_diff = abs((opened_dt - sig_dt).total_seconds())
            price_diff_pct = abs(entry_price - r["entry_price"]) / r["entry_price"] * 100.0 if r["entry_price"] else 999.0
            if time_diff <= 3600 and price_diff_pct <= 0.5:
                return r["signal_id"], "AUTO_MATCHED"
        return None, "UNMATCHED"

    def link_trade_to_signal(self, trade_id: int, signal_id: str, actor: str = "trader") -> Optional[Dict[str, Any]]:
        with self.db.session() as conn:
            sig = conn.execute("SELECT signal_id, stop_loss, take_profit FROM signals WHERE signal_id = ?", (signal_id,)).fetchone()
            if not sig:
                raise KeyError(f"Signal '{signal_id}' not found.")
            trade = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (trade_id,)).fetchone()
            if not trade:
                return None
            rr = self._calc_rr(trade["direction"], trade["entry_price"], trade["exit_price"], sig["stop_loss"])
            conn.execute(
                """
                UPDATE journal_trades
                SET signal_id = ?, match_type = 'MANUAL_LINKED', stop_loss = COALESCE(stop_loss, ?),
                    take_profit = COALESCE(take_profit, ?), rr_achieved = ?, followed_strategy = 1, updated_at_utc = ?
                WHERE id = ?
                """,
                (signal_id, sig["stop_loss"], sig["take_profit"], rr, utc_now_iso(), trade_id),
            )
            row = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (trade_id,)).fetchone()
        self.db.log_audit("INFO", "JOURNAL", actor, "MANUAL_LINK_SIGNAL", {"trade_id": trade_id, "signal_id": signal_id})
        return self._enrich_trade(dict(row))

    def update_trade_notes(
        self,
        trade_id: int,
        notes: str,
        followed_strategy: Optional[bool] = None,
        actor: str = "trader",
    ) -> Optional[Dict[str, Any]]:
        with self.db.session() as conn:
            existing = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (trade_id,)).fetchone()
            if not existing:
                return None
            followed_val = existing["followed_strategy"] if followed_strategy is None else (1 if followed_strategy else 0)
            conn.execute(
                "UPDATE journal_trades SET notes = ?, followed_strategy = ?, updated_at_utc = ? WHERE id = ?",
                (notes.strip(), followed_val, utc_now_iso(), trade_id),
            )
            row = conn.execute("SELECT * FROM journal_trades WHERE id = ?", (trade_id,)).fetchone()
        self.db.log_audit("INFO", "JOURNAL", actor, "UPDATE_NOTES", {"trade_id": trade_id})
        return self._enrich_trade(dict(row))

    @staticmethod
    def _calc_rr(direction: str, entry: float, exit_price: Optional[float], stop_loss: Optional[float]) -> Optional[float]:
        if exit_price is None or stop_loss is None:
            return None
        risk = abs(entry - stop_loss)
        if risk <= 0:
            return None
        reward = (exit_price - entry) if direction == "BUY" else (entry - exit_price)
        return round(reward / risk, 2)

    def _enrich_trade(self, row: Dict[str, Any]) -> Dict[str, Any]:
        opened_dt = datetime.fromisoformat(row["opened_at_utc"].replace("Z", "+00:00"))
        row["opened_at_wat"] = format_wat(opened_dt)
        if row.get("closed_at_utc"):
            closed_dt = datetime.fromisoformat(row["closed_at_utc"].replace("Z", "+00:00"))
            row["closed_at_wat"] = format_wat(closed_dt)
        else:
            row["closed_at_wat"] = None
        row["checklist_snapshot"] = json.loads(row.get("checklist_snapshot_json") or "{}")
        return row

    def list_trades(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM journal_trades ORDER BY opened_at_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._enrich_trade(dict(r)) for r in rows]

    def get_day_stats(self, ny_date: str) -> Dict[str, Any]:
        """Compute verified daily stats. Never fabricates or counts unverified trades."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM journal_trades WHERE ny_date = ? AND verified = 1 AND profit_loss IS NOT NULL",
                (ny_date,),
            ).fetchall()
        return self._summarize_rows([dict(r) for r in rows], period=f"day:{ny_date}")

    def get_summary(self, period: str = "daily", ref_ny_date: Optional[str] = None) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        today_str = ref_ny_date or to_ny(now).date().isoformat()
        with self.db.session() as conn:
            if period == "daily":
                rows = conn.execute(
                    "SELECT * FROM journal_trades WHERE ny_date = ? AND verified = 1 AND profit_loss IS NOT NULL",
                    (today_str,),
                ).fetchall()
            elif period == "weekly":
                cutoff = (datetime.fromisoformat(today_str) - timedelta(days=7)).date().isoformat()
                rows = conn.execute(
                    "SELECT * FROM journal_trades WHERE ny_date >= ? AND verified = 1 AND profit_loss IS NOT NULL",
                    (cutoff,),
                ).fetchall()
            else:
                prefix = today_str[:7]
                rows = conn.execute(
                    "SELECT * FROM journal_trades WHERE ny_date LIKE ? AND verified = 1 AND profit_loss IS NOT NULL",
                    (f"{prefix}-%",),
                ).fetchall()
        return self._summarize_rows([dict(r) for r in rows], period=period)

    @staticmethod
    def _summarize_rows(rows: List[Dict[str, Any]], period: str) -> Dict[str, Any]:
        total = len(rows)
        wins = [r for r in rows if float(r["profit_loss"]) > 0]
        losses = [r for r in rows if float(r["profit_loss"]) < 0]
        gross_profit = round(sum(float(r["profit_loss"]) for r in wins), 2)
        gross_loss = round(sum(float(r["profit_loss"]) for r in losses), 2)
        net = round(sum(float(r["profit_loss"]) + float(r.get("commission") or 0) + float(r.get("swap") or 0) for r in rows), 2)
        compliant = sum(1 for r in rows if r.get("followed_strategy") == 1)
        win_rate = round((len(wins) / total) * 100.0, 1) if total else None
        compliance_rate = round((compliant / total) * 100.0, 1) if total else None
        return {
            "period": period,
            "verified_data": True,
            "total_trades": total,
            "winning_trades": len(wins),
            "losing_trades": len(losses),
            "win_rate_pct": win_rate,
            "total_profit": gross_profit,
            "total_loss": gross_loss,
            "net_result": net,
            "strategy_compliance_pct": compliance_rate,
        }
