"""Umrechnung in Euro mit Tages-Wechselkursen (1 EUR = rate Fremdwährung)."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence

from chartapp.domain import Bar


def convert_bars(bars: Sequence[Bar], currency: str, rates: Sequence[Bar]) -> list[Bar]:
    """Teilt Preise durch den Kurs ihres Tages; fehlt er, gilt der letzte bekannte.

    Kerzen vor dem ersten bekannten Kurs fallen weg, statt einen Kurs zu erfinden.
    """
    if currency in ("EUR", ""):
        return list(bars)
    days = [r.ts.date() for r in rates]
    out: list[Bar] = []
    for b in bars:
        i = bisect_right(days, b.ts.date()) - 1
        if i < 0:
            continue
        out.append(b.scaled(1 / rates[i].close, 1.0))
    return out
