from datetime import UTC, date, datetime, timedelta

import pytest

from chartapp.domain import ActionKind, AssetClass, DomainError, Interval
from chartapp.errors import SymbolNotFound
from chartapp.providers.yahoo import YahooProvider
from tests.fakes import FakeYahooClient, yf_frame

NOW = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)

META = {
    "SAP.DE": {"instrumentType": "EQUITY", "currency": "EUR", "exchangeName": "GER",
               "exchangeTimezoneName": "Europe/Berlin", "longName": "SAP SE"},
    "AAPL": {"instrumentType": "EQUITY", "currency": "USD", "exchangeName": "NMS",
             "exchangeTimezoneName": "America/New_York", "longName": "Apple Inc."},
    "^GDAXI": {"instrumentType": "INDEX", "currency": "EUR", "exchangeName": "GER",
               "exchangeTimezoneName": "Europe/Berlin", "shortName": "DAX P"},
}


def provider(client: FakeYahooClient, waits: list[float] | None = None) -> YahooProvider:
    sink = waits if waits is not None else []
    return YahooProvider(client=client, now=lambda: NOW, sleep=sink.append)


def test_daily_bars_from_xetra_land_on_the_trading_date_in_utc() -> None:
    frame = yf_frame([("2024-01-02", 100, 105, 99, 104, 1000),
                      ("2024-01-03", 104, 106, 101, 102, 1200)], tz="Europe/Berlin")
    res = provider(FakeYahooClient({("SAP.DE", "1d"): frame}, META)).fetch("SAP.DE", Interval.D1)
    assert [b.ts for b in res.bars] == [datetime(2024, 1, 2, tzinfo=UTC),
                                        datetime(2024, 1, 3, tzinfo=UTC)]
    assert res.bars[1].close == 102
    assert res.bars[0].volume == 1000
    assert res.instrument.currency == "EUR"


def test_intraday_nyse_timestamps_are_converted_to_utc() -> None:
    frame = yf_frame([("2026-12-16 09:30", 10, 11, 9, 10.5, 50)], tz="America/New_York")
    client = FakeYahooClient({("AAPL", "5m"): frame}, META)
    res = provider(client).fetch("AAPL", Interval.M5, start=NOW - timedelta(days=2))
    assert res.bars[0].ts == datetime(2026, 12, 16, 14, 30, tzinfo=UTC)


def test_index_without_volume_reports_none() -> None:
    frame = yf_frame([("2024-01-02", 16700, 16800, 16600, 16750, 0)], tz="Europe/Berlin")
    res = provider(FakeYahooClient({("^GDAXI", "1d"): frame}, META)).fetch("^GDAXI", Interval.D1)
    assert res.instrument.asset_class is AssetClass.INDEX
    assert res.bars[0].volume is None


def test_rows_with_missing_prices_are_dropped() -> None:
    frame = yf_frame([("2024-01-02", 100, 105, 99, 104, 10),
                      ("2024-01-03", float("nan"), float("nan"), float("nan"), float("nan"), 0)],
                     tz="Europe/Berlin")
    res = provider(FakeYahooClient({("SAP.DE", "1d"): frame}, META)).fetch("SAP.DE", Interval.D1)
    assert len(res.bars) == 1


def test_inconsistent_yahoo_row_is_repaired_not_rejected() -> None:
    frame = yf_frame([("2024-01-02", 100, 103, 99, 104, 10)], tz="Europe/Berlin")
    res = provider(FakeYahooClient({("SAP.DE", "1d"): frame}, META)).fetch("SAP.DE", Interval.D1)
    assert res.bars[0].high == 104


def test_splits_and_dividends_are_returned_as_corporate_actions() -> None:
    frame = yf_frame([("2020-08-28", 500, 510, 495, 499.23, 1),
                      ("2020-08-31", 127, 131, 126, 129.04, 1)], tz="America/New_York",
                     dividends={"2020-08-28": 0.82}, splits={"2020-08-31": 4.0})
    res = provider(FakeYahooClient({("AAPL", "1d"): frame}, META)).fetch("AAPL", Interval.D1)
    kinds = {(a.day, a.kind, a.value) for a in res.actions}
    assert kinds == {(date(2020, 8, 28), ActionKind.DIVIDEND, 0.82),
                     (date(2020, 8, 31), ActionKind.SPLIT, 4.0)}


