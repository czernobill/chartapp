from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from chartapp.api import create_app
from chartapp.domain import Bar, Interval
from chartapp.providers.router import ProviderRegistry
from chartapp.service import ChartService
from chartapp.storage import Repository
from tests.fakes import AAPL, BTC, DAX, EURUSD, SAP, FakeProvider, daily, make_bars

NOW = datetime(2026, 12, 17, 21, 0, tzinfo=UTC)


class FakeLive:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Interval]] = []

    async def stream(self, symbol: str, interval: Interval) -> AsyncIterator[Bar]:
        self.calls.append((symbol, interval))
        for b in make_bars(datetime(2026, 12, 17, 12, 0, tzinfo=UTC), [1, 2],
                           step=timedelta(minutes=5)):
            yield b


@pytest.fixture
def setup() -> Iterator[tuple[TestClient, Repository, FakeLive]]:
    yahoo = FakeProvider(
        "yahoo", {"AAPL": AAPL, "SAP.DE": SAP, "^GDAXI": DAX, "EURUSD=X": EURUSD},
        {("AAPL", Interval.D1): make_bars(daily(2024, 1, 1), [100.0 + i for i in range(40)]),
         ("SAP.DE", Interval.D1): make_bars(daily(2024, 1, 1), [50.0 + i for i in range(40)]),
         ("^GDAXI", Interval.D1): make_bars(daily(2024, 1, 1), [16000.0] * 5, volume=None),
         ("EURUSD=X", Interval.D1): [Bar(daily(2024, 1, 1), 2, 2, 2, 2, None)]})
    binance = FakeProvider("binance", {"BTCUSDT": BTC},
                           {("BTCUSDT", Interval.D1): make_bars(daily(2024, 1, 1), [10.0] * 10)})
    repo = Repository(":memory:")
    svc = ChartService(repo, ProviderRegistry({"yahoo": yahoo, "binance": binance}),
                       now=lambda: NOW)
    live = FakeLive()
    with TestClient(create_app(svc, live=live)) as client:
        yield client, repo, live


