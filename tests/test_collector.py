from datetime import UTC, datetime

import pytest

from chartapp.collector import Collector
from chartapp.domain import Interval
from chartapp.providers.router import ProviderRegistry
from chartapp.storage import Repository
from tests.fakes import AAPL, BTC, EURUSD, SAP, FakeProvider, daily, dividend, make_bars

NOW = datetime(2024, 1, 10, 23, 0, tzinfo=UTC)


class Boom(Exception):
    pass


def setup(on_fetch=None) -> tuple[Repository, FakeProvider, FakeProvider]:  # type: ignore[no-untyped-def]
    yahoo = FakeProvider(
        "yahoo", {"AAPL": AAPL, "SAP.DE": SAP, "EURUSD=X": EURUSD},
        {("AAPL", Interval.D1): make_bars(daily(2024, 1, 2), [10, 11, 12]),
         ("SAP.DE", Interval.D1): make_bars(daily(2024, 1, 2), [100, 101, 102]),
         ("EURUSD=X", Interval.D1): make_bars(daily(2024, 1, 2), [1.1, 1.09, 1.095])},
        actions={"AAPL": [dividend(daily(2024, 1, 3).date(), 0.24)]}, on_fetch=on_fetch)
    binance = FakeProvider("binance", {"BTCUSDT": BTC},
                           {("BTCUSDT", Interval.D1): make_bars(daily(2024, 1, 1), [40_000] * 5)})
    repo = Repository(":memory:")
    repo.set_watchlist(["AAPL", "SAP.DE", "BTCUSDT"])
    return repo, yahoo, binance


def collector(repo: Repository, yahoo: FakeProvider, binance: FakeProvider) -> Collector:
    return Collector(repo, ProviderRegistry({"yahoo": yahoo, "binance": binance}))


def test_collects_full_history_for_every_watchlist_symbol() -> None:
    repo, yahoo, binance = setup()
    report = collector(repo, yahoo, binance).collect()
    assert len(repo.get_bars("AAPL")) == 3
    assert len(repo.get_bars("BTCUSDT")) == 5
    assert repo.get_actions("AAPL")
    assert report.errors == {}
    assert all(f[2] is None for f in yahoo.fetches)


def test_also_collects_exchange_rates_for_foreign_currencies() -> None:
    repo, yahoo, binance = setup()
    collector(repo, yahoo, binance).collect()
    # AAPL (USD) und BTCUSDT (als USD) brauchen EUR/USD; SAP.DE ist schon in Euro.
    assert [f[0] for f in yahoo.fetches].count("EURUSD=X") == 1
    assert len(repo.get_bars("EURUSD=X")) == 3
    assert "EURUSD=X" not in repo.watchlist()


def test_second_run_only_asks_for_what_is_missing() -> None:
    repo, yahoo, binance = setup()
    c = collector(repo, yahoo, binance)
    c.collect()
    yahoo.fetches.clear()
    c.collect()
    aapl = [f for f in yahoo.fetches if f[0] == "AAPL"]
    assert aapl[0][2] == daily(2024, 1, 4)
    assert len(repo.get_bars("AAPL")) == 3


def test_errors_of_one_symbol_do_not_stop_the_others() -> None:
    repo, yahoo, binance = setup()
    repo.add_to_watchlist("NOPE")
    report = collector(repo, yahoo, binance).collect()
    assert "NOPE" in report.errors
    assert len(repo.get_bars("SAP.DE")) == 3


def test_interrupted_run_keeps_finished_symbols_and_next_run_completes() -> None:
    calls = {"n": 0}

    def explode_on_second(symbol: str) -> None:
        calls["n"] += 1
        if symbol == "SAP.DE" and calls["n"] < 3:
            raise Boom("Stromausfall")

    repo, yahoo, binance = setup(on_fetch=explode_on_second)
    c = collector(repo, yahoo, binance)
    with pytest.raises(Boom):
        c.collect()
    assert len(repo.get_bars("AAPL")) == 3
    assert repo.get_bars("SAP.DE") == []
    c.collect()
    assert len(repo.get_bars("SAP.DE")) == 3


def test_collect_single_symbol() -> None:
    repo, yahoo, binance = setup()
    report = collector(repo, yahoo, binance).collect(["BTCUSDT"])
    assert report.fetched == {"BTCUSDT": 5, "EURUSD=X": 3}  # Wechselkurs gleich mit
    assert repo.get_bars("AAPL") == []
    assert repo.source_of("BTCUSDT") == "binance"
