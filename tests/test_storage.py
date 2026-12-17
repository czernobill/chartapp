from datetime import date
from pathlib import Path

import pytest

from chartapp.domain import ActionKind, Bar
from chartapp.providers.base import FetchResult
from chartapp.storage import Repository
from tests.fakes import AAPL, BTC, daily, dividend, make_bars, split


@pytest.fixture
def repo() -> Repository:
    return Repository(":memory:")


def test_instrument_round_trip(repo: Repository) -> None:
    repo.upsert_instrument(AAPL, source="yahoo")
    assert repo.get_instrument("AAPL") == AAPL
    assert repo.source_of("AAPL") == "yahoo"
    assert repo.get_instrument("MSFT") is None
    assert repo.source_of("MSFT") is None


def test_saving_the_same_bars_twice_creates_no_duplicates(repo: Repository) -> None:
    bars = make_bars(daily(2024, 1, 2), [10, 11, 12])
    repo.upsert_bars("AAPL", bars)
    repo.upsert_bars("AAPL", bars)
    assert repo.get_bars("AAPL") == bars


def test_upsert_replaces_corrected_bar(repo: Repository) -> None:
    bars = make_bars(daily(2024, 1, 2), [10, 11])
    repo.upsert_bars("AAPL", bars)
    fixed = Bar(bars[1].ts, 10, 13, 9, 12.5, 5)
    repo.upsert_bars("AAPL", [fixed])
    assert repo.get_bars("AAPL")[-1] == fixed


def test_get_bars_filters_range_and_keeps_missing_volume(repo: Repository) -> None:
    bars = make_bars(daily(2024, 1, 1), [1, 2, 3, 4, 5], volume=None)
    repo.upsert_bars("^GDAXI", bars)
    got = repo.get_bars("^GDAXI", start=daily(2024, 1, 2), end=daily(2024, 1, 4))
    assert [b.close for b in got] == [2, 3]
    assert got[0].volume is None


def test_last_bar_timestamp(repo: Repository) -> None:
    assert repo.last_bar_ts("AAPL") is None
    repo.upsert_bars("AAPL", make_bars(daily(2024, 1, 2), [1, 2, 3]))
    assert repo.last_bar_ts("AAPL") == daily(2024, 1, 4)


def test_actions_round_trip_without_duplicates(repo: Repository) -> None:
    acts = [split(date(2020, 8, 31), 4.0), dividend(date(2020, 8, 7), 0.82)]
    repo.upsert_actions("AAPL", acts)
    repo.upsert_actions("AAPL", acts)
    got = repo.get_actions("AAPL")
    assert [(a.day, a.kind) for a in got] == [(date(2020, 8, 7), ActionKind.DIVIDEND),
                                             (date(2020, 8, 31), ActionKind.SPLIT)]


def test_save_fetch_stores_everything_at_once(repo: Repository) -> None:
    res = FetchResult(BTC, tuple(make_bars(daily(2024, 1, 1), [1, 2])), (), None)
    repo.save_fetch("binance", res)
    assert repo.get_instrument("BTCUSDT") == BTC
    assert len(repo.get_bars("BTCUSDT")) == 2
    assert repo.is_split_adjusted("BTCUSDT")


def test_raw_prices_flag_is_kept(repo: Repository) -> None:
    res = FetchResult(AAPL, tuple(make_bars(daily(2024, 1, 1), [1])), (), None,
                      split_adjusted=False)
    repo.save_fetch("other", res)
    assert not repo.is_split_adjusted("AAPL")


def test_watchlist_keeps_order_and_ignores_duplicates(repo: Repository) -> None:
    assert repo.watchlist() == []
    repo.add_to_watchlist("aapl")
    repo.add_to_watchlist("BTCUSDT")
    repo.add_to_watchlist("AAPL")
    assert repo.watchlist() == ["AAPL", "BTCUSDT"]
    repo.set_watchlist(["SAP.DE", "AAPL"])
    assert repo.watchlist() == ["SAP.DE", "AAPL"]
    repo.remove_from_watchlist("SAP.DE")
    assert repo.watchlist() == ["AAPL"]


def test_data_survives_reopening_the_file(tmp_path: Path) -> None:
    path = tmp_path / "chart.duckdb"
    r1 = Repository(path)
    r1.upsert_bars("AAPL", make_bars(daily(2024, 1, 2), [1, 2]))
    r1.add_to_watchlist("AAPL")
    r1.close()
    r2 = Repository(path)
    assert len(r2.get_bars("AAPL")) == 2
    assert r2.watchlist() == ["AAPL"]
    r2.close()


def test_dates_before_1970_round_trip(repo: Repository) -> None:
    # S&P 500 reicht bis 1927 zurück; unter Windows scheitert datetime.fromtimestamp
    # an negativen Zeitstempeln, daher darf der Speicher es nicht benutzen.
    bars = make_bars(daily(1927, 12, 30), [17.66, 17.76])
    repo.upsert_bars("^GSPC", bars)
    assert repo.get_bars("^GSPC") == bars
    assert repo.last_bar_ts("^GSPC") == daily(1927, 12, 31)


def test_storage_never_uses_fromtimestamp() -> None:
    import inspect

    import chartapp.api
    import chartapp.storage

    for mod in (chartapp.storage, chartapp.api):
        assert "fromtimestamp" not in inspect.getsource(mod)


def test_key_value_store_for_the_frontend(repo: Repository) -> None:
    assert repo.get_value("oc_drawings_AAPL") is None
    repo.set_value("oc_drawings_AAPL", '[{"id": "a"}]')
    repo.set_value("oc_drawings_AAPL", '[{"id": "b"}]')
    assert repo.get_value("oc_drawings_AAPL") == '[{"id": "b"}]'
    repo.delete_value("oc_drawings_AAPL")
    assert repo.get_value("oc_drawings_AAPL") is None