def test_unknown_symbol_raises_symbol_not_found() -> None:
    with pytest.raises(SymbolNotFound):
        provider(FakeYahooClient({}, META)).fetch("NOPE", Interval.D1)


def test_five_minute_request_older_than_60_days_is_clipped() -> None:
    client = FakeYahooClient({("AAPL", "5m"): yf_frame([], tz="America/New_York")}, META)
    old = NOW - timedelta(days=200)
    with pytest.raises(SymbolNotFound):  # leer, aber die Abfrage muss gekürzt worden sein
        provider(client).fetch("AAPL", Interval.M5, start=old)
    sent_start = client.calls[0][2]
    assert sent_start is not None
    assert sent_start >= NOW - timedelta(days=60)


def test_clipping_is_reported_in_the_result() -> None:
    frame = yf_frame([("2026-12-16 09:30", 10, 11, 9, 10.5, 50)], tz="America/New_York")
    client = FakeYahooClient({("AAPL", "1h"): frame}, META)
    res = provider(client).fetch("AAPL", Interval.H1, start=None)
    assert res.clipped_start is not None
    assert res.clipped_start >= NOW - timedelta(days=730)


def test_daily_without_start_asks_for_full_history() -> None:
    frame = yf_frame([("1980-12-12", 0.13, 0.13, 0.12, 0.13, 1)], tz="America/New_York")
    client = FakeYahooClient({("AAPL", "1d"): frame}, META)
    res = provider(client).fetch("AAPL", Interval.D1)
    assert client.calls[0][2] is None
    assert res.clipped_start is None


def test_calendar_intervals_are_not_fetched_directly() -> None:
    p = provider(FakeYahooClient({}, META))
    assert not p.supports(Interval.W1)
    with pytest.raises(DomainError):
        p.fetch("AAPL", Interval.W1)


def test_rate_limit_is_retried_with_wait() -> None:
    frame = yf_frame([("2024-01-02", 100, 105, 99, 104, 10)], tz="Europe/Berlin")
    waits: list[float] = []
    client = FakeYahooClient({("SAP.DE", "1d"): frame}, META, failures_before_success=1)
    res = provider(client, waits).fetch("SAP.DE", Interval.D1)
    assert len(res.bars) == 1
    assert len(waits) == 1


def test_describe_maps_metadata() -> None:
    inst = provider(FakeYahooClient({}, META)).describe("aapl")
    assert inst.symbol == "AAPL"
    assert inst.asset_class is AssetClass.STOCK
    assert inst.currency == "USD"
    assert inst.timezone == "America/New_York"
    assert inst.name == "Apple Inc."


def test_describe_unknown_symbol() -> None:
    with pytest.raises(SymbolNotFound):
        provider(FakeYahooClient({}, META)).describe("NOPE")


def test_search_maps_quote_types_and_skips_broken_entries() -> None:
    quotes = [
        {"symbol": "AAPL", "quoteType": "EQUITY", "shortname": "Apple Inc.", "exchange": "NMS"},
        {"symbol": "^GSPC", "quoteType": "INDEX", "shortname": "S&P 500", "exchange": "SNP"},
        {"symbol": "SPY", "quoteType": "ETF", "longname": "SPDR S&P 500", "exchange": "PCX"},
        {"quoteType": "EQUITY"},
        {"symbol": "BTC-USD", "quoteType": "CRYPTOCURRENCY", "shortname": "Bitcoin"},
    ]
    hits = provider(FakeYahooClient(quotes=quotes)).search("a", limit=10)
    assert [(h.symbol, h.asset_class) for h in hits] == [
        ("AAPL", AssetClass.STOCK), ("^GSPC", AssetClass.INDEX), ("SPY", AssetClass.ETF),
        ("BTC-USD", AssetClass.CRYPTO)]
    assert hits[2].name == "SPDR S&P 500"
