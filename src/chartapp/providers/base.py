"""Gemeinsame Schnittstelle aller Datenquellen und kleine Hilfen."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from chartapp.domain import Bar, CorporateAction, Instrument, Interval
from chartapp.errors import RateLimited


@dataclass(frozen=True, slots=True)
class FetchResult:
    instrument: Instrument
    bars: tuple[Bar, ...]
    actions: tuple[CorporateAction, ...] = ()
    clipped_start: datetime | None = None
    """Gesetzt, wenn der Anfang wegen eines Anbieter-Limits nach hinten verschoben wurde."""
    split_adjusted: bool = True
    """True, wenn die Kurse schon split-bereinigt kommen (Yahoo; Krypto kennt keine Splits)."""


class MarketDataProvider(Protocol):
    def supports(self, interval: Interval) -> bool: ...

    def describe(self, symbol: str) -> Instrument: ...

    def fetch(self, symbol: str, interval: Interval, start: datetime | None = None,
              end: datetime | None = None) -> FetchResult:
        """Kerzen im Bereich [start, end). start=None heißt: so weit zurück wie möglich."""
        ...

    def search(self, text: str, limit: int = 10) -> list[Instrument]: ...


def with_retry[T](fn: Callable[[], T], attempts: int = 4, base_delay: float = 2.0,
               sleep: Callable[[float], None] = time.sleep) -> T:
    """Wiederholt bei Drosselung mit wachsender Wartezeit; andere Fehler gehen sofort durch."""
    for attempt in range(attempts):
        try:
            return fn()
        except RateLimited:
            if attempt == attempts - 1:
                raise
            sleep(base_delay * 2**attempt)
    raise AssertionError("unreachable")  # pragma: no cover


def sanitize_bar(ts: datetime, o: float, h: float, lo: float, c: float,
                 v: float | None) -> Bar | None:
    """Repariert kleine Datenfehler der Anbieter, statt die Kerze zu verwerfen.

    Fehlende Preise -> None (Zeile wird übersprungen); High/Low werden auf die Extremwerte
    gezogen; ungültiges Volumen wird zu None.
    """
    if any(not math.isfinite(x) for x in (o, h, lo, c)):
        return None
    hi = max(o, h, lo, c)
    low = min(o, h, lo, c)
    vol = v if v is not None and math.isfinite(v) and v >= 0 else None
    return Bar(ts, o, hi, low, c, vol)
