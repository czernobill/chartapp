"""Erkennt Lücken in Tagesreihen; Wochenenden und Feiertage zählen nicht als Lücke."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from itertools import pairwise

import numpy as np

from chartapp.domain import Bar

STOCK_WEEK = "1111100"
CRYPTO_WEEK = "1111111"


def find_gaps(bars: Sequence[Bar], weekmask: str = STOCK_WEEK,
              holidays: Iterable[date] = ()) -> list[tuple[date, date]]:
    """Liefert (erster fehlender Tag, letzter fehlender Tag) je Lücke."""
    hol = [np.datetime64(h) for h in holidays]
    cal = np.busdaycalendar(weekmask=weekmask, holidays=hol)
    gaps: list[tuple[date, date]] = []
    days = [b.ts.date() for b in bars]
    for prev, cur in pairwise(days):
        missing = int(np.busday_count(prev + timedelta(days=1), cur, busdaycal=cal))
        if missing > 0:
            first = np.busday_offset(prev, 1, roll="forward", busdaycal=cal)
            last = np.busday_offset(cur, -1, roll="backward", busdaycal=cal)
            gaps.append((first.astype(date), last.astype(date)))
    return gaps
