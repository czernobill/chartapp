from datetime import UTC, date, datetime, timedelta

import pytest

from chartapp.domain import AssetClass, Bar, DomainError, Instrument, Interval
from chartapp.errors import SymbolNotFound
from chartapp.providers.router import ProviderRegistry
from chartapp.service import ChartService
from chartapp.storage import Repository
from tests.fakes import AAPL, BTC, EURUSD, SAP, FakeProvider, daily, dividend, make_bars, split

NOW = datetime(2026, 12, 17, 21, 0, tzinfo=UTC)
RAW = Instrument("RAWCO", AssetClass.STOCK, "USD")


def intraday(start: datetime, n: int) -> list[Bar]:
    return make_bars(start, [100 + i for i in range(n)], step=timedelta(minutes=5))


@pytest.fixture
def env() -> tuple[ChartService, Repository, FakeProvider, FakeProvider]:
    d16 = datetime(2026, 12, 16, 14, 30, tzinfo=UTC)
    d17 = datetime(2026, 12, 17, 14, 30, tzinfo=UTC)
    yahoo = FakeProvider(
        "yahoo", {"AAPL": AAPL, "SAP.DE": SAP, "EURUSD=X": EURUSD},
        {("AAPL", Interval.D1): make_bars(daily(2024, 1, 1), [100, 100, 98, 98, 99]),
         ("SAP.DE", Interval.D1): make_bars(daily(2024, 1, 1), [50, 51, 52, 53, 54]),
         ("EURUSD=X", Interval.D1): [Bar(daily(2024, 1, 1), 2, 2, 2, 2, None)],
         ("AAPL", Interval.M5): intraday(d16, 6) + intraday(d17, 6),
         ("AAPL", Interval.H1): make_bars(d16, [1, 2, 3], step=timedelta(hours=1))},
        actions={"AAPL": [dividend(date(2024, 1, 3), 2.0)]})
    binance = FakeProvider("binance", {"BTCUSDT": BTC},
                           {("BTCUSDT", Interval.D1): make_bars(daily(2024, 1, 1), [10] * 10)})
    repo = Repository(":memory:")
    svc = ChartService(repo, ProviderRegistry({"yahoo": yahoo, "binance": binance}),
                       now=lambda: NOW)
    return svc, repo, yahoo, binance


def test_daily_bars_of_watchlist_symbol_are_fetched_once_and_stored(env) -> None:  # type: ignore[no-untyped-def]
    svc, repo, yahoo, _ = env
    repo.add_to_watchlist("AAPL")
    s = svc.bars("AAPL", Interval.D1)
    assert len(s) == 5
    assert len(repo.get_bars("AAPL")) == 5
    svc.bars("AAPL", Interval.D1)
    assert [f[0] for f in yahoo.fetches].count("AAPL") == 1


def test_symbols_outside_watchlist_are_not_stored(env) -> None:  # type: ignore[no-untyped-def]
    svc, repo, yahoo, _ = env
    assert len(svc.bars("SAP.DE", Interval.D1)) == 5
    assert repo.get_bars("SAP.DE") == []
    svc.bars("SAP.DE", Interval.D1)
    assert [f[0] for f in yahoo.fetches].count("SAP.DE") == 1  # Sitzungs-Cache


