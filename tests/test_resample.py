from datetime import UTC, datetime, timedelta

import pytest

from chartapp.domain import Bar, DomainError, Interval
from chartapp.resample import resample
from tests.fakes import daily, make_bars


def test_daily_to_weekly_aggregates_ohlcv() -> None:
    # Mo 8.1. bis Fr 12.1.2024 und Mo 15.1.
    bars = [Bar(daily(2024, 1, 8), 10, 12, 9, 11, 100),
            Bar(daily(2024, 1, 9), 11, 15, 10, 14, 200),
            Bar(daily(2024, 1, 12), 14, 14, 7, 8, 300),
            Bar(daily(2024, 1, 15), 8, 9, 8, 9, 50)]
    weeks = resample(bars, Interval.D1, Interval.W1)
    assert len(weeks) == 2
    w = weeks[0]
    assert w.ts == daily(2024, 1, 8)
    assert (w.open, w.high, w.low, w.close, w.volume) == (10, 15, 7, 8, 600)
    assert weeks[1].close == 9


def test_week_spanning_new_year_stays_one_iso_week() -> None:
    bars = make_bars(daily(2024, 12, 30), [1, 2, 3, 4, 5])  # Mo 30.12. bis Fr 3.1.
    assert len(resample(bars, Interval.D1, Interval.W1)) == 1


def test_daily_to_monthly_and_yearly() -> None:
    bars = make_bars(daily(2023, 12, 28), [float(i) for i in range(1, 40)])
    months = resample(bars, Interval.D1, Interval.MO1)
    assert [m.ts for m in months] == [daily(2023, 12, 28), daily(2024, 1, 1), daily(2024, 2, 1)]
    years = resample(bars, Interval.D1, Interval.Y1)
    assert len(years) == 2
    # Jahreskerze 2023 endet mit dem Schluss des letzten Handelstags des Jahres
    assert years[0].close == 4
    assert years[1].open == 4  # make_bars: Open = voriger Schluss


def test_volume_stays_missing_when_all_missing() -> None:
    bars = make_bars(daily(2024, 1, 8), [1, 2], volume=None)
    assert resample(bars, Interval.D1, Interval.W1)[0].volume is None


def test_five_to_fifteen_minutes_in_exchange_time() -> None:
    # NYSE 09:30-09:55 New York = 14:30-14:55 UTC
    t0 = datetime(2026, 12, 16, 14, 30, tzinfo=UTC)
    bars = make_bars(t0, [1, 2, 3, 4, 5, 6], step=timedelta(minutes=5))
    out = resample(bars, Interval.M5, Interval.M15, tz="America/New_York")
    assert [b.ts for b in out] == [t0, t0 + timedelta(minutes=15)]
    assert out[0].close == 3
    assert out[0].volume == 3000


def test_bucket_starts_at_quarter_even_if_first_bar_is_missing() -> None:
    t = datetime(2026, 12, 16, 14, 35, tzinfo=UTC)
    out = resample(make_bars(t, [1, 2], step=timedelta(minutes=5)), Interval.M5, Interval.M15,
                   tz="America/New_York")
    assert out[0].ts == datetime(2026, 12, 16, 14, 30, tzinfo=UTC)


def test_no_candle_spans_two_trading_days() -> None:
    # Krypto rund um die Uhr: 23:55 und 00:00 UTC gehören zu verschiedenen Tagen.
    t = datetime(2026, 12, 16, 23, 50, tzinfo=UTC)
    out = resample(make_bars(t, [1, 2, 3], step=timedelta(minutes=5)), Interval.M5, Interval.M15)
    assert len(out) == 2


def test_same_interval_returns_bars_unchanged() -> None:
    bars = make_bars(daily(2024, 1, 2), [1, 2])
    assert resample(bars, Interval.D1, Interval.D1) == bars


@pytest.mark.parametrize(("src", "dst"), [(Interval.W1, Interval.D1), (Interval.D1, Interval.H1),
                                          (Interval.M15, Interval.M5), (Interval.H1, Interval.W1)])
def test_impossible_conversions_are_rejected(src: Interval, dst: Interval) -> None:
    with pytest.raises(DomainError):
        resample([], src, dst)
