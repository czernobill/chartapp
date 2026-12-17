"""Live-Tests gegen die echten Datenquellen. Nur mit `pytest -m live` (Internet nötig)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from chartapp.domain import ActionKind, AssetClass, Interval
from chartapp.providers.binance import BinanceProvider
from chartapp.providers.yahoo import YahooProvider

pytestmark = pytest.mark.live


def test_yahoo_apple_full_daily_history_with_split() -> None:
    res = YahooProvider().fetch("AAPL", Interval.D1)
    assert res.bars[0].ts.date() <= date(1981, 1, 1)  # Börsengang Dezember 1980
    assert res.instrument.currency == "USD"
    splits = {a.day for a in res.actions if a.kind is ActionKind.SPLIT}
    assert date(2020, 8, 31) in splits


def test_yahoo_dax_index() -> None:
    res = YahooProvider().fetch("^GDAXI", Interval.D1, start=datetime(2024, 1, 1, tzinfo=UTC))
    assert res.instrument.asset_class is AssetClass.INDEX
    assert len(res.bars) > 200


def test_yahoo_five_minutes_recent_days() -> None:
    start = datetime.now(UTC) - timedelta(days=7)
    res = YahooProvider().fetch("SAP.DE", Interval.M5, start=start)
    assert res.bars
    assert res.instrument.timezone == "Europe/Berlin"


def test_yahoo_fx_rate() -> None:
    res = YahooProvider().fetch("EURUSD=X", Interval.D1, start=datetime(2025, 1, 1, tzinfo=UTC))
    assert 0.5 < res.bars[-1].close < 2


def test_yahoo_search() -> None:
    assert "AAPL" in [i.symbol for i in YahooProvider().search("Apple")]


def test_binance_btc_since_listing() -> None:
    res = BinanceProvider().fetch("BTCUSDT", Interval.D1)
    assert res.bars[0].ts.year == 2017
    assert res.instrument.currency == "USD"


def test_binance_search() -> None:
    assert "ETHUSDT" in [i.symbol for i in BinanceProvider().search("ETHUSDT")]
