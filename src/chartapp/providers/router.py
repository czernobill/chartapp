"""Wählt die passende Datenquelle für ein Symbol."""

from __future__ import annotations

import re
from collections.abc import Mapping

from chartapp.domain import Instrument, normalize_symbol
from chartapp.errors import ChartAppError
from chartapp.providers.base import MarketDataProvider

_BINANCE_RE = re.compile(r"[A-Z0-9]{2,12}(USDT|USDC|FDUSD|BUSD|TUSD|EUR|BTC|ETH|BNB|TRY|BRL)")


def guess_source(symbol: str) -> str:
    """Binance-Paare bestehen nur aus Buchstaben/Ziffern und enden auf eine Quote-Währung."""
    sym = normalize_symbol(symbol)
    return "binance" if _BINANCE_RE.fullmatch(sym) else "yahoo"


class ProviderRegistry:
    def __init__(self, providers: Mapping[str, MarketDataProvider]) -> None:
        self._providers = dict(providers)

    def get(self, name: str) -> MarketDataProvider:
        if name not in self._providers:
            raise ChartAppError(f"Unbekannte Datenquelle {name!r}")
        return self._providers[name]

    def for_symbol(self, symbol: str,
                   known_source: str | None = None) -> tuple[str, MarketDataProvider]:
        name = known_source or guess_source(symbol)
        return name, self.get(name)

    def search(self, text: str, limit: int = 10) -> list[tuple[str, Instrument]]:
        hits: list[tuple[str, Instrument]] = []
        for name, p in self._providers.items():
            try:
                hits.extend((name, i) for i in p.search(text, limit))
            except ChartAppError:
                continue
        return hits[: limit * len(self._providers)]
