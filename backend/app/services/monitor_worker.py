"""Background monitoring service that runs independently of the browser."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, Optional

from app.core.config import get_settings
from app.core.database import Database, get_db, utc_now_iso
from app.core.timezone_utils import format_wat, get_session_schedule, utc_now
from app.services.checklist_service import ChecklistService
from app.services.economic_calendar import EconomicCalendarService
from app.services.journal_service import JournalService
from app.services.mt5_bridge import ReadOnlyMT5Bridge
from app.services.notification_service import NotificationService
from app.services.signal_service import SignalService
from app.services.spot_market_feed import PublicSpotMarketFeed
from app.services.strategy_engine import StrategyConfig, evaluate_market


class MonitorWorker:
    def __init__(self, ws_broadcast=None) -> None:
        self.settings = get_settings()
        self.db: Database = get_db()
        self.mt5 = ReadOnlyMT5Bridge()
        self.econ = EconomicCalendarService(self.db)
        self.checklist = ChecklistService(self.db)
        self.signals = SignalService(self.db)
        self.notifications = NotificationService(self.db, self.signals)
        self.journal = JournalService(self.db, self.mt5)
        self.spot_feed = PublicSpotMarketFeed()
        self.ws_broadcast = ws_broadcast

        self.strategy_cfg = StrategyConfig(
            symbol=self.settings.strategy_symbol,
            default_lot_size=self.settings.strategy_default_lot_size,
            max_trades_per_day=self.settings.strategy_max_trades_per_day,
            stop_after_one_win=self.settings.strategy_stop_after_one_win,
            max_sl_distance_pct=self.settings.strategy_max_sl_distance_pct,
            max_spread_usd=self.settings.strategy_max_spread_usd,
            slippage_allowance_usd=self.settings.strategy_slippage_allowance_usd,
            min_or_adr_ratio=self.settings.strategy_min_or_adr_ratio,
            adr_days=self.settings.strategy_adr_days,
            target_rr=self.settings.strategy_target_rr,
            commission_per_lot_usd=self.settings.strategy_commission_per_lot_usd,
            cost_allowance_usd=self.settings.strategy_cost_allowance_usd,
            magic_number=self.settings.strategy_magic_number,
        )

        self._task: Optional[asyncio.Task] = None
        self._running = False
        self.last_snapshot: Dict[str, Any] = {}

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.mt5.disconnect()

    async def _loop(self) -> None:
        while self._running:
            try:
                snap = await self.run_cycle()
                if self.ws_broadcast:
                    await self.ws_broadcast({"type": "state_update", "data": snap})
            except Exception as exc:
                self.db.log_audit("ERROR", "MONITOR", "worker", "CYCLE_ERROR", {"error": str(exc)})
            await asyncio.sleep(max(2, self.settings.mt5_poll_interval_seconds))

    async def run_cycle(self) -> Dict[str, Any]:
        now = utc_now()
        schedule = get_session_schedule(now)
        ny_date = schedule.ny_date.isoformat()

        # Connect MT5 if configured as live
        if self.settings.mt5_mode.lower() == "live" and not self.mt5.connected:
            self.mt5.connect()

        account = self.mt5.get_account_snapshot()
        news_restricted, news_events = self.econ.check_date(schedule.ny_date)
        day_stats = self.journal.get_day_stats(ny_date)
        self.signals.expire_stale_signals(now)

        evaluation = None
        tick = None
        data_fresh = False
        open_positions = []
        feed_source = None

        if self.mt5.connected:
            tick = self.mt5.get_latest_tick()
            m5 = self.mt5.get_m5_candles(count=120)
            daily = self.mt5.get_daily_candles(count=20)
            open_positions = self.mt5.get_open_positions()
            data_fresh = bool(tick and len(m5) >= 6 and len(daily) >= self.strategy_cfg.adr_days)
            has_open_strat_pos = any(p.get("magic") == self.strategy_cfg.magic_number for p in open_positions)
            feed_source = "MT5 (Read-Only)"

            if tick:
                existing_dirs = self.signals.get_existing_directions_for_day(ny_date)
                evaluation = evaluate_market(
                    cfg=self.strategy_cfg,
                    schedule=schedule,
                    now_utc=now,
                    bid=tick.bid,
                    ask=tick.ask,
                    m5_candles=m5,
                    daily_candles=daily,
                    trades_taken_today=day_stats["total_trades"],
                    winning_trades_today=day_stats["winning_trades"],
                    has_open_strategy_position=has_open_strat_pos,
                    news_restricted=news_restricted,
                    news_reason=", ".join(e["title"] for e in news_events),
                    existing_breakout_directions=existing_dirs,
                )
        elif self.settings.market_feed_mode.lower() == "spot":
            spot = await self.spot_feed.fetch()
            if spot is not None:
                tick = spot
                feed_source = spot.source
                data_fresh = bool(len(spot.m5_candles) >= 6 and len(spot.daily_candles) >= self.strategy_cfg.adr_days)
                existing_dirs = self.signals.get_existing_directions_for_day(ny_date)
                evaluation = evaluate_market(
                    cfg=self.strategy_cfg,
                    schedule=schedule,
                    now_utc=now,
                    bid=spot.bid,
                    ask=spot.ask,
                    m5_candles=spot.m5_candles,
                    daily_candles=spot.daily_candles,
                    trades_taken_today=day_stats["total_trades"],
                    winning_trades_today=day_stats["winning_trades"],
                    has_open_strategy_position=False,
                    news_restricted=news_restricted,
                    news_reason=", ".join(e["title"] for e in news_events),
                    existing_breakout_directions=existing_dirs,
                )

        checklist = self.checklist.update_from_evaluation(
            schedule=schedule,
            mt5_connected=self.mt5.connected,
            symbol_ready=self.mt5.connected,
            data_fresh=data_fresh,
            news_restricted=news_restricted,
            news_events=news_events,
            evaluation=evaluation,
            symbol=self.strategy_cfg.symbol,
        )

        # Generate signal ONLY when every mandatory condition passed
        if evaluation and evaluation.eligible:
            new_sig = self.signals.create_signal_from_evaluation(
                schedule=schedule,
                evaluation=evaluation,
                checklist_completion_pct=checklist["completion_pct"],
                symbol=self.strategy_cfg.symbol,
            )
            if new_sig:
                await self.notifications.send_signal_alert(new_sig)

        active_sig = self.signals.get_active_signal(ny_date)
        overall_status = self._derive_overall_status(
            schedule_stage=schedule.to_dict(now)["stage"],
            news_restricted=news_restricted,
            evaluation=evaluation,
            active_signal=active_sig,
        )

        self._persist_session_state(ny_date, overall_status, evaluation)

        snapshot: Dict[str, Any] = {
            "updated_at_utc": utc_now_iso(),
            "updated_at_wat": format_wat(now),
            "overall_status": overall_status,
            "session": schedule.to_dict(now),
            "mt5": {
                "connected": account.connected,
                "mode": account.mode,
                "status": account.status,
                "message": account.message,
                "login": account.login,
                "server": account.server,
                "currency": account.currency,
                "balance": account.balance,
                "equity": account.equity,
                "last_sync_wat": format_wat(account.last_sync_utc) if account.last_sync_utc else None,
                "open_positions": open_positions,
            },
            "market": {
                "symbol": self.strategy_cfg.symbol,
                "feed_source": feed_source,
                "bid": tick.bid if tick else None,
                "ask": tick.ask if tick else None,
                "spread_usd": tick.spread_usd if tick else None,
                "or_high": evaluation.opening_range.or_high if (evaluation and evaluation.opening_range) else None,
                "or_low": evaluation.opening_range.or_low if (evaluation and evaluation.opening_range) else None,
                "or_width": evaluation.opening_range.or_width if (evaluation and evaluation.opening_range) else None,
                "adr_14": evaluation.adr_14 if evaluation else None,
                "or_adr_ratio_pct": round(evaluation.or_adr_ratio * 100, 1) if (evaluation and evaluation.or_adr_ratio is not None) else None,
                "breakout_status": (f"[{feed_source}] {evaluation.reason}" if (evaluation and feed_source) else (evaluation.reason if evaluation else "MT5 disconnected — awaiting live market data.")),
                "last_tick_wat": format_wat(tick.timestamp_utc) if tick else None,
            },
            "checklist": checklist,
            "active_signal": active_sig,
            "news": {
                "restricted": news_restricted,
                "events": news_events,
            },
            "journal_daily": day_stats,
            "notifications": self.notifications.get_channel_status(),
        }
        self.last_snapshot = snapshot
        return snapshot

    @staticmethod
    def _derive_overall_status(
        schedule_stage: Any,
        news_restricted: bool,
        evaluation: Any,
        active_signal: Optional[Dict[str, Any]],
    ) -> str:
        if news_restricted:
            return "NO TRADE TODAY"
        if active_signal and active_signal.get("status") in {"PENDING_APPROVAL", "APPROVED"}:
            return "SIGNAL CONFIRMED"
        if evaluation and evaluation.or_adr_ratio is not None and not evaluation.checks.get("or_width_ok"):
            return "NO TRADE TODAY"
        mapping = {
            "WEEKEND_CLOSED": "TRADING WINDOW CLOSED",
            "WAITING_FOR_SESSION": "WAITING FOR SESSION",
            "PREPARING": "PREPARING",
            "MONITORING_MARKET": "MONITORING MARKET",
            "ENTRY_CUTOFF_ACTIVE": "TRADING WINDOW CLOSED",
            "TRADING_WINDOW_CLOSED": "TRADING WINDOW CLOSED",
        }
        return mapping.get(str(schedule_stage), "WAITING FOR SESSION")

    def _persist_session_state(self, ny_date: str, status: str, evaluation: Any) -> None:
        or_h = evaluation.opening_range.or_high if (evaluation and evaluation.opening_range) else None
        or_l = evaluation.opening_range.or_low if (evaluation and evaluation.opening_range) else None
        or_w = evaluation.opening_range.or_width if (evaluation and evaluation.opening_range) else None
        adr = evaluation.adr_14 if evaluation else None
        ratio = evaluation.or_adr_ratio if evaluation else None
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO session_states (ny_date, overall_status, or_high, or_low, or_width, adr_14, or_adr_ratio, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ny_date) DO UPDATE SET
                    overall_status = excluded.overall_status,
                    or_high = COALESCE(excluded.or_high, session_states.or_high),
                    or_low = COALESCE(excluded.or_low, session_states.or_low),
                    or_width = COALESCE(excluded.or_width, session_states.or_width),
                    adr_14 = COALESCE(excluded.adr_14, session_states.adr_14),
                    or_adr_ratio = COALESCE(excluded.or_adr_ratio, session_states.or_adr_ratio),
                    updated_at_utc = excluded.updated_at_utc
                """,
                (ny_date, status, or_h, or_l, or_w, adr, ratio, utc_now_iso()),
            )