def test_dividend_adjustment_on_request(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    split_only = svc.bars("AAPL", Interval.D1, adjust="split")
    with_div = svc.bars("AAPL", Interval.D1, adjust="split_div")
    assert split_only.closes()[0] == 100
    assert with_div.closes()[0] == pytest.approx(98)
    assert with_div.closes()[-1] == 99


def test_raw_provider_prices_are_split_adjusted() -> None:
    other = FakeProvider("yahoo", {"RAWCO": RAW},
                         {("RAWCO", Interval.D1): make_bars(daily(2024, 1, 1), [400, 100])},
                         actions={"RAWCO": [split(date(2024, 1, 2), 4.0)]})

    class RawProvider(FakeProvider):
        def fetch(self, *a, **k):  # type: ignore[no-untyped-def]
            from dataclasses import replace
            return replace(super().fetch(*a, **k), split_adjusted=False)

    raw = RawProvider("yahoo", other.instruments, other.bars, other.actions)
    svc = ChartService(Repository(":memory:"), ProviderRegistry({"yahoo": raw}), now=lambda: NOW)
    assert svc.bars("RAWCO", Interval.D1).closes() == [100, 100]


def test_weekly_monthly_yearly_are_built_from_daily(env) -> None:  # type: ignore[no-untyped-def]
    svc, _, yahoo, _ = env
    assert len(svc.bars("BTCUSDT", Interval.W1)) == 2  # 1.1.-7.1. und 8.1.-10.1.2024
    assert len(svc.bars("BTCUSDT", Interval.MO1)) == 1
    assert len(svc.bars("BTCUSDT", Interval.Y1)) == 1
    assert all(f[1] is Interval.D1 for f in yahoo.fetches)


def test_euro_conversion(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    s = svc.bars("AAPL", Interval.D1, currency="EUR")
    assert s.closes()[0] == pytest.approx(50)
    assert s.instrument.currency == "EUR"
    assert svc.bars("SAP.DE", Interval.D1, currency="EUR").closes()[0] == 50


def test_unknown_currency_option_is_rejected(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    with pytest.raises(DomainError):
        svc.bars("AAPL", Interval.D1, currency="CHF")
    with pytest.raises(DomainError):
        svc.bars("AAPL", Interval.D1, adjust="total")


def test_five_minutes_show_only_the_current_trading_day(env) -> None:  # type: ignore[no-untyped-def]
    svc, _, yahoo, _ = env
    s = svc.bars("AAPL", Interval.M5)
    assert len(s) == 6
    assert all(b.ts.date() == date(2026, 12, 17) for b in s.bars)
    m15 = svc.bars("AAPL", Interval.M15)
    assert len(m15) == 2
    assert [f[1] for f in yahoo.fetches].count(Interval.M5) == 1  # 15 min aus dem Cache gebildet


def test_intraday_cache_and_refresh(env) -> None:  # type: ignore[no-untyped-def]
    svc, _, yahoo, _ = env
    svc.bars("AAPL", Interval.H1)
    svc.bars("AAPL", Interval.H1)
    assert [f[1] for f in yahoo.fetches].count(Interval.H1) == 1
    svc.refresh("AAPL")
    svc.bars("AAPL", Interval.H1)
    assert [f[1] for f in yahoo.fetches].count(Interval.H1) == 2


def test_refresh_of_watchlist_symbol_runs_collector(env) -> None:  # type: ignore[no-untyped-def]
    svc, repo, yahoo, _ = env
    repo.add_to_watchlist("AAPL")
    svc.bars("AAPL", Interval.D1)
    report = svc.refresh("AAPL")
    assert "AAPL" in report.fetched
    assert yahoo.fetches[-2][2] == daily(2024, 1, 5)  # nur ab der letzten Kerze


def test_range_filter(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    s = svc.bars("AAPL", Interval.D1, start=daily(2024, 1, 2), end=daily(2024, 1, 4))
    assert [b.ts for b in s.bars] == [daily(2024, 1, 2), daily(2024, 1, 3)]


def test_indicator_lines_align_with_bars(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    s, lines = svc.indicator("BTCUSDT", Interval.D1, "sma", {"period": 3})
    assert len(lines["sma"]) == len(s)
    assert lines["sma"][2] == pytest.approx(10)


def test_overlay_of_several_symbols(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    res = svc.overlay(["AAPL", "SAP.DE", "BTCUSDT"], Interval.D1)
    assert [line.symbol for line in res.lines] == ["AAPL", "SAP.DE", "BTCUSDT"]
    assert res.mixed_currencies
    res_eur = svc.overlay(["AAPL", "SAP.DE"], Interval.D1, currency="EUR")
    assert not res_eur.mixed_currencies


def test_unknown_symbol(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    with pytest.raises(SymbolNotFound):
        svc.bars("NOPE", Interval.D1)


def test_search_and_instrument(env) -> None:  # type: ignore[no-untyped-def]
    svc, *_ = env
    hits = svc.search("AAP")
    assert [(src, i.symbol) for src, i in hits] == [("yahoo", "AAPL")]
    assert svc.instrument("BTCUSDT") == BTC


def test_watchlist_add_validates_symbol(env) -> None:  # type: ignore[no-untyped-def]
    svc, repo, *_ = env
    svc.add_to_watchlist("btcusdt")
    assert repo.watchlist() == ["BTCUSDT"]
    with pytest.raises(SymbolNotFound):
        svc.add_to_watchlist("NOPE")
    svc.set_watchlist(["AAPL"])
    assert svc.watchlist() == ["AAPL"]
    svc.remove_from_watchlist("AAPL")
    assert svc.watchlist() == []
