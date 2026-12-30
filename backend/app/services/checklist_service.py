"""Evidence-based 17-item daily trading checklist service.

Never marks an unavailable or unverified automated condition as CONFIRMED.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from app.core.database import Database, get_db, utc_now_iso
from app.core.timezone_utils import SessionSchedule, verify_wat_conversion_invariant
from app.services.strategy_engine import EvaluationResult

CHECKLIST_DEFINITION: List[Tuple[str, int, str, str]] = [
    ("market_data_available", 1, "Market data available (fresh M5 + D1)", "AUTO"),
    ("ny_session_identified", 2, "Correct New York session identified", "AUTO"),
    ("wat_conversion_verified", 3, "Nigerian time (WAT) conversion verified", "AUTO"),
    ("or_calculated", 4, "Opening range successfully calculated (6 × M5)", "AUTO"),
    ("adr_calculated", 5, "Average daily range (ADR-14) calculated", "AUTO"),
    ("or_meets_min_width", 6, "Opening range meets minimum width (≥25% ADR)", "AUTO"),
    ("spread_within_limit", 7, "Spread within permitted limit (≤$3.00)", "AUTO"),
    ("sl_within_limit", 8, "Stop-loss distance within permitted limit (≤2.5%)", "AUTO"),
    ("no_duplicate_breakout", 9, "No duplicate breakout", "AUTO"),
    ("daily_limit_ok", 10, "Daily trade limit not reached", "AUTO"),
    ("news_restriction_checked", 11, "Economic-news & holiday restriction checked", "AUTO"),
    ("trading_window_open", 12, "Trading window still open (10:00–11:00 NY)", "AUTO"),
    ("signal_direction_confirmed", 13, "Signal direction confirmed (closed M5 breakout)", "AUTO"),
    ("levels_calculated", 14, "Entry, SL and TP calculated (~2R)", "AUTO"),
]


class ChecklistService:
    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def ensure_daily_checklist(self, ny_date: str) -> None:
        now = utc_now_iso()
        active_keys = [k for k, _, _, _ in CHECKLIST_DEFINITION]
        placeholders = ",".join("?" for _ in active_keys)
        with self.db.session() as conn:
            # Remove retired MT5-only items so existing days stay clean
            conn.execute(
                f"DELETE FROM checklist_items WHERE ny_date = ? AND item_key NOT IN ({placeholders})",
                (ny_date, *active_keys),
            )
            for key, order, label, mode in CHECKLIST_DEFINITION:
                conn.execute(
                    """
                    INSERT INTO checklist_items
                    (ny_date, item_key, item_order, label, verification_mode, status, evidence, updated_at_utc)
                    VALUES (?, ?, ?, ?, ?, 'PENDING', 'Awaiting verification', ?)
                    ON CONFLICT(ny_date, item_key) DO UPDATE SET
                        item_order = excluded.item_order,
                        label = excluded.label
                    """,
                    (ny_date, key, order, label, mode, now),
                )

    def update_from_evaluation(
        self,
        *,
        schedule: SessionSchedule,
        mt5_connected: bool,
        symbol_ready: bool,
        data_fresh: bool,
        news_restricted: bool,
        news_events: List[Dict[str, Any]],
        evaluation: Optional[EvaluationResult],
        symbol: str = "ETHUSD",
    ) -> List[Dict[str, Any]]:
        ny_date = schedule.ny_date.isoformat()
        self.ensure_daily_checklist(ny_date)

        wat_ok = verify_wat_conversion_invariant(schedule)
        updates: Dict[str, Tuple[str, str]] = {
            "market_data_available": (
                ("CONFIRMED", "Fresh M5/D1 completed candles received (live spot feed)." if not mt5_connected else "Fresh M5/D1 completed candles received from MT5.")
                if data_fresh
                else ("PENDING", "Awaiting fresh M5/D1 market data.")
            ),
            "ny_session_identified": (
                "CONFIRMED",
                f"Session {ny_date} ({schedule.ny_offset_label}).",
            ),
            "wat_conversion_verified": (
                ("CONFIRMED", f"WAT UTC+1 verified ({schedule.ny_offset_label} → WAT).")
                if wat_ok
                else ("FAILED", "Timezone invariant check failed.")
            ),
            "news_restriction_checked": (
                ("FAILED", f"High-impact exclusion: {', '.join(e['title'] for e in news_events)}.")
                if news_restricted
                else ("CONFIRMED", "No high-impact CPI/FOMC/holiday exclusion for today.")
            ),
        }

        if evaluation is not None:
            checks = evaluation.checks
            or_res = evaluation.opening_range
            if or_res:
                updates["or_calculated"] = (
                    "CONFIRMED",
                    f"ORH ${or_res.or_high:.2f} / ORL ${or_res.or_low:.2f} (width ${or_res.or_width:.2f}, {or_res.candle_count}/6 M5).",
                )
            else:
                updates["or_calculated"] = ("PENDING", "Requires 6 completed M5 candles (09:30–10:00 NY).")

            if evaluation.adr_14 is not None:
                updates["adr_calculated"] = ("CONFIRMED", f"ADR-14: ${evaluation.adr_14:.2f}.")
            else:
                updates["adr_calculated"] = ("PENDING", "Awaiting 14 completed daily candles.")

            if evaluation.or_adr_ratio is not None:
                pct = evaluation.or_adr_ratio * 100.0
                if checks.get("or_width_ok"):
                    updates["or_meets_min_width"] = ("CONFIRMED", f"OR width is {pct:.1f}% of ADR (≥25%).")
                else:
                    updates["or_meets_min_width"] = ("FAILED", f"OR width is {pct:.1f}% of ADR (<25% — NO TRADE).")
            else:
                updates["or_meets_min_width"] = ("PENDING", "Awaiting OR and ADR calculation.")

            if evaluation.spread_usd is not None:
                if checks.get("spread_ok"):
                    updates["spread_within_limit"] = ("CONFIRMED", f"Current spread ${evaluation.spread_usd:.2f} ≤ $3.00.")
                else:
                    updates["spread_within_limit"] = ("FAILED", f"Spread ${evaluation.spread_usd:.2f} exceeds $3.00 limit.")
            else:
                updates["spread_within_limit"] = ("PENDING", "No live quote available.")

            if "no_duplicate_breakout" in checks:
                updates["no_duplicate_breakout"] = (
                    ("CONFIRMED", "No duplicate breakout for current boundary.")
                    if checks["no_duplicate_breakout"]
                    else ("FAILED", "Duplicate breakout already processed today.")
                )

            if "daily_limit_ok" in checks:
                updates["daily_limit_ok"] = (
                    ("CONFIRMED", "Daily trade limit permits new setup.")
                    if checks["daily_limit_ok"]
                    else ("FAILED", "Daily trade limit or 1-win stop rule reached.")
                )

            if "window_open" in checks:
                updates["trading_window_open"] = (
                    ("CONFIRMED", "Entry window (10:00–11:00 NY) is open.")
                    if checks["window_open"]
                    else ("PENDING", "Entry window is not currently open.")
                )

            if evaluation.direction and checks.get("breakout_detected"):
                updates["signal_direction_confirmed"] = (
                    "CONFIRMED",
                    f"{evaluation.direction} breakout confirmed on closed M5 candle.",
                )
            else:
                updates["signal_direction_confirmed"] = ("PENDING", "No qualifying breakout candle yet.")

            if evaluation.risk is not None:
                r = evaluation.risk
                updates["sl_within_limit"] = (
                    ("CONFIRMED", f"SL distance {r.sl_distance_pct:.2f}% (${r.sl_distance_usd:.2f}) ≤ 2.5%.")
                    if r.sl_within_limit
                    else ("FAILED", f"SL distance {r.sl_distance_pct:.2f}% exceeds 2.5% max.")
                )
                updates["levels_calculated"] = (
                    "CONFIRMED",
                    f"Entry ${r.entry_price:.2f} | SL ${r.stop_loss:.2f} | TP ${r.take_profit:.2f} (~{r.risk_reward}R).",
                )
            else:
                updates["sl_within_limit"] = ("PENDING", "Awaiting breakout setup to verify SL distance.")
                updates["levels_calculated"] = ("PENDING", "Entry/SL/TP calculated once breakout confirms.")

        now = utc_now_iso()
        with self.db.session() as conn:
            for key, (status, evidence) in updates.items():
                conn.execute(
                    """
                    UPDATE checklist_items
                    SET status = ?, evidence = ?, updated_at_utc = ?
                    WHERE ny_date = ? AND item_key = ? AND verification_mode = 'AUTO'
                    """,
                    (status, evidence, now, ny_date, key),
                )

        return self.get_checklist(ny_date)

    def get_checklist(self, ny_date: str) -> Dict[str, Any]:
        self.ensure_daily_checklist(ny_date)
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM checklist_items WHERE ny_date = ? ORDER BY item_order ASC",
                (ny_date,),
            ).fetchall()
        items = [dict(r) for r in rows]
        total = len(items)
        confirmed = sum(1 for i in items if i["status"] == "CONFIRMED")
        failed = sum(1 for i in items if i["status"] == "FAILED")
        pending = sum(1 for i in items if i["status"] == "PENDING")
        pct = round((confirmed / total) * 100.0, 1) if total else 0.0
        return {
            "ny_date": ny_date,
            "total": total,
            "confirmed": confirmed,
            "failed": failed,
            "pending": pending,
            "completion_pct": pct,
            "items": items,
        }

    def toggle_manual_item(self, ny_date: str, item_key: str, checked: bool, actor: str = "trader") -> Dict[str, Any]:
        """Allow manual confirmation only for MANUAL checklist items (or explicit trader note override)."""
        self.ensure_daily_checklist(ny_date)
        status = "CONFIRMED" if checked else "PENDING"
        evidence = "Manually checked by trader." if checked else "Unchecked by trader."
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT verification_mode FROM checklist_items WHERE ny_date = ? AND item_key = ?",
                (ny_date, item_key),
            ).fetchone()
            if not row:
                raise KeyError(f"Checklist item '{item_key}' not found.")
            if row["verification_mode"] == "AUTO":
                raise PermissionError("Automated checklist items require live system evidence and cannot be manually forced.")
            conn.execute(
                "UPDATE checklist_items SET status = ?, evidence = ?, updated_at_utc = ? WHERE ny_date = ? AND item_key = ?",
                (status, evidence, utc_now_iso(), ny_date, item_key),
            )
        self.db.log_audit("INFO", "CHECKLIST", actor, "MANUAL_TOGGLE", {"ny_date": ny_date, "item_key": item_key, "status": status})
        return self.get_checklist(ny_date)
