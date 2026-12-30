"""Pure strategy engine for ETHUSD New York 30-Minute Opening Range Breakout.

Strictly preserves every rule specified in the ETH_NY_RangeBreakout specification:
- Symbol: ETHUSD, Timeframe: M5
- Opening range: 09:30 - 10:00 America/New_York (6 completed M5 candles)
- ADR: Average daily range of previous 14 completed daily candles
- Minimum OR filter: OR Width >= 25% of ADR (otherwise NO TRADE)
- BUY: First completed M5 candle closing strictly above ORH during [10:00, 11:00) NY
- SELL: First completed M5 candle closing strictly below ORL during [10:00, 11:00) NY
- Max SL distance: 2.5% of entry price
- Max spread: $3.00
- Slippage allowance: $0.50
- Stop loss: opposite opening-range boundary, adjusted for spread where appropriate
- Take profit: ~2R including transaction-cost allowance
- Daily restrictions: stop after 1 winning trade, max 2 trades per day, no duplicate breakout,
  no signal while an existing strategy position is open, respect news/holiday exclusions.

IMPORTANT: Pure calculation engine. Contains ZERO order-execution code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from app.core.timezone_utils import SessionSchedule, to_utc


@dataclass(frozen=True)
class Candle:
    time_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    is_closed: bool = True


@dataclass(frozen=True)
class StrategyConfig:
    symbol: str = "ETHUSD"
    default_lot_size: float = 0.01
    max_trades_per_day: int = 2
    stop_after_one_win: bool = True
    max_sl_distance_pct: float = 2.5
    max_spread_usd: float = 3.00
    slippage_allowance_usd: float = 0.50
    min_or_adr_ratio: float = 0.25
    adr_days: int = 14
    target_rr: float = 2.0
    commission_per_lot_usd: float = 0.00
    cost_allowance_usd: float = 0.50
    magic_number: int = 20260930


@dataclass(frozen=True)
class OpeningRangeResult:
    or_high: float
    or_low: float
    or_width: float
    candle_count: int
    candles: Tuple[Candle, ...]


@dataclass(frozen=True)
class RiskCalculation:
    direction: str
    entry_price: float
    stop_loss: float
    take_profit: float
    sl_distance_usd: float
    sl_distance_pct: float
    cost_buffer_usd: float
    risk_reward: float
    sl_within_limit: bool


@dataclass(frozen=True)
class EvaluationResult:
    eligible: bool
    reason: str
    direction: Optional[str] = None
    confirmation_candle: Optional[Candle] = None
    opening_range: Optional[OpeningRangeResult] = None
    adr_14: Optional[float] = None
    or_adr_ratio: Optional[float] = None
    spread_usd: Optional[float] = None
    risk: Optional[RiskCalculation] = None
    duplicate_detected: bool = False
    checks: dict = field(default_factory=dict)


def filter_opening_range_candles(m5_candles: Sequence[Candle], schedule: SessionSchedule) -> List[Candle]:
    """Select the completed M5 candles whose open time falls inside [09:30, 10:00) NY."""
    selected: List[Candle] = []
    for c in m5_candles:
        if not c.is_closed:
            continue
        ts = to_utc(c.time_utc)
        if schedule.or_start_utc <= ts < schedule.or_end_utc:
            selected.append(c)
    selected.sort(key=lambda c: to_utc(c.time_utc))
    return selected


def calculate_opening_range(m5_candles: Sequence[Candle], schedule: SessionSchedule) -> Optional[OpeningRangeResult]:
    """Calculate ORH/ORL from the 6 completed M5 candles of the 09:30-10:00 NY session.

    Returns None if fewer than 6 completed candles are available (never fabricates).
    """
    or_candles = filter_opening_range_candles(m5_candles, schedule)
    if len(or_candles) != 6:
        return None
    or_high = max(c.high for c in or_candles)
    or_low = min(c.low for c in or_candles)
    if or_high <= or_low:
        return None
    return OpeningRangeResult(
        or_high=round(or_high, 2),
        or_low=round(or_low, 2),
        or_width=round(or_high - or_low, 2),
        candle_count=len(or_candles),
        candles=tuple(or_candles),
    )


def calculate_adr(daily_candles: Sequence[Candle], days: int = 14) -> Optional[float]:
    """Calculate Average Daily Range (high - low) from the previous N completed daily candles."""
    closed = [c for c in daily_candles if c.is_closed]
    if len(closed) < days:
        return None
    closed.sort(key=lambda c: to_utc(c.time_utc))
    window = closed[-days:]
    ranges = [c.high - c.low for c in window if c.high >= c.low]
    if len(ranges) != days:
        return None
    adr = sum(ranges) / days
    return round(adr, 2) if adr > 0 else None


def detect_first_breakout(
    m5_candles: Sequence[Candle],
    or_result: OpeningRangeResult,
    schedule: SessionSchedule,
) -> Tuple[Optional[str], Optional[Candle], bool, bool]:
    """Scan completed M5 candles in the entry window [10:00, 11:00) NY.

    Returns:
        (direction, confirmation_candle, buy_breakout_seen, sell_breakout_seen)

    Only the *first* qualifying breakout in a direction is returned.
    Subsequent candles closing beyond the same boundary do not generate new signals.
    """
    entry_candles = [
        c for c in m5_candles
        if c.is_closed and schedule.or_end_utc <= to_utc(c.time_utc) < schedule.entry_cutoff_utc
    ]
    entry_candles.sort(key=lambda c: to_utc(c.time_utc))

    buy_seen = False
    sell_seen = False
    first_direction: Optional[str] = None
    first_candle: Optional[Candle] = None

    for c in entry_candles:
        is_buy = c.close > or_result.or_high
        is_sell = c.close < or_result.or_low
        if is_buy and not buy_seen:
            buy_seen = True
            if first_direction is None:
                first_direction = "BUY"
                first_candle = c
        elif is_sell and not sell_seen:
            sell_seen = True
            if first_direction is None:
                first_direction = "SELL"
                first_candle = c

    return first_direction, first_candle, buy_seen, sell_seen


def calculate_risk_levels(
    direction: str,
    bid: float,
    ask: float,
    or_result: OpeningRangeResult,
    cfg: StrategyConfig,
) -> RiskCalculation:
    """Calculate Entry, SL, TP (~2R incl. transaction-cost allowance), and SL % check.

    - BUY enters at ask; SL at ORL (bid side reference; adjusted down by slippage/buffer margin).
    - SELL enters at bid; SL at ORH + spread (ask side exit reference).
    - TP targets ~2R after adding spread + slippage + commission cost allowance so realized R stays ~2R.
    """
    spread = max(0.0, round(ask - bid, 4))
    commission_per_unit = cfg.commission_per_lot_usd * cfg.default_lot_size
    cost_buffer = round(spread + cfg.slippage_allowance_usd + cfg.cost_allowance_usd + commission_per_unit, 2)

    if direction == "BUY":
        entry = round(ask, 2)
        stop_loss = round(or_result.or_low, 2)
        sl_distance = round(entry - stop_loss, 2)
        tp_distance = round((sl_distance * cfg.target_rr) + cost_buffer, 2)
        take_profit = round(entry + tp_distance, 2)
    elif direction == "SELL":
        entry = round(bid, 2)
        stop_loss = round(or_result.or_high + spread, 2)
        sl_distance = round(stop_loss - entry, 2)
        tp_distance = round((sl_distance * cfg.target_rr) + cost_buffer, 2)
        take_profit = round(entry - tp_distance, 2)
    else:
        raise ValueError(f"Unsupported direction: {direction}")

    sl_pct = (sl_distance / entry * 100.0) if entry > 0 else 999.0
    sl_valid = 0 < sl_distance and sl_pct <= cfg.max_sl_distance_pct
    net_reward = max(0.0, tp_distance - cost_buffer)
    rr = round(net_reward / sl_distance, 2) if sl_distance > 0 else 0.0

    return RiskCalculation(
        direction=direction,
        entry_price=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        sl_distance_usd=round(sl_distance, 2),
        sl_distance_pct=round(sl_pct, 3),
        cost_buffer_usd=cost_buffer,
        risk_reward=rr,
        sl_within_limit=sl_valid,
    )


def evaluate_market(
    *,
    cfg: StrategyConfig,
    schedule: SessionSchedule,
    now_utc: datetime,
    bid: Optional[float],
    ask: Optional[float],
    m5_candles: Sequence[Candle],
    daily_candles: Sequence[Candle],
    trades_taken_today: int,
    winning_trades_today: int,
    has_open_strategy_position: bool,
    news_restricted: bool,
    news_reason: str = "",
    existing_breakout_directions: Optional[set[str]] = None,
) -> EvaluationResult:
    """Evaluate every mandatory strategy condition and return full verifiable evidence."""
    existing_dirs = existing_breakout_directions or set()
    now = to_utc(now_utc)
    checks: dict = {}

    # 1. Trading window open
    window_open = schedule.or_end_utc <= now < schedule.entry_cutoff_utc
    checks["window_open"] = window_open

    # 2. News/holiday exclusion
    checks["news_clear"] = not news_restricted

    # 3. Daily trade limits
    limit_ok = trades_taken_today < cfg.max_trades_per_day
    if cfg.stop_after_one_win and winning_trades_today >= 1:
        limit_ok = False
    checks["daily_limit_ok"] = limit_ok

    # 4. Existing strategy position
    checks["no_open_position"] = not has_open_strategy_position

    # 5. Live quotes & spread
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        checks["spread_ok"] = False
        return EvaluationResult(
            eligible=False,
            reason="Valid live bid/ask quote unavailable.",
            checks=checks,
        )
    spread = round(ask - bid, 2)
    spread_ok = spread <= cfg.max_spread_usd
    checks["spread_ok"] = spread_ok

    # 6. Opening range
    or_result = calculate_opening_range(m5_candles, schedule)
    checks["or_calculated"] = or_result is not None

    # 7. Average daily range
    adr_14 = calculate_adr(daily_candles, cfg.adr_days)
    checks["adr_calculated"] = adr_14 is not None

    if or_result is None:
        return EvaluationResult(
            eligible=False,
            reason="Opening range incomplete (requires 6 completed M5 candles for 09:30-10:00 NY).",
            adr_14=adr_14,
            spread_usd=spread,
            checks=checks,
        )

    if adr_14 is None or adr_14 <= 0:
        return EvaluationResult(
            eligible=False,
            reason=f"ADR({cfg.adr_days}) unavailable (requires {cfg.adr_days} completed daily candles).",
            opening_range=or_result,
            spread_usd=spread,
            checks=checks,
        )

    # 8. Opening range minimum width (>= 25% of ADR)
    or_adr_ratio = round(or_result.or_width / adr_14, 4)
    or_width_ok = or_adr_ratio >= cfg.min_or_adr_ratio
    checks["or_width_ok"] = or_width_ok

    if news_restricted:
        return EvaluationResult(
            eligible=False,
            reason=f"NO TRADE: Economic/holiday exclusion active ({news_reason}).",
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    if not or_width_ok:
        return EvaluationResult(
            eligible=False,
            reason=(
                f"NO TRADE: Opening Range width (${or_result.or_width:.2f}) is "
                f"{or_adr_ratio * 100:.1f}% of ADR (${adr_14:.2f}), below required {cfg.min_or_adr_ratio * 100:.0f}%."
            ),
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    if not window_open:
        return EvaluationResult(
            eligible=False,
            reason="Entry window is not currently open (10:00-11:00 NY).",
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    if not limit_ok:
        reason = (
            "Daily stop rule: 1 winning trade already recorded today."
            if cfg.stop_after_one_win and winning_trades_today >= 1
            else f"Daily trade limit ({cfg.max_trades_per_day}) reached."
        )
        return EvaluationResult(
            eligible=False,
            reason=reason,
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    if has_open_strategy_position:
        return EvaluationResult(
            eligible=False,
            reason="Existing strategy position is currently open.",
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    # 9. Breakout detection (completed M5 candles only)
    direction, conf_candle, _, _ = detect_first_breakout(m5_candles, or_result, schedule)
    if direction is None or conf_candle is None:
        checks["breakout_detected"] = False
        checks["no_duplicate_breakout"] = True
        return EvaluationResult(
            eligible=False,
            reason="Monitoring market: awaiting completed M5 candle close outside Opening Range.",
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    checks["breakout_detected"] = True

    # 10. Duplicate breakout prevention
    if direction in existing_dirs:
        checks["no_duplicate_breakout"] = False
        return EvaluationResult(
            eligible=False,
            reason=f"Duplicate {direction} breakout prevented: signal already generated for this boundary today.",
            direction=direction,
            confirmation_candle=conf_candle,
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            duplicate_detected=True,
            checks=checks,
        )
    checks["no_duplicate_breakout"] = True

    # 11. Spread filter
    if not spread_ok:
        return EvaluationResult(
            eligible=False,
            reason=f"Spread ${spread:.2f} exceeds maximum allowed ${cfg.max_spread_usd:.2f}.",
            direction=direction,
            confirmation_candle=conf_candle,
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            checks=checks,
        )

    # 12. Risk / SL / TP calculation
    risk = calculate_risk_levels(direction, bid, ask, or_result, cfg)
    checks["sl_within_limit"] = risk.sl_within_limit
    if not risk.sl_within_limit:
        return EvaluationResult(
            eligible=False,
            reason=(
                f"Stop-loss distance {risk.sl_distance_pct:.2f}% exceeds maximum "
                f"{cfg.max_sl_distance_pct:.2f}% of entry price."
            ),
            direction=direction,
            confirmation_candle=conf_candle,
            opening_range=or_result,
            adr_14=adr_14,
            or_adr_ratio=or_adr_ratio,
            spread_usd=spread,
            risk=risk,
            checks=checks,
        )

    return EvaluationResult(
        eligible=True,
        reason=f"All mandatory conditions passed. {direction} breakout confirmed by completed M5 close.",
        direction=direction,
        confirmation_candle=conf_candle,
        opening_range=or_result,
        adr_14=adr_14,
        or_adr_ratio=or_adr_ratio,
        spread_usd=spread,
        risk=risk,
        checks=checks,
    )
