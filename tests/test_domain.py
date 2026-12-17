from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from chartapp.domain import (
    ActionKind,
    AssetClass,
    Bar,
    CorporateAction,
    DomainError,
    Instrument,
    Interval,
    Series,
    normalize_symbol,
)

T0 = datetime(2024, 1, 2, tzinfo=UTC)


def bar(ts: datetime = T0, o: float = 10, h: float = 12, lo: float = 9, c: float = 11,
        v: float | None = 100) -> Bar:
    return Bar(ts=ts, open=o, high=h, low=lo, close=c, volume=v)


# --- Bar -------------------------------------------------------------------

def test_valid_bar_keeps_values() -> None:
    b = bar()
    assert (b.open, b.high, b.low, b.close, b.volume) == (10, 12, 9, 11, 100)


@pytest.mark.parametrize(("o", "h", "lo", "c"), [
    (13, 12, 9, 11),   # high below open
    (10, 10.5, 9, 11),  # high below close
    (8, 12, 9, 11),    # low above open
    (10, 12, 11.5, 11),  # low above close
])
def test_bar_rejects_inconsistent_prices(o: float, h: float, lo: float, c: float) -> None:
    with pytest.raises(DomainError):
        bar(o=o, h=h, lo=lo, c=c)


def test_bar_rejects_negative_volume() -> None:
    with pytest.raises(DomainError):
        bar(v=-1)


def test_bar_volume_may_be_missing() -> None:
    assert bar(v=None).volume is None


def test_bar_requires_timezone_and_stores_utc() -> None:
    with pytest.raises(DomainError):
        bar(ts=datetime(2024, 1, 2))
    berlin = timezone(timedelta(hours=1))
    b = bar(ts=datetime(2024, 1, 2, 10, 0, tzinfo=berlin))
    assert b.ts == datetime(2024, 1, 2, 9, 0, tzinfo=UTC)


def test_bar_rejects_nan() -> None:
    with pytest.raises(DomainError):
        bar(c=float("nan"))


def test_bar_scaled_divides_prices_and_multiplies_volume() -> None:
    s = bar().scaled(price_factor=0.5, volume_factor=2)
    assert (s.open, s.high, s.low, s.close, s.volume) == (5, 6, 4.5, 5.5, 200)


# --- Interval --------------------------------------------------------------

def test_interval_codes_round_trip() -> None:
    for iv in Interval:
        assert Interval.parse(iv.value) is iv
    assert [iv.value for iv in Interval] == ["5m", "15m", "1h", "1d", "1w", "1mo", "1y"]


def test_interval_parse_rejects_unknown() -> None:
    with pytest.raises(DomainError):
        Interval.parse("1m")


def test_fixed_intervals_know_their_duration() -> None:
    assert Interval.M5.duration == timedelta(minutes=5)
    assert Interval.M15.duration == timedelta(minutes=15)
    assert Interval.H1.duration == timedelta(hours=1)
    assert Interval.D1.duration == timedelta(days=1)


def test_calendar_intervals_have_no_fixed_duration() -> None:
    for iv in (Interval.W1, Interval.MO1, Interval.Y1):
        assert iv.is_calendar
        with pytest.raises(DomainError):
            _ = iv.duration


def test_intraday_flag() -> None:
    assert {iv for iv in Interval if iv.is_intraday} == {Interval.M5, Interval.M15, Interval.H1}


# --- Symbols and instruments ----------------------------------------------

@pytest.mark.parametrize(("raw", "expected"), [
    ("btcusdt", "BTCUSDT"),
    ("^gdaxi", "^GDAXI"),
    ("  sap.de ", "SAP.DE"),
    ("eurusd=x", "EURUSD=X"),
])
def test_normalize_symbol(raw: str, expected: str) -> None:
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "AA PL", "A;DROP"])
def test_normalize_symbol_rejects_garbage(raw: str) -> None:
    with pytest.raises(DomainError):
        normalize_symbol(raw)


def test_instrument_normalizes_symbol_and_currency() -> None:
    i = Instrument(symbol="aapl", asset_class=AssetClass.STOCK, currency="usd")
    assert i.symbol == "AAPL"
    assert i.currency == "USD"
    assert i.timezone == "UTC"


# --- Series ----------------------------------------------------------------

def test_series_accepts_sorted_unique_bars() -> None:
    inst = Instrument("AAPL", AssetClass.STOCK, "USD")
    s = Series(inst, Interval.D1, (bar(T0), bar(T0 + timedelta(days=1))))
    assert len(s) == 2
    assert s.closes() == [11, 11]


def test_series_rejects_unsorted_bars() -> None:
    inst = Instrument("AAPL", AssetClass.STOCK, "USD")
    with pytest.raises(DomainError):
        Series(inst, Interval.D1, (bar(T0 + timedelta(days=1)), bar(T0)))


def test_series_rejects_duplicate_timestamps() -> None:
    inst = Instrument("AAPL", AssetClass.STOCK, "USD")
    with pytest.raises(DomainError):
        Series(inst, Interval.D1, (bar(T0), bar(T0)))


def test_series_empty_is_allowed() -> None:
    inst = Instrument("AAPL", AssetClass.STOCK, "USD")
    assert len(Series(inst, Interval.D1, ())) == 0


# --- Corporate actions -----------------------------------------------------

def test_split_needs_positive_ratio() -> None:
    CorporateAction(date(2020, 8, 31), ActionKind.SPLIT, 4.0)
    with pytest.raises(DomainError):
        CorporateAction(date(2020, 8, 31), ActionKind.SPLIT, 0)


def test_dividend_must_not_be_negative() -> None:
    with pytest.raises(DomainError):
        CorporateAction(date(2020, 8, 7), ActionKind.DIVIDEND, -0.1)
