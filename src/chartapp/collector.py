"""Sammeljob: aktualisiert die Tageskurse der Watchlist und die nötigen Wechselkurse.

Läuft täglich nach Börsenschluss (oder auf Knopfdruck für ein Symbol). Jedes Symbol wird in
einer eigenen Transaktion gespeichert, daher übersteht der Job einen Abbruch mitten im Lauf.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from chartapp.domain import Interval, normalize_symbol
from chartapp.errors import ChartAppError
from chartapp.providers.router import ProviderRegistry
from chartapp.storage import Repository

BASE_CURRENCY = "EUR"


def fx_symbol(currency: str) -> str:
    """Yahoo-Symbol für den Kurs 1 EUR in `currency`, z. B. EURUSD=X."""
    return f"{BASE_CURRENCY}{currency}=X"


@dataclass
class CollectReport:
    fetched: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


class Collector:
    def __init__(self, repo: Repository, providers: ProviderRegistry) -> None:
        self._repo = repo
        self._providers = providers

    def update_symbol(self, symbol: str, source: str | None = None) -> int:
        sym = normalize_symbol(symbol)
        name, provider = self._providers.for_symbol(sym, source or self._repo.source_of(sym))
        start = self._repo.last_bar_ts(sym)
        res = provider.fetch(sym, Interval.D1, start=start)
        return self._repo.save_fetch(name, res)

    def collect(self, symbols: Sequence[str] | None = None) -> CollectReport:
        report = CollectReport()
        targets = list(symbols) if symbols is not None else self._repo.watchlist()
        for sym in targets:
            self._run(sym, None, report)
        currencies = set()
        for sym in targets:
            inst = self._repo.get_instrument(sym)
            if inst is not None and inst.currency and inst.currency != BASE_CURRENCY:
                currencies.add(inst.currency)
        for cur in sorted(currencies):
            self._run(fx_symbol(cur), "yahoo", report)
        return report

    def _run(self, symbol: str, source: str | None, report: CollectReport) -> None:
        try:
            report.fetched[normalize_symbol(symbol)] = self.update_symbol(symbol, source)
        except ChartAppError as exc:
            report.errors[symbol] = str(exc)
