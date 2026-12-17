"""Vertragstests: jeder Provider muss dieselben Zusagen einhalten."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import pytest

from chartapp.domain import Interval
from chartapp.errors import SymbolNotFound
from chartapp.providers.base import MarketDataProvider
from chartapp.providers.binance import BinanceProvider
from chartapp.providers.yahoo import YahooProvider
from tests.fakes import FakeBinance, FakeYahooClient, binance_symbol, kline, yf_frame


@dataclass
class Case:
    provider: MarketDataProvider
    good: str
    interval: Interval


def yahoo_case() -> Case:
    frame = yf_frame([("2024-01-03", 1, 2, 0.5, 1.5, 10), ("2024-01-02", 1, 2, 0.5, 1.2, 10)],
                     tz="America/New_York")
    frame = frame.sort_index()
    meta = {"AAPL": {"instrumentType": "EQUITY", "currency": "USD",
                     "exchangeTimezoneName": "America/New_York"}}
    client = FakeYahooClient({("AAPL", "1d"): frame}, meta,
                             quotes=[{"symbol": "AAPL", "quoteType": "EQUITY"}])
    p = YahooProvider(client=client, now=lambda: datetime(2026, 12, 17, tzinfo=UTC),
                      sleep=lambda _: None)
    return Case(p, "AAPL", Interval.D1)


def binance_case() -> Case:
    t0 = int(datetime(2024, 1, 2, tzinfo=UTC).timestamp() * 1000)
    fake = FakeBinance({"BTCUSDT": [kline(t0, 1, 2, 0.5, 1.5, 3, 86_400_000),
                                    kline(t0 + 86_400_000, 1, 2, 0.5, 1.2, 3, 86_400_000)]},
                       [binance_symbol("BTCUSDT", "BTC", "USDT")])
    p = BinanceProvider(client=httpx.Client(transport=httpx.MockTransport(fake)),
                        sleep=lambda _: None)
    return Case(p, "BTCUSDT", Interval.D1)


CASES: dict[str, Callable[[], Case]] = {"yahoo": yahoo_case, "binance": binance_case}


@pytest.fixture(params=sorted(CASES))
def case(request: pytest.FixtureRequest) -> Case:
    return CASES[request.param]()


def test_fetch_returns_sorted_utc_bars(case: Case) -> None:
    res = case.provider.fetch(case.good, case.interval)
    stamps = [b.ts for b in res.bars]
    assert stamps == sorted(stamps)
    assert len(set(stamps)) == len(stamps)
    assert all(ts.tzinfo is UTC for ts in stamps)
    assert res.instrument.symbol == case.good


def test_unknown_symbol_raises(case: Case) -> None:
    with pytest.raises(SymbolNotFound):
        case.provider.fetch("ZZZZZZ", case.interval)


def test_describe_matches_symbol(case: Case) -> None:
    assert case.provider.describe(case.good.lower()).symbol == case.good


def test_search_finds_known_symbol(case: Case) -> None:
    assert case.good in [i.symbol for i in case.provider.search(case.good[:3])]


def test_all_fixed_intervals_supported_and_calendar_not(case: Case) -> None:
    for iv in Interval:
        assert case.provider.supports(iv) is (not iv.is_calendar)
