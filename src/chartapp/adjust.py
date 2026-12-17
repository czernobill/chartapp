"""Bereinigung von Kursreihen um Splits und Dividenden.

Beide Funktionen ändern nur Kerzen vor dem jeweiligen Ex-Tag; die jüngsten Kurse bleiben gleich.
"""

from __future__ import annotations

from collections.abc import Sequence

from chartapp.domain import ActionKind, Bar, CorporateAction


def split_adjust(bars: Sequence[Bar], actions: Sequence[CorporateAction]) -> list[Bar]:
    """Teilt Preise vor einem Split durch das Verhältnis, Volumen wird damit multipliziert."""
    splits = sorted((a for a in actions if a.kind is ActionKind.SPLIT), key=lambda a: a.day)
    if not splits:
        return list(bars)
    out: list[Bar] = []
    for b in bars:
        factor = 1.0
        for s in splits:
            if b.ts.date() < s.day:
                factor *= s.value
        out.append(b if factor == 1.0 else b.scaled(1 / factor, factor))
    return out


def dividend_adjust(bars: Sequence[Bar], actions: Sequence[CorporateAction]) -> list[Bar]:
    """Rechnet Dividenden in ältere Kurse ein (Verfahren wie Yahoos "Adj Close").

    Für jede Dividende D am Ex-Tag gilt für alle älteren Kerzen der Faktor 1 - D / P,
    wobei P der letzte Schlusskurs vor dem Ex-Tag ist.
    """
    divs = [a for a in actions if a.kind is ActionKind.DIVIDEND and a.value > 0]
    if not divs or not bars:
        return list(bars)
    factors = [1.0] * len(bars)
    for d in divs:
        prev = [i for i, b in enumerate(bars) if b.ts.date() < d.day]
        if not prev:
            continue
        last = prev[-1]
        f = 1 - d.value / bars[last].close
        if f <= 0:
            continue
        for i in range(last + 1):
            factors[i] *= f
    return [b if f == 1.0 else b.scaled(f, 1.0) for b, f in zip(bars, factors, strict=True)]
