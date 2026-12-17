from datetime import UTC, datetime, timedelta

import pytest

from chartapp.domain import Bar, Interval, Series
from chartapp.fx import convert_bars
from chartapp.overlay import build_overlay
from tests.fakes import AAPL, BTC, DAX, SAP, daily, make_bars

RATES = [Bar(daily(2024, 1, 2), 1.10, 1.10, 1.10, 1.10, None),
         Bar(daily(2024, 1, 4), 1.25, 1.25, 1.25, 1.25, None)]


def test_usd_prices_are_converted_with_the_rate_of_their_day() -> None:
    bars = [Bar(daily(2024, 1, 2), 110, 121, 99, 110, 5), Bar(daily(2024, 1, 4), 125, 125, 125,
                                                              125, 5)]
    eur = convert_bars(bars, "USD", RATES)
    assert [round(b.close, 6) for b in eur] == [100, 100]
    assert eur[0].high == pytest.approx(110)
    assert eur[0].volume == 5


def test_missing_rate_uses_last_known_rate() -> None:
    bars = [Bar(daily(2024, 1, 3), 110, 110, 110, 110, None)]
    assert convert_bars(bars, "USD", RATES)[0].close == pytest.approx(100)


def test_intraday_bar_uses_rate_of_its_date() -> None:
    bars = [Bar(datetime(2024, 1, 4, 15, 0, tzinfo=UTC), 125, 125, 125, 125, None)]
    assert convert_bars(bars, "USD", RATES)[0].close == pytest.approx(100)


def test_bars_before_first_rate_are_dropped_not_invented() -> None:
    bars = [Bar(daily(2024, 1, 1), 1, 1, 1, 1, None), Bar(daily(2024, 1, 2), 110, 110, 110, 110,
                                                          None)]
    assert [b.ts for b in convert_bars(bars, "USD", RATES)] == [daily(2024, 1, 2)]


def test_euro_needs_no_conversion() -> None:
    bars = make_bars(daily(2024, 1, 2), [1, 2])
    assert convert_bars(bars, "EUR", []) == bars


# --- Overlay ---------------------------------------------------------------

def series(inst, start, closes, step=timedelta(days=1)):  # type: ignore[no-untyped-def]
    return Series(inst, Interval.D1, tuple(make_bars(start, closes, step=step)))


def test_overlay_starts_at_latest_common_start_and_shows_percent() -> None:
    dax = series(DAX, daily(2024, 1, 1), [100, 110, 121, 133.1])
    ipo = series(SAP, daily(2024, 1, 3), [50, 55])
    res = build_overlay([dax, ipo])
    assert res.start == daily(2024, 1, 3)
    assert [round(v, 6) for _, v in res.lines[0].points] == [0, 10]
    assert [round(v, 6) for _, v in res.lines[1].points] == [0, 10]


def test_overlay_keeps_each_series_own_timestamps() -> None:
    btc = series(BTC, daily(2024, 1, 5), [100, 101, 102, 103])  # Fr-Mo inkl. Wochenende
    aapl = Series(AAPL, Interval.D1, (make_bars(daily(2024, 1, 5), [10])[0],
                                      make_bars(daily(2024, 1, 8), [11])[0]))
    res = build_overlay([aapl, btc])
    assert len(res.lines[0].points) == 2
    assert len(res.lines[1].points) == 4


def test_overlay_marks_mixed_currencies() -> None:
    a = series(AAPL, daily(2024, 1, 2), [1, 2])
    s = series(SAP, daily(2024, 1, 2), [1, 2])
    res = build_overlay([a, s])
    assert res.mixed_currencies
    assert [line.currency for line in res.lines] == ["USD", "EUR"]
    assert not build_overlay([s]).mixed_currencies


def test_overlay_of_nothing_is_empty() -> None:
    res = build_overlay([])
    assert res.lines == []
    assert res.start is None


def test_overlay_skips_empty_series() -> None:
    a = series(AAPL, daily(2024, 1, 2), [1, 2])
    empty = Series(SAP, Interval.D1, ())
    res = build_overlay([a, empty])
    assert [line.symbol for line in res.lines] == ["AAPL"]