def test_health(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    assert client.get("/api/health").json() == {"status": "ok"}


def test_bars_returns_unix_seconds_and_prices(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    body = client.get("/api/bars", params={"symbol": "aapl", "interval": "1d"}).json()
    assert body["symbol"] == "AAPL"
    assert body["currency"] == "USD"
    first = body["bars"][0]
    assert first["time"] == int(daily(2024, 1, 1).timestamp())
    assert first["close"] == 100
    assert len(body["bars"]) == 40


def test_bars_range_and_limit_for_scroll_back(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    to = int(daily(2024, 1, 21).timestamp())
    body = client.get("/api/bars", params={"symbol": "AAPL", "interval": "1d", "to": to,
                                           "limit": 5}).json()
    assert [b["close"] for b in body["bars"]] == [115, 116, 117, 118, 119]
    frm = int(daily(2024, 2, 5).timestamp())
    body = client.get("/api/bars", params={"symbol": "AAPL", "interval": "1d", "from": frm}).json()
    assert body["bars"][0]["time"] == frm


def test_bars_options_currency_and_dividends(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    body = client.get("/api/bars", params={"symbol": "AAPL", "interval": "1d",
                                           "currency": "EUR", "adjust": "split_div"}).json()
    assert body["currency"] == "EUR"
    assert body["bars"][0]["close"] == 50


def test_index_volume_is_null(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    body = client.get("/api/bars", params={"symbol": "^GDAXI", "interval": "1w"}).json()
    assert body["bars"][0]["volume"] is None


def test_invalid_input_gives_422(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    assert client.get("/api/bars", params={"symbol": "AAPL", "interval": "2d"}).status_code == 422
    assert client.get("/api/bars", params={"symbol": "AAPL", "interval": "1d",
                                           "currency": "CHF"}).status_code == 422
    assert client.get("/api/bars", params={"symbol": "A A", "interval": "1d"}).status_code == 422


def test_unknown_symbol_gives_404(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    r = client.get("/api/bars", params={"symbol": "NOPE", "interval": "1d"})
    assert r.status_code == 404
    assert "NOPE" in r.json()["detail"]


def test_indicators(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    body = client.get("/api/indicators", params={"symbol": "AAPL", "interval": "1d",
                                                 "name": "sma", "params": '{"period": 3}'}).json()
    assert body["name"] == "sma"
    assert len(body["time"]) == 40
    assert body["lines"]["sma"][:3] == [None, None, 101]
    bad = client.get("/api/indicators", params={"symbol": "AAPL", "interval": "1d",
                                                "name": "nope"})
    assert bad.status_code == 422
    bad_json = client.get("/api/indicators", params={"symbol": "AAPL", "interval": "1d",
                                                     "name": "sma", "params": "{"})
    assert bad_json.status_code == 422


def test_overlay(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    body = client.get("/api/overlay", params={"symbols": "AAPL,SAP.DE", "interval": "1d"}).json()
    assert [line["symbol"] for line in body["lines"]] == ["AAPL", "SAP.DE"]
    assert body["mixed_currencies"] is True
    assert body["lines"][0]["points"][0]["value"] == 0


def test_search_and_instrument(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    hits = client.get("/api/instruments/search", params={"q": "BTC"}).json()
    assert hits[0] == {"symbol": "BTCUSDT", "name": "BTC/USDT", "asset_class": "crypto",
                       "currency": "USD", "exchange": "BINANCE", "source": "binance"}
    inst = client.get("/api/instruments/AAPL").json()
    assert inst["name"] == "Apple Inc."
    assert client.get("/api/instruments/NOPE").status_code == 404


def test_watchlist_round_trip(setup) -> None:  # type: ignore[no-untyped-def]
    client, repo, _ = setup
    assert client.get("/api/watchlist").json() == []
    assert client.post("/api/watchlist", json={"symbol": "aapl"}).status_code == 200
    client.post("/api/watchlist", json={"symbol": "BTCUSDT"})
    items = client.get("/api/watchlist").json()
    assert [i["symbol"] for i in items] == ["AAPL", "BTCUSDT"]
    assert items[1]["source"] == "binance"
    client.put("/api/watchlist", json={"symbols": ["BTCUSDT", "AAPL"]})
    assert repo.watchlist() == ["BTCUSDT", "AAPL"]
    client.delete("/api/watchlist/AAPL")
    assert repo.watchlist() == ["BTCUSDT"]
    assert client.post("/api/watchlist", json={"symbol": "NOPE"}).status_code == 404


def test_refresh_and_collect(setup) -> None:  # type: ignore[no-untyped-def]
    client, repo, _ = setup
    client.post("/api/watchlist", json={"symbol": "AAPL"})
    r = client.post("/api/refresh", params={"symbol": "AAPL"}).json()
    assert r["fetched"]["AAPL"] == 40
    c = client.post("/api/collect").json()
    assert "AAPL" in c["fetched"]
    assert len(repo.get_bars("AAPL")) == 40


def test_live_websocket_streams_crypto_bars(setup) -> None:  # type: ignore[no-untyped-def]
    client, _, live = setup
    with client.websocket_connect("/api/live/BTCUSDT?interval=5m") as ws:
        first = ws.receive_json()
        second = ws.receive_json()
    assert first["close"] == 1
    assert second["time"] - first["time"] == 300
    assert live.calls == [("BTCUSDT", Interval.M5)]


def test_live_websocket_rejects_stocks(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    with pytest.raises(WebSocketDisconnect) as exc, \
            client.websocket_connect("/api/live/AAPL?interval=5m") as ws:
        ws.receive_json()
    assert exc.value.code == 4400


def test_cors_allows_the_vite_dev_server(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_openapi_lists_all_endpoints(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    paths = set(client.get("/openapi.json").json()["paths"])
    assert paths == {"/api/health", "/api/bars", "/api/indicators", "/api/overlay",
                     "/api/instruments/search", "/api/instruments/{symbol}", "/api/watchlist",
                     "/api/watchlist/{symbol}", "/api/refresh", "/api/collect",
                     "/api/storage/{key}", "/api/trades", "/api/trades/{trade_id}"}


def test_storage_keeps_frontend_values(setup) -> None:  # type: ignore[no-untyped-def]
    client, repo, _ = setup
    assert client.get("/api/storage/oc_drawings_AAPL").json() == {"value": None}
    r = client.put("/api/storage/oc_drawings_AAPL", json={"value": '[{"id": "x"}]'})
    assert r.status_code == 200
    assert client.get("/api/storage/oc_drawings_AAPL").json() == {"value": '[{"id": "x"}]'}
    assert repo.get_value("oc_drawings_AAPL") == '[{"id": "x"}]'
    client.delete("/api/storage/oc_drawings_AAPL")
    assert client.get("/api/storage/oc_drawings_AAPL").json() == {"value": None}


def test_storage_rejects_odd_keys(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    assert client.get("/api/storage/" + "x" * 300).status_code == 422
    assert client.put("/api/storage/a%20b", json={"value": "1"}).status_code == 422


def test_bars_before_1970(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    r = client.get("/api/bars", params={"symbol": "AAPL", "interval": "1d", "from": -10**9})
    assert r.status_code == 200


def test_trades_endpoints(setup) -> None:  # type: ignore[no-untyped-def]
    client, *_ = setup
    r = client.post("/api/trades", json={"symbol": "aapl", "day": "2024-01-03", "side": "buy",
                                         "quantity": 2, "price": 101.5, "currency": "USD"})
    assert r.status_code == 200
    tid = r.json()["id"]
    body = client.get("/api/trades", params={"symbol": "AAPL"}).json()
    assert body == [{"id": tid, "symbol": "AAPL", "day": "2024-01-03", "side": "buy",
                     "quantity": 2.0, "price": 101.5, "currency": "USD", "fees": 0.0,
                     "time": int(daily(2024, 1, 3).timestamp())}]
    bad = client.post("/api/trades", json={"symbol": "AAPL", "day": "2024-01-03", "side": "x",
                                           "quantity": 2, "price": 1, "currency": "USD"})
    assert bad.status_code == 422
    client.delete(f"/api/trades/{tid}")
    assert client.get("/api/trades", params={"symbol": "AAPL"}).json() == []
