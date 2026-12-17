"""Bildet größere Kerzen aus kleineren: 5 min -> 15 min/1 h, Tag -> Woche/Monat/Jahr.

Gruppiert wird in Börsenzeit; keine Kerze überspannt zwei Handelstage.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from chartapp.domain import Bar, DomainError, Interval

_INTRADAY_MINUTES = {Interval.M5: 5, Interval.M15: 15, Interval.H1: 60}
_CALENDAR = (Interval.W1, Interval.MO1, Interval.Y1)


def _aggregate(group: list[Bar], ts: datetime) -> Bar:
    vols = [b.volume for b in group if b.volume is not None]
    return Bar(ts=ts, open=group[0].open, high=max(b.high for b in group),
               low=min(b.low for b in group), close=group[-1].close,
               volume=sum(vols) if vols else None)


def _group(bars: Sequence[Bar], key: Callable[[Bar], Hashable],
           start: Callable[[Bar], datetime]) -> list[Bar]:
    out: list[Bar] = []
    current: list[Bar] = []
    current_key: Hashable = None
    for b in bars:
        k = key(b)
        if current and k != current_key:
            out.append(_aggregate(current, start(current[0])))
            current = []
        current.append(b)
        current_key = k
    if current:
        out.append(_aggregate(current, start(current[0])))
    return out


def resample(bars: Sequence[Bar], source: Interval, target: Interval,
             tz: str = "UTC") -> list[Bar]:
    if source is target:
        return list(bars)
    if source is Interval.D1 and target in _CALENDAR:
        def cal_key(b: Bar) -> Hashable:
            d = b.ts.date()
            if target is Interval.W1:
                iso = d.isocalendar()
                return (iso.year, iso.week)
            if target is Interval.MO1:
                return (d.year, d.month)
            return d.year

        return _group(bars, cal_key, lambda b: b.ts)
    if source in _INTRADAY_MINUTES and target in _INTRADAY_MINUTES:
        step, size = _INTRADAY_MINUTES[source], _INTRADAY_MINUTES[target]
        if size > step and size % step == 0:
            zone = ZoneInfo(tz)

            def bucket(b: Bar) -> tuple[date, int]:
                local = b.ts.astimezone(zone)
                return (local.date(), (local.hour * 60 + local.minute) // size)

            def bucket_start(b: Bar) -> datetime:
                day, idx = bucket(b)
                local = datetime.combine(day, time(), zone)
                return (local + timedelta(minutes=idx * size)).astimezone(UTC)

            return _group(bars, bucket, bucket_start)
    raise DomainError(f"{source.value} lässt sich nicht in {target.value} umrechnen")
