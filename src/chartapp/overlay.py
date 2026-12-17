"""Überlagerung mehrerer Ticker in Prozent ab einem gemeinsamen Startpunkt."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from chartapp.domain import Series


@dataclass(frozen=True)
class OverlayLine:
    symbol: str
    currency: str
    base: float
    points: list[tuple[datetime, float]]


@dataclass(frozen=True)
class OverlayResult:
    start: datetime | None
    lines: list[OverlayLine] = field(default_factory=list)
    mixed_currencies: bool = False


def build_overlay(series: Sequence[Series]) -> OverlayResult:
    """Jede Linie behält ihre eigenen Zeitpunkte: es werden keine Werte erfunden."""
    usable = [s for s in series if len(s)]
    if not usable:
        return OverlayResult(None)
    start = max(s.bars[0].ts for s in usable)
    lines: list[OverlayLine] = []
    for s in usable:
        bars = [b for b in s.bars if b.ts >= start]
        if not bars:
            continue
        base = bars[0].close
        pts = [(b.ts, (b.close / base - 1) * 100) for b in bars]
        lines.append(OverlayLine(s.instrument.symbol, s.instrument.currency, base, pts))
    currencies = {line.currency for line in lines}
    return OverlayResult(start, lines, len(currencies) > 1)
