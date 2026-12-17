import pytest

from chartapp.errors import ChartAppError
from chartapp.providers.router import ProviderRegistry, guess_source
from tests.fakes import AAPL, BTC, FakeProvider


@pytest.mark.parametrize(("symbol", "source"), [
    ("BTCUSDT", "binance"), ("ETHBTC", "binance"), ("SOLEUR", "binance"),
    ("AAPL", "yahoo"), ("SAP.DE", "yahoo"), ("^GDAXI", "yahoo"), ("BTC-USD", "yahoo"),
    ("EURUSD=X", "yahoo"), ("USDT", "yahoo"),
])
def test_guess_source(symbol: str, source: str) -> None:
    assert guess_source(symbol) == source


def test_registry_returns_provider_by_name_and_searches_all() -> None:
    y = FakeProvider("yahoo", {"AAPL": AAPL}, {})
    b = FakeProvider("binance", {"BTCUSDT": BTC}, {})
    reg = ProviderRegistry({"yahoo": y, "binance": b})
    assert reg.get("binance") is b
    assert reg.for_symbol("BTCUSDT") == ("binance", b)
    assert reg.for_symbol("AAPL", known_source="yahoo") == ("yahoo", y)
    with pytest.raises(ChartAppError):
        reg.get("nope")
    hits = reg.search("A", limit=5)
    assert [(src, i.symbol) for src, i in hits] == [("yahoo", "AAPL")]


def test_registry_search_survives_one_failing_source() -> None:
    class Broken(FakeProvider):
        def search(self, text: str, limit: int = 10) -> list:  # type: ignore[type-arg]
            raise ChartAppError("down")

    reg = ProviderRegistry({"yahoo": Broken("yahoo", {}, {}),
                            "binance": FakeProvider("binance", {"BTCUSDT": BTC}, {})})
    assert [i.symbol for _, i in reg.search("BTC")] == ["BTCUSDT"]
