"""Strictly READ-ONLY MetaTrader 5 Python bridge.

SAFETY GUARANTEE:
This module NEVER imports, calls, or exposes order_send, order_calc_margin for execution,
position modification, or trade closing. It only reads ticks, bars, account info, open
positions, and closed deal history.

When MT5 is disabled or unavailable, it reports status='DISCONNECTED' honestly and never
fabricates prices, candles, or balances.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.core.config import get_settings
from app.core.timezone_utils import broker_timestamp_to_utc, utc_now
from app.services.strategy_engine import Candle


@dataclass(frozen=True)
class TickQuote:
    symbol: str
    bid: float
    ask: float
    spread_usd: float
    timestamp_utc: datetime


@dataclass(frozen=True)
class MT5AccountSnapshot:
    connected: bool
    mode: str
    status: str
    message: str
    login: Optional[str] = None
    server: Optional[str] = None
    currency: str = "USD"
    balance: Optional[float] = None
    equity: Optional[float] = None
    free_margin: Optional[float] = None
    last_sync_utc: Optional[datetime] = None


class ReadOnlyMT5Bridge:
    """Read-only adapter around the official MetaTrader5 Python package."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._mt5: Any = None
        self._connected: bool = False
        self._last_error: str = "MT5 bridge disabled (set MT5_MODE=live in .env to connect)."
        self._last_sync_utc: Optional[datetime] = None
        self._retry_count: int = 0
        self._max_retries: int = 5
        self._broker_offset_hours: float = (
            float(self.settings.mt5_broker_timezone_override)
            if self.settings.mt5_broker_timezone_override
            else 0.0
        )

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def last_sync_utc(self) -> Optional[datetime]:
        return self._last_sync_utc

    def connect(self) -> bool:
        if self.settings.mt5_mode.lower() != "live":
            self._connected = False
            self._last_error = "MT5_MODE is disabled. Running in read-only offline mode."
            return False

        if self._retry_count >= self._max_retries:
            self._connected = False
            self._last_error = f"Max MT5 reconnection attempts ({self._max_retries}) reached. Check terminal."
            return False

        try:
            import MetaTrader5 as mt5  # type: ignore
        except ImportError:
            self._connected = False
            self._last_error = "MetaTrader5 Python package is not installed on this host."
            return False

        init_kwargs: Dict[str, Any] = {}
        if self.settings.mt5_terminal_path:
            init_kwargs["path"] = self.settings.mt5_terminal_path
        if self.settings.mt5_login and self.settings.mt5_password and self.settings.mt5_server:
            init_kwargs["login"] = int(self.settings.mt5_login)
            init_kwargs["password"] = self.settings.mt5_password
            init_kwargs["server"] = self.settings.mt5_server

        if not mt5.initialize(**init_kwargs):
            self._retry_count += 1
            self._connected = False
            self._last_error = f"MT5 initialize failed: {mt5.last_error()}"
            return False

        if not mt5.symbol_select(self.settings.strategy_symbol, True):
            self._connected = False
            self._last_error = f"Symbol '{self.settings.strategy_symbol}' not found or unavailable in MT5."
            return False

        self._mt5 = mt5
        self._connected = True
        self._retry_count = 0
        self._last_error = ""
        self._last_sync_utc = utc_now()
        return True

    def disconnect(self) -> None:
        if self._mt5 is not None:
            try:
                self._mt5.shutdown()
            except Exception:
                pass
        self._connected = False

    def reset_retries(self) -> None:
        self._retry_count = 0

    def get_account_snapshot(self) -> MT5AccountSnapshot:
        if not self._connected or self._mt5 is None:
            return MT5AccountSnapshot(
                connected=False,
                mode="READ_ONLY",
                status="DISCONNECTED",
                message=self._last_error or "MT5 disconnected.",
                last_sync_utc=self._last_sync_utc,
            )
        info = self._mt5.account_info()
        if info is None:
            self._connected = False
            self._last_error = f"Unable to read MT5 account info: {self._mt5.last_error()}"
            return MT5AccountSnapshot(
                connected=False,
                mode="READ_ONLY",
                status="DISCONNECTED",
                message=self._last_error,
                last_sync_utc=self._last_sync_utc,
            )
        self._last_sync_utc = utc_now()
        masked_login = f"****{str(info.login)[-4:]}" if info.login else None
        return MT5AccountSnapshot(
            connected=True,
            mode="READ_ONLY",
            status="CONNECTED",
            message="Connected (read-only mode — automated execution disabled).",
            login=masked_login,
            server=str(info.server),
            currency=str(info.currency),
            balance=round(float(info.balance), 2),
            equity=round(float(info.equity), 2),
            free_margin=round(float(info.margin_free), 2),
            last_sync_utc=self._last_sync_utc,
        )

    def get_latest_tick(self, symbol: Optional[str] = None) -> Optional[TickQuote]:
        if not self._connected or self._mt5 is None:
            return None
        sym = symbol or self.settings.strategy_symbol
        tick = self._mt5.symbol_info_tick(sym)
        if tick is None or tick.bid <= 0 or tick.ask <= 0:
            self._last_error = f"No live tick returned for {sym}."
            return None
        ts = broker_timestamp_to_utc(int(tick.time), self._broker_offset_hours)
        self._last_sync_utc = utc_now()
        return TickQuote(
            symbol=sym,
            bid=float(tick.bid),
            ask=float(tick.ask),
            spread_usd=round(float(tick.ask - tick.bid), 2),
            timestamp_utc=ts,
        )

    def get_m5_candles(self, count: int = 120, symbol: Optional[str] = None) -> List[Candle]:
        """Fetch completed M5 candles (starts at shift=1 to exclude the live forming bar)."""
        if not self._connected or self._mt5 is None:
            return []
        sym = symbol or self.settings.strategy_symbol
        rates = self._mt5.copy_rates_from_pos(sym, self._mt5.TIMEFRAME_M5, 1, count)
        if rates is None:
            return []
        self._last_sync_utc = utc_now()
        return [
            Candle(
                time_utc=broker_timestamp_to_utc(int(r["time"]), self._broker_offset_hours),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=float(r["tick_volume"]),
                is_closed=True,
            )
            for r in rates
        ]

    def get_daily_candles(self, count: int = 20, symbol: Optional[str] = None) -> List[Candle]:
        """Fetch completed D1 candles (shift=1 excludes today's forming daily candle)."""
        if not self._connected or self._mt5 is None:
            return []
        sym = symbol or self.settings.strategy_symbol
        rates = self._mt5.copy_rates_from_pos(sym, self._mt5.TIMEFRAME_D1, 1, count)
        if rates is None:
            return []
        self._last_sync_utc = utc_now()
        return [
            Candle(
                time_utc=broker_timestamp_to_utc(int(r["time"]), self._broker_offset_hours),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=float(r["tick_volume"]),
                is_closed=True,
            )
            for r in rates
        ]

    def get_open_positions(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        if not self._connected or self._mt5 is None:
            return []
        sym = symbol or self.settings.strategy_symbol
        positions = self._mt5.positions_get(symbol=sym) or []
        return [
            {
                "ticket": str(p.ticket),
                "symbol": p.symbol,
                "direction": "BUY" if p.type == 0 else "SELL",
                "volume": float(p.volume),
                "entry_price": float(p.price_open),
                "stop_loss": float(p.sl) if p.sl else None,
                "take_profit": float(p.tp) if p.tp else None,
                "profit_loss": round(float(p.profit), 2),
                "swap": round(float(p.swap), 2),
                "magic": int(p.magic),
                "opened_at_utc": broker_timestamp_to_utc(int(p.time), self._broker_offset_hours).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for p in positions
        ]

    def get_closed_trades(self, days: int = 30, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        """Reconstruct completed trades from MT5 history_deals_get."""
        if not self._connected or self._mt5 is None:
            return []
        sym = symbol or self.settings.strategy_symbol
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=days)
        deals = self._mt5.history_deals_get(start, now) or []
        # Group deals by position_id (DEAL_ENTRY_IN=0, DEAL_ENTRY_OUT=1)
        by_pos: Dict[int, Dict[str, Any]] = {}
        for d in deals:
            if d.symbol != sym:
                continue
            entry = by_pos.setdefault(int(d.position_id), {"in": None, "out": None})
            if d.entry == 0:
                entry["in"] = d
            elif d.entry == 1:
                entry["out"] = d

        trades: List[Dict[str, Any]] = []
        for pos_id, pair in by_pos.items():
            din = pair["in"]
            dout = pair["out"]
            if not din or not dout:
                continue
            opened = broker_timestamp_to_utc(int(din.time), self._broker_offset_hours)
            closed = broker_timestamp_to_utc(int(dout.time), self._broker_offset_hours)
            duration = max(0, int((closed - opened).total_seconds()))
            direction = "BUY" if din.type == 0 else "SELL"
            trades.append(
                {
                    "mt5_ticket": str(pos_id),
                    "symbol": sym,
                    "direction": direction,
                    "entry_price": float(din.price),
                    "exit_price": float(dout.price),
                    "lot_size": float(dout.volume),
                    "profit_loss": round(float(dout.profit), 2),
                    "commission": round(float(din.commission) + float(dout.commission), 2),
                    "swap": round(float(dout.swap), 2),
                    "duration_seconds": duration,
                    "opened_at_utc": opened.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "closed_at_utc": closed.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
        return trades
