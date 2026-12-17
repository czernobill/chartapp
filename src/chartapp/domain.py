"""Schicht 1: Grundbegriffe der App als unveränderliche Datenklassen.

Ohne Abhängigkeit zu pandas, Speicher oder Netzwerk.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum


class DomainError(ValueError):
    """Verletzung einer Regel des Domänenmodells."""


class AssetClass(StrEnum):
    STOCK = "stock"
    ETF = "etf"
    INDEX = "index"
    CRYPTO = "crypto"
    FX = "fx"


class Interval(StrEnum):
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    D1 = "1d"
    W1 = "1w"
    MO1 = "1mo"
    Y1 = "1y"

    @classmethod
    def parse(cls, code: str) -> Interval:
        try:
            return cls(code)
        except ValueError:
            valid = ", ".join(iv.value for iv in cls)
            raise DomainError(f"Unbekanntes Intervall {code!r}; erlaubt: {valid}") from None

    @property
    def is_intraday(self) -> bool:
        return self in (Interval.M5, Interval.M15, Interval.H1)

    @property
    def is_calendar(self) -> bool:
        """Woche, Monat und Jahr folgen dem Kalender, nicht einer festen Dauer."""
        return self in (Interval.W1, Interval.MO1, Interval.Y1)

    @property
    def duration(self) -> timedelta:
        fixed = {
            Interval.M5: timedelta(minutes=5),
            Interval.M15: timedelta(minutes=15),
            Interval.H1: timedelta(hours=1),
            Interval.D1: timedelta(days=1),
        }
        if self not in fixed:
            raise DomainError(f"{self.value} ist kalendarisch und hat keine feste Dauer")
        return fixed[self]


_SYMBOL_RE = re.compile(r"^[A-Z0-9^.=\-_/]{1,32}$")


def normalize_symbol(raw: str) -> str:
    """Großschreibung, Leerraum entfernen, nur erlaubte Zeichen."""
    sym = raw.strip().upper()
    if not _SYMBOL_RE.fullmatch(sym):
        raise DomainError(f"Ungültiges Symbol {raw!r}")
    return sym


def _as_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise DomainError(f"Zeitstempel ohne Zeitzone: {ts!r}")
    return ts.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Bar:
    """Eine Kerze. Zeit ist der Beginn der Periode in UTC."""

    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "ts", _as_utc(self.ts))
        prices = (self.open, self.high, self.low, self.close)
        if any(not math.isfinite(p) for p in prices):
            raise DomainError(f"Kerze {self.ts} enthält ungültige Preise")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise DomainError(
                f"Kerze {self.ts}: High/Low passen nicht zu Open/Close "
                f"(O={self.open} H={self.high} L={self.low} C={self.close})"
            )
        if self.volume is not None and (not math.isfinite(self.volume) or self.volume < 0):
            raise DomainError(f"Kerze {self.ts}: ungültiges Volumen {self.volume}")

    def scaled(self, price_factor: float, volume_factor: float = 1.0) -> Bar:
        """Neue Kerze mit multiplizierten Preisen (für Bereinigungen und Währungen)."""
        return Bar(
            ts=self.ts,
            open=self.open * price_factor,
            high=self.high * price_factor,
            low=self.low * price_factor,
            close=self.close * price_factor,
            volume=None if self.volume is None else self.volume * volume_factor,
        )


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    asset_class: AssetClass
    currency: str
    exchange: str = ""
    timezone: str = "UTC"
    name: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        object.__setattr__(self, "currency", self.currency.strip().upper())


@dataclass(frozen=True, slots=True)
class Series:
    instrument: Instrument
    interval: Interval
    bars: tuple[Bar, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "bars", tuple(self.bars))
        for prev, cur in zip(self.bars, self.bars[1:], strict=False):
            if cur.ts == prev.ts:
                raise DomainError(f"Doppelter Zeitstempel {cur.ts} in {self.instrument.symbol}")
            if cur.ts < prev.ts:
                raise DomainError(f"Unsortierte Kerzen in {self.instrument.symbol} bei {cur.ts}")

    def __len__(self) -> int:
        return len(self.bars)

    def closes(self) -> list[float]:
        return [b.close for b in self.bars]

    def with_bars(self, bars: Sequence[Bar]) -> Series:
        return Series(self.instrument, self.interval, tuple(bars))


class ActionKind(StrEnum):
    SPLIT = "split"
    DIVIDEND = "dividend"


@dataclass(frozen=True, slots=True)
class CorporateAction:
    """Split (value = Verhältnis, z. B. 4.0 für 4:1) oder Dividende (value = Betrag je Aktie).

    `day` ist der Ex-Tag: Kurse ab diesem Tag sind bereits nach der Maßnahme.
    """

    day: date
    kind: ActionKind
    value: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise DomainError("Ungültiger Wert einer Kapitalmaßnahme")
        if self.kind is ActionKind.SPLIT and self.value <= 0:
            raise DomainError(f"Split-Verhältnis muss positiv sein, nicht {self.value}")
        if self.kind is ActionKind.DIVIDEND and self.value < 0:
            raise DomainError(f"Dividende darf nicht negativ sein, nicht {self.value}")
