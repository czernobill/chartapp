"""Gemeinsame Fakes und Testdaten-Bauer. Kein Test geht ins Internet."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pandas as pd

from chartapp.domain import ActionKind, AssetClass, Bar, CorporateAction, Instrument, Interval
from chartapp.errors import RateLimited, SymbolNotFound
from chartapp.providers.base import FetchResult

YF_COLUMNS = ["Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"]


def yf_frame(rows: Sequence[tuple[str, float, float, float, float, float]], tz: str,
             dividends: Mapping[str, float] | None = None,
             splits: Mapping[str, float] | None = None) -> pd.DataFrame:
    """Baut ein DataFrame wie yfinance.Ticker.history(actions=True, auto_adjust=False)."""
    dividends = dividends or {}
    splits = splits or {}
    idx = pd.DatetimeIndex([pd.Timestamp(r[0]) for r in rows]).tz_localize(tz)
    data = [
        [r[1], r[2], r[3], r[4], r[5], dividends.get(r[0], 0.0), splits.get(r[0], 0.0)]
        for r in rows
    ]
    return pd.DataFrame(data, index=idx, columns=YF_COLUMNS)


class FakeYahooClient:
    def __init__(self, frames: Mapping[tuple[str, str], pd.DataFrame] | None = None,
                 meta: Mapping[str, Mapping[str, Any]] | None = None,
                 quotes: Sequence[Mapping[str, Any]] = (),
                 failures_before_success: int = 0) -> None:
        self.frames = dict(frames or {})
        self.meta = dict(meta or {})
        self.quotes = list(quotes)
        self.failures_left = failures_before_success
        self.calls: list[tuple[str, str, datetime | None, datetime | None]] = []

    def history(self, symbol: str, *, interval: str, start: datetime | None,
                end: datetime | None) -> pd.DataFrame:
        self.calls.append((symbol, interval, start, end))
        if self.failures_left > 0:
            self.failures_left -= 1
            raise RateLimited("zu viele Anfragen")
        frame = self.frames.get((symbol, interval))
        if frame is None:
            return pd.DataFrame(columns=YF_COLUMNS)
        out = frame
        if start is not None:
            out = out[out.index >= pd.Timestamp(start)]
        if end is not None:
            out = out[out.index < pd.Timestamp(end)]
        return out

    def metadata(self, symbol: str) -> Mapping[str, Any]:
        if symbol not in self.meta:
            raise SymbolNotFound(symbol)
        return self.meta[symbol]

    def search(self, text: str, limit: int) -> list[Mapping[str, Any]]:
        return self.quotes[:limit]


def kline(open_ms: int, o: float, h: float, lo: float, c: float, v: float,
          step_ms: int = 300_000) -> list[Any]:
    return [open_ms, f"{o}", f"{h}", f"{lo}", f"{c}", f"{v}", open_ms + step_ms - 1,
            "0", 1, "0", "0", "0"]


class FakeBinance:
    """httpx-MockTransport-Handler, der die öffentlichen Binance-Endpunkte nachbildet."""

    def __init__(self, klines: Mapping[str, Sequence[list[Any]]] | None = None,
                 symbols: Sequence[Mapping[str, Any]] = (),
                 rate_limit_first: int = 0, down_hosts: Sequence[str] = ()) -> None:
        self.klines = {k: list(v) for k, v in (klines or {}).items()}
        self.symbols = list(symbols)
        self.rate_limit_left = rate_limit_first
        self.down_hosts = set(down_hosts)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host in self.down_hosts:
            raise httpx.ConnectError("down", request=request)
        if self.rate_limit_left > 0:
            self.rate_limit_left -= 1
            return httpx.Response(429, json={"code": -1003, "msg": "Too many requests"})
        p = request.url.params
        if request.url.path == "/api/v3/klines":
            sym = p["symbol"]
            if sym not in self.klines:
                return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
            start = int(p.get("startTime", "0"))
            end = int(p.get("endTime", str(2**62)))
            limit = int(p.get("limit", "500"))
            rows = [k for k in self.klines[sym] if start <= k[0] <= end][:limit]
            return httpx.Response(200, content=json.dumps(rows))
        if request.url.path == "/api/v3/exchangeInfo":
            if "symbol" in p:
                hit = [s for s in self.symbols if s["symbol"] == p["symbol"]]
                if not hit:
                    return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
                return httpx.Response(200, json={"symbols": hit})
            return httpx.Response(200, json={"symbols": self.symbols})
        return httpx.Response(404, json={"code": -1, "msg": "not found"})


def binance_symbol(sym: str, base: str, quote: str, status: str = "TRADING") -> dict[str, Any]:
    return {"symbol": sym, "baseAsset": base, "quoteAsset": quote, "status": status}


def make_bars(start: datetime, closes: Sequence[float], step: timedelta = timedelta(days=1),
              volume: float | None = 1000.0) -> list[Bar]:
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append(Bar(start + i * step, o, max(o, c) + 1, min(o, c) - 1, c, volume))
    return out


def daily(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


class FakeProvider:
    """Provider-Fake für Schicht 3 und 5: liefert vorgegebene Kerzen und protokolliert Abfragen."""

    def __init__(self, name: str, instruments: Mapping[str, Instrument],
                 bars: Mapping[tuple[str, Interval], Sequence[Bar]],
                 actions: Mapping[str, Sequence[CorporateAction]] | None = None,
                 on_fetch: Callable[[str], None] | None = None) -> None:
        self.name = name
        self.instruments = dict(instruments)
        self.bars = {k: list(v) for k, v in bars.items()}
        self.actions = {k: list(v) for k, v in (actions or {}).items()}
        self.on_fetch = on_fetch
        self.fetches: list[tuple[str, Interval, datetime | None, datetime | None]] = []

    def supports(self, interval: Interval) -> bool:
        return not interval.is_calendar

    def describe(self, symbol: str) -> Instrument:
        if symbol not in self.instruments:
            raise SymbolNotFound(symbol)
        return self.instruments[symbol]

    def fetch(self, symbol: str, interval: Interval, start: datetime | None = None,
              end: datetime | None = None) -> FetchResult:
        self.fetches.append((symbol, interval, start, end))
        if self.on_fetch:
            self.on_fetch(symbol)
        inst = self.describe(symbol)
        rows = [b for b in self.bars.get((symbol, interval), [])
                if (start is None or b.ts >= start) and (end is None or b.ts < end)]
        acts = [a for a in self.actions.get(symbol, [])
                if start is None or a.day >= start.date()]
        return FetchResult(inst, tuple(rows), tuple(acts))

    def search(self, text: str, limit: int = 10) -> list[Instrument]:
        t = text.upper()
        return [i for s, i in self.instruments.items() if t in s][:limit]


def split(day: date, ratio: float) -> CorporateAction:
    return CorporateAction(day, ActionKind.SPLIT, ratio)


def dividend(day: date, amount: float) -> CorporateAction:
    return CorporateAction(day, ActionKind.DIVIDEND, amount)


AAPL = Instrument("AAPL", AssetClass.STOCK, "USD", "NMS", "America/New_York", "Apple Inc.")
SAP = Instrument("SAP.DE", AssetClass.STOCK, "EUR", "GER", "Europe/Berlin", "SAP SE")
BTC = Instrument("BTCUSDT", AssetClass.CRYPTO, "USD", "BINANCE", "UTC", "BTC/USDT")
DAX = Instrument("^GDAXI", AssetClass.INDEX, "EUR", "GER", "Europe/Berlin", "DAX")
EURUSD = Instrument("EURUSD=X", AssetClass.FX, "USD", "CCY", "UTC", "EUR/USD")
