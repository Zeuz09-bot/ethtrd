"""Unit tests for the ETHUSD New York 30-minute Opening Range Breakout strategy engine."""
from datetime import date, datetime, timedelta, timezone

from app.core.timezone_utils import get_session_schedule
from app.services.strategy_engine import (
    Candle,
    StrategyConfig,
    calculate_adr,
    calculate_opening_range,
    calculate_risk_levels,
    detect_first_breakout,
    evaluate_market,
)


def _build_or_candles(schedule, highs_lows):
    candles = []
    for i, (h, l) in enumerate(highs_lows):
        t = schedule.or_start_utc + timedelta(minutes=5 * i)
        candles.append(Candle(time_utc=t, open=(h + l) / 2, high=h, low=l, close=(h + l) / 2, is_closed=True))
    return candles


def _build_daily_candles(end_date: date, range_usd: float = 100.0, count: int = 14):
    candles = []
    for i in range(count):
        d = end_date - timedelta(days=count - i)
        t = datetime(d.year, d.month, d.day, 0, 0, tzinfo=timezone.utc)
        candles.append(Candle(time_utc=t, open=2000.0, high=2000.0 + range_usd / 2, low=2000.0 - range_usd / 2, close=2005.0, is_closed=True))
    return candles


def test_opening_range_requires_six_completed_candles():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    only_five = _build_or_candles(sched, [(2010, 1995)] * 5)
    assert calculate_opening_range(only_five, sched) is None

    six = _build_or_candles(sched, [(2010, 1995), (2020, 1990), (2015, 1992), (2018, 1994), (2012, 1991), (2019, 1993)])
    or_res = calculate_opening_range(six, sched)
    assert or_res is not None
    assert or_res.or_high == 2020.0
    assert or_res.or_low == 1990.0
    assert or_res.or_width == 30.0


def test_adr_14_calculation():
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=120.0, count=14)
    assert calculate_adr(daily, 14) == 120.0
    assert calculate_adr(daily[:13], 14) is None


def test_valid_buy_breakout_and_risk_levels():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    cfg = StrategyConfig()
    or_candles = _build_or_candles(sched, [(2020, 1990)] * 6)  # width = 30
    buy_candle = Candle(
        time_utc=sched.or_end_utc + timedelta(minutes=5),
        open=2018.0,
        high=2028.0,
        low=2017.0,
        close=2025.0,
        is_closed=True,
    )
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=100.0, count=14)  # 30 / 100 = 30% >= 25%

    res = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=11),
        bid=2024.0,
        ask=2025.0,
        m5_candles=or_candles + [buy_candle],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert res.eligible is True
    assert res.direction == "BUY"
    assert res.risk is not None
    assert res.risk.entry_price == 2025.0
    assert res.risk.stop_loss == 1990.0
    assert res.risk.sl_within_limit is True
    assert res.risk.take_profit > res.risk.entry_price + 2 * (2025.0 - 1990.0)


def test_valid_sell_breakout():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    cfg = StrategyConfig()
    or_candles = _build_or_candles(sched, [(2020, 1990)] * 6)
    sell_candle = Candle(
        time_utc=sched.or_end_utc,
        open=1992.0,
        high=1993.0,
        low=1982.0,
        close=1985.0,
        is_closed=True,
    )
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=100.0, count=14)

    res = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=6),
        bid=1985.0,
        ask=1986.0,
        m5_candles=or_candles + [sell_candle],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert res.eligible is True
    assert res.direction == "SELL"
    assert res.risk is not None
    assert res.risk.stop_loss == 2021.0  # ORH 2020 + $1 spread


def test_blocks_narrow_opening_range_below_25_pct_adr():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    cfg = StrategyConfig()
    or_candles = _build_or_candles(sched, [(2010, 1990)] * 6)  # width = 20
    buy_candle = Candle(time_utc=sched.or_end_utc, open=2009, high=2015, low=2008, close=2014, is_closed=True)
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=100.0, count=14)  # 20% < 25%

    res = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=6),
        bid=2013.0,
        ask=2014.0,
        m5_candles=or_candles + [buy_candle],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert res.eligible is False
    assert "NO TRADE" in res.reason


def test_spread_and_sl_distance_filters():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    cfg = StrategyConfig(max_spread_usd=3.0, max_sl_distance_pct=2.5)
    or_candles = _build_or_candles(sched, [(2030, 1990)] * 6)  # width = 40
    buy_candle = Candle(time_utc=sched.or_end_utc, open=2029, high=2036, low=2028, close=2035, is_closed=True)
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=100.0, count=14)

    # Spread $4.00 > $3.00
    res_spread = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=6),
        bid=2031.0,
        ask=2035.0,
        m5_candles=or_candles + [buy_candle],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert not res_spread.eligible
    assert "Spread" in res_spread.reason

    # SL distance > 2.5%
    wide_or = _build_or_candles(sched, [(2100, 1990)] * 6)  # width 110 (~5.2%)
    wide_buy = Candle(time_utc=sched.or_end_utc, open=2095, high=2110, low=2094, close=2105, is_closed=True)
    res_sl = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=6),
        bid=2104.0,
        ask=2105.0,
        m5_candles=wide_or + [wide_buy],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert not res_sl.eligible
    assert "Stop-loss distance" in res_sl.reason


def test_duplicate_breakout_and_daily_limits_and_news():
    sched = get_session_schedule(ny_date=date(2027, 1, 14))
    cfg = StrategyConfig()
    or_candles = _build_or_candles(sched, [(2020, 1990)] * 6)
    buy1 = Candle(time_utc=sched.or_end_utc, open=2019, high=2026, low=2018, close=2025, is_closed=True)
    daily = _build_daily_candles(date(2027, 1, 14), range_usd=100.0, count=14)

    # Duplicate BUY
    res_dup = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=10),
        bid=2024.0,
        ask=2025.0,
        m5_candles=or_candles + [buy1],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=False,
        existing_breakout_directions={"BUY"},
    )
    assert not res_dup.eligible
    assert res_dup.duplicate_detected is True

    # 1 winning trade stops trading for the day
    res_win = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=10),
        bid=2024.0,
        ask=2025.0,
        m5_candles=or_candles + [buy1],
        daily_candles=daily,
        trades_taken_today=1,
        winning_trades_today=1,
        has_open_strategy_position=False,
        news_restricted=False,
    )
    assert not res_win.eligible
    assert "1 winning trade" in res_win.reason

    # News restriction
    res_news = evaluate_market(
        cfg=cfg,
        schedule=sched,
        now_utc=sched.or_end_utc + timedelta(minutes=10),
        bid=2024.0,
        ask=2025.0,
        m5_candles=or_candles + [buy1],
        daily_candles=daily,
        trades_taken_today=0,
        winning_trades_today=0,
        has_open_strategy_position=False,
        news_restricted=True,
        news_reason="US CPI Release",
    )
    assert not res_news.eligible
    assert "Economic/holiday exclusion" in res_news.reason
