"""Binance: Krypto-Kurse über die öffentliche REST- und WebSocket-Schnittstelle (ohne Schlüssel)."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any, cast

import httpx

from chartapp.domain import AssetClass, Bar, DomainError, Instrument, Interval, normalize_symbol
from chartapp.errors import ProviderError, RateLimited, SymbolNotFound
from chartapp.providers.base import FetchResult, sanitize_bar, with_retry

INTERVAL_CODES = {Interval.M5: "5m", Interval.M15: "15m", Interval.H1: "1h", Interval.D1: "1d"}

# Stablecoins werden für die Euro-Umrechnung als US-Dollar behandelt (Näherung).
USD_LIKE = {"USDT", "USDC", "FDUSD", "BUSD", "TUSD", "USDP"}

DEFAULT_HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")


def _ms(ts: datetime) -> int:
    return int(ts.timestamp() * 1000)


def _from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


class BinanceProvider:
    def __init__(self, client: httpx.Client | None = None,
                 base_urls: Sequence[str] = DEFAULT_HOSTS, page_size: int = 1000,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = client if client is not None else httpx.Client(timeout=20)
        self._hosts = tuple(base_urls)
        self._page = page_size
        self._sleep = sleep
        self._all_symbols: list[dict[str, Any]] | None = None
        self._described: dict[str, Instrument] = {}

    def supports(self, interval: Interval) -> bool:
        return interval in INTERVAL_CODES

    def _get_once(self, path: str, params: dict[str, Any]) -> Any:
        last: Exception | None = None
        for host in self._hosts:
            try:
                resp = self._client.get(host + path, params=params)
            except httpx.TransportError as exc:
                last = exc
                continue
            if resp.status_code in (418, 429):
                raise RateLimited(f"Binance drosselt ({resp.status_code})")
            if resp.status_code == 400:
                body = _json_or_empty(resp)
                if body.get("code") == -1121:
                    raise SymbolNotFound(str(params.get("symbol", "")))
                raise ProviderError(f"Binance: {body.get('msg', resp.text)}")
            if resp.status_code != 200:
                raise ProviderError(f"Binance antwortet {resp.status_code}")
            return resp.json()
        raise ProviderError(f"Binance nicht erreichbar: {last}")

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        return with_retry(lambda: self._get_once(path, params), sleep=self._sleep)

    def describe(self, symbol: str) -> Instrument:
        sym = normalize_symbol(symbol)
        if sym not in self._described:
            info = self._get("/api/v3/exchangeInfo", {"symbol": sym})
            self._described[sym] = _instrument(info["symbols"][0])
        return self._described[sym]

    def fetch(self, symbol: str, interval: Interval, start: datetime | None = None,
              end: datetime | None = None) -> FetchResult:
        if not self.supports(interval):
            raise DomainError(f"Binance liefert {interval.value} nicht direkt")
        inst = self.describe(symbol)
        params: dict[str, Any] = {"symbol": inst.symbol, "interval": INTERVAL_CODES[interval],
                                  "limit": self._page,
                                  "startTime": _ms(start) if start else 0}
        if end is not None:
            params["endTime"] = _ms(end) - 1
        bars: list[Bar] = []
        for _ in range(100_000):
            rows = self._get("/api/v3/klines", dict(params))
            for r in rows:
                b = sanitize_bar(_from_ms(int(r[0])), float(r[1]), float(r[2]), float(r[3]),
                                 float(r[4]), float(r[5]))
                if b is not None and (not bars or b.ts > bars[-1].ts):
                    bars.append(b)
            if len(rows) < self._page:
                break
            params["startTime"] = int(rows[-1][0]) + 1
        return FetchResult(inst, tuple(bars))

    def search(self, text: str, limit: int = 10) -> list[Instrument]:
        if self._all_symbols is None:
            self._all_symbols = list(self._get("/api/v3/exchangeInfo", {})["symbols"])
        needle = text.strip().upper()
        hits = [s for s in self._all_symbols
                if s.get("status") == "TRADING" and needle in str(s.get("symbol", ""))]
        return [_instrument(s) for s in hits[:limit]]


def _json_or_empty(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _instrument(info: dict[str, Any]) -> Instrument:
    base, quote = str(info["baseAsset"]), str(info["quoteAsset"])
    return Instrument(
        symbol=str(info["symbol"]),
        asset_class=AssetClass.CRYPTO,
        currency="USD" if quote in USD_LIKE else quote,
        exchange="BINANCE",
        timezone="UTC",
        name=f"{base}/{quote}",
    )


def parse_kline_message(raw: str) -> Bar | None:
    """Wandelt eine Nachricht des Kline-Streams in eine Kerze; andere Nachrichten -> None."""
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        data = data["data"]
    k = data.get("k") if isinstance(data, dict) else None
    if not isinstance(k, dict):
        return None
    return sanitize_bar(_from_ms(int(k["t"])), float(k["o"]), float(k["h"]), float(k["l"]),
                        float(k["c"]), float(k["v"]))


Connect = Callable[[str], AbstractAsyncContextManager[AsyncIterator[str]]]


def _default_connect(url: str) -> AbstractAsyncContextManager[AsyncIterator[str]]:
    import websockets  # pragma: no cover

    return cast(AbstractAsyncContextManager[AsyncIterator[str]],
                websockets.connect(url))  # pragma: no cover


class BinanceLive:
    """Echtzeit-Kerzen über den Binance-WebSocket."""

    def __init__(self, connect: Connect = _default_connect,
                 base: str = "wss://stream.binance.com:9443") -> None:
        self._connect = connect
        self._base = base

    async def stream(self, symbol: str, interval: Interval) -> AsyncIterator[Bar]:
        if interval not in INTERVAL_CODES:
            raise DomainError(f"Kein Live-Stream für {interval.value}")
        url = f"{self._base}/ws/{normalize_symbol(symbol).lower()}@kline_{INTERVAL_CODES[interval]}"
        async with self._connect(url) as ws:
            async for msg in ws:
                bar = parse_kline_message(msg)
                if bar is not None:
                    yield bar
