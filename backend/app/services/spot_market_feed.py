"""Read-only public spot ETH-USD market-data adapter (Coinbase primary, Kraken fallback).

Used when MetaTrader 5 is not connected (e.g., on Vercel serverless hosting).
Clearly tagged as SPOT_REFERENCE data — never claims to be broker MT5 quotes.
Strictly returns completed candles only (excludes the currently forming candle).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

import httpx

from app.services.strategy_engine import Candle


@dataclass(frozen=True)
class SpotSnapshot:
    source: str
    symbol: str
    bid: float
    ask: float
    spread_usd: float
    timestamp_utc: datetime
    m5_candles: List[Candle]
    daily_candles: List[Candle]


class PublicSpotMarketFeed:
    """Fetches real-time ETH-USD ticker + completed M5 & D1 candles without API keys."""

    def __init__(self, timeout_seconds: float = 8.0) -> None:
        self.timeout = timeout_seconds
        self.last_error: str = ""

    async def fetch(self) -> Optional[SpotSnapshot]:
        for fetcher in (self._fetch_coinbase, self._fetch_kraken):
            try:
                snap = await fetcher()
                if snap is not None:
                    self.last_error = ""
                    return snap
            except Exception as exc:
                self.last_error = str(exc)
        return None

    async def _fetch_coinbase(self) -> Optional[SpotSnapshot]:
        base = "https://api.exchange.coinbase.com/products/ETH-USD"
        headers = {"User-Agent": "ETHUSD-Trading-Assistant/1.0"}
        now = datetime.now(timezone.utc)
        async with httpx.AsyncClient(timeout=self.timeout, headers=headers) as client:
            t_resp = await client.get(f"{base}/ticker")
            m5_resp = await client.get(f"{base}/candles", params={"granularity": 300})
            d1_resp = await client.get(f"{base}/candles", params={"granularity": 86400})

        if t_resp.status_code != 200 or m5_resp.status_code != 200 or d1_resp.status_code != 200:
            self.last_error = f"Coinbase HTTP {t_resp.status_code}/{m5_resp.status_code}/{d1_resp.status_code}"
            return None

        tdata = t_resp.json()
        bid = float(tdata.get("bid") or 0)
        ask = float(tdata.get("ask") or 0)
        if bid <= 0 or ask <= 0 or ask < bid:
            return None

        time_str = tdata.get("time")
        if time_str:
            clean_ts = time_str.replace("Z", "+00:00")
            if "." in clean_ts and "+" in clean_ts:
                head, tail = clean_ts.split(".", 1)
                frac, tz = tail.split("+", 1)
                clean_ts = f"{head}.{frac[:6]}+{tz}"
            try:
                ts = datetime.fromisoformat(clean_ts)
            except ValueError:
                ts = now
        else:
            ts = now

        # Coinbase returns [time, low, high, open, close, volume] newest first
        m5_candles: List[Candle] = []
        for row in m5_resp.json():
            c_open = datetime.fromtimestamp(int(row[0]), tz=timezone.utc)
            if c_open + timedelta(minutes=5) <= now:
                m5_candles.append(
                    Candle(
                        time_utc=c_open,
                        low=float(row[1]),
                        high=float(row[2]),
                        open=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        is_closed=True,
                    )
                )
        m5_candles.sort(key=lambda c: c.time_utc)

        daily_candles: List[Candle] = []
        for row in d1_resp.json():
            c_open = datetime.fromtimestamp(int(row[0]), tz=timezone.utc)
            if c_open + timedelta(days=1) <= now:
                daily_candles.append(
                    Candle(
                        time_utc=c_open,
                        low=float(row[1]),
                        high=float(row[2]),
                        open=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        is_closed=True,
                    )
                )
        daily_candles.sort(key=lambda c: c.time_utc)

        return SpotSnapshot(
            source="Coinbase Spot (ETH-USD)",
            symbol="ETHUSD",
            bid=round(bid, 2),
            ask=round(ask, 2),
            spread_usd=round(ask - bid, 2),
            timestamp_utc=ts,
            m5_candles=m5_candles,
            daily_candles=daily_candles,
        )

    async def _fetch_kraken(self) -> Optional[SpotSnapshot]:
        base = "https://api.kraken.com/0/public"
        now = datetime.now(timezone.utc)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            t_resp = await client.get(f"{base}/Ticker", params={"pair": "ETHUSD"})
            m5_resp = await client.get(f"{base}/OHLC", params={"pair": "ETHUSD", "interval": 5})
            d1_resp = await client.get(f"{base}/OHLC", params={"pair": "ETHUSD", "interval": 1440})

        if t_resp.status_code != 200 or m5_resp.status_code != 200 or d1_resp.status_code != 200:
            self.last_error = f"Kraken HTTP {t_resp.status_code}/{m5_resp.status_code}/{d1_resp.status_code}"
            return None

        t_result = t_resp.json().get("result") or {}
        pair_key = next(iter(t_result.keys()), None)
        if not pair_key:
            return None
        tk = t_result[pair_key]
        ask = float(tk["a"][0])
        bid = float(tk["b"][0])
        if bid <= 0 or ask <= 0 or ask < bid:
            return None

        def parse_ohlc(resp_json: dict, span: timedelta) -> List[Candle]:
            res = resp_json.get("result") or {}
            rows = next((v for k, v in res.items() if k != "last"), [])
            out: List[Candle] = []
            for r in rows:
                c_open = datetime.fromtimestamp(int(r[0]), tz=timezone.utc)
                if c_open + span <= now:
                    out.append(
                        Candle(
                            time_utc=c_open,
                            open=float(r[1]),
                            high=float(r[2]),
                            low=float(r[3]),
                            close=float(r[4]),
                            volume=float(r[6]),
                            is_closed=True,
                        )
                    )
            out.sort(key=lambda c: c.time_utc)
            return out

        m5 = parse_ohlc(m5_resp.json(), timedelta(minutes=5))
        d1 = parse_ohlc(d1_resp.json(), timedelta(days=1))
        return SpotSnapshot(
            source="Kraken Spot (ETHUSD)",
            symbol="ETHUSD",
            bid=round(bid, 2),
            ask=round(ask, 2),
            spread_usd=round(ask - bid, 2),
            timestamp_utc=now,
            m5_candles=m5,
            daily_candles=d1,
        )
