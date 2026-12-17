import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import anyio
import httpx
import pytest

from chartapp.domain import AssetClass, DomainError, Interval
from chartapp.errors import ProviderError, SymbolNotFound
from chartapp.providers.binance import BinanceLive, BinanceProvider, parse_kline_message
from tests.fakes import FakeBinance, binance_symbol, kline

T0 = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp() * 1000)
STEP = 300_000
SYMBOLS = [binance_symbol("BTCUSDT", "BTC", "USDT"), binance_symbol("ETHBTC", "ETH", "BTC"),
           binance_symbol("BTCEUR", "BTC", "EUR"),
           binance_symbol("OLDUSDT", "OLD", "USDT", status="BREAK")]


def make(fake: FakeBinance, page_size: int = 1000, waits: list[float] | None = None,
         hosts: tuple[str, ...] = ("https://api.binance.com",)) -> BinanceProvider:
    client = httpx.Client(transport=httpx.MockTransport(fake))
    sink = waits if waits is not None else []
    return BinanceProvider(client=client, base_urls=hosts, page_size=page_size,
                           sleep=sink.append)


def test_klines_are_mapped_to_utc_bars() -> None:
    fake = FakeBinance({"BTCUSDT": [kline(T0, 100, 110, 95, 105, 3.5)]}, SYMBOLS)
    res = make(fake).fetch("BTCUSDT", Interval.M5)
    b = res.bars[0]
    assert b.ts == datetime(2026, 12, 1, tzinfo=UTC)
    assert (b.open, b.high, b.low, b.close, b.volume) == (100, 110, 95, 105, 3.5)
    assert res.instrument.asset_class is AssetClass.CRYPTO


def test_long_ranges_are_fetched_page_by_page_without_gaps() -> None:
    rows = [kline(T0 + i * STEP, 100, 101, 99, 100, 1) for i in range(2500)]
    fake = FakeBinance({"BTCUSDT": rows}, SYMBOLS)
    res = make(fake, page_size=1000).fetch("BTCUSDT", Interval.M5)
    assert len(res.bars) == 2500
    stamps = [b.ts for b in res.bars]
    assert all(b - a == timedelta(minutes=5) for a, b in pairwise(stamps))
    kline_calls = [r for r in fake.requests if r.url.path == "/api/v3/klines"]
    assert len(kline_calls) == 3


def test_start_and_end_are_passed_in_milliseconds() -> None:
    rows = [kline(T0 + i * STEP, 100, 101, 99, 100, 1) for i in range(10)]
    fake = FakeBinance({"BTCUSDT": rows}, SYMBOLS)
    start = datetime(2026, 12, 1, 0, 10, tzinfo=UTC)
    end = datetime(2026, 12, 1, 0, 30, tzinfo=UTC)
    res = make(fake).fetch("BTCUSDT", Interval.M5, start=start, end=end)
    assert [b.ts.minute for b in res.bars] == [10, 15, 20, 25]


def test_invalid_symbol_raises_symbol_not_found() -> None:
    with pytest.raises(SymbolNotFound):
        make(FakeBinance({}, SYMBOLS)).fetch("NOPEUSDT", Interval.D1)


def test_rate_limit_is_retried() -> None:
    waits: list[float] = []
    fake = FakeBinance({"BTCUSDT": [kline(T0, 1, 1, 1, 1, 1)]}, SYMBOLS, rate_limit_first=1)
    res = make(fake, waits=waits).fetch("BTCUSDT", Interval.M5)
    assert len(res.bars) == 1
    assert len(waits) == 1


def test_falls_back_to_second_host_when_first_is_unreachable() -> None:
    fake = FakeBinance({"BTCUSDT": [kline(T0, 1, 1, 1, 1, 1)]}, SYMBOLS,
                       down_hosts=["api.binance.com"])
    p = make(fake, hosts=("https://api.binance.com", "https://data-api.binance.vision"))
    assert len(p.fetch("BTCUSDT", Interval.M5).bars) == 1


def test_all_hosts_down_raises_provider_error() -> None:
    fake = FakeBinance({}, SYMBOLS, down_hosts=["api.binance.com"])
    with pytest.raises(ProviderError):
        make(fake).describe("BTCUSDT")


def test_unexpected_http_error_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    p = BinanceProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(ProviderError):
        p.describe("BTCUSDT")


def test_describe_maps_quote_currency() -> None:
    p = make(FakeBinance({}, SYMBOLS))
    usdt = p.describe("btcusdt")
    assert (usdt.symbol, usdt.currency, usdt.name) == ("BTCUSDT", "USD", "BTC/USDT")
    assert p.describe("BTCEUR").currency == "EUR"
    assert p.describe("ETHBTC").currency == "BTC"


def test_search_only_lists_trading_pairs_matching_text() -> None:
    p = make(FakeBinance({}, SYMBOLS))
    assert [i.symbol for i in p.search("btc")] == ["BTCUSDT", "ETHBTC", "BTCEUR"]
    assert [i.symbol for i in p.search("old")] == []
    assert len(p.search("btc", limit=1)) == 1


def test_calendar_intervals_not_supported() -> None:
    p = make(FakeBinance({}, SYMBOLS))
    with pytest.raises(DomainError):
        p.fetch("BTCUSDT", Interval.Y1)


def test_parse_kline_message() -> None:
    msg = json.dumps({"e": "kline", "s": "BTCUSDT", "k": {
        "t": T0, "o": "1", "h": "3", "l": "0.5", "c": "2", "v": "7", "x": False}})
    b = parse_kline_message(msg)
    assert b is not None
    assert (b.ts, b.close, b.volume) == (datetime(2026, 12, 1, tzinfo=UTC), 2, 7)
    assert parse_kline_message(json.dumps({"result": None, "id": 1})) is None


def test_live_stream_yields_bars_from_websocket() -> None:
    msgs = [json.dumps({"k": {"t": T0 + i * STEP, "o": "1", "h": "2", "l": "1", "c": "2",
                              "v": "1"}}) for i in range(3)] + ['{"ping": 1}']
    urls: list[str] = []

    @asynccontextmanager
    async def fake_connect(url: str) -> AsyncIterator[AsyncIterator[str]]:
        urls.append(url)

        async def gen() -> AsyncIterator[str]:
            for m in msgs:
                yield m

        yield gen()

    async def collect() -> list[datetime]:
        live = BinanceLive(connect=fake_connect)
        return [b.ts async for b in live.stream("BTCUSDT", Interval.M5)]

    stamps = anyio.run(collect)
    assert len(stamps) == 3
    assert urls == ["wss://stream.binance.com:9443/ws/btcusdt@kline_5m"]
