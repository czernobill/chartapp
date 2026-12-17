"""Eigene Käufe und Verkäufe, die im Chart als Pfeile erscheinen."""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from datetime import date, datetime

from chartapp.domain import DomainError, normalize_symbol

SIDES = ("buy", "sell")


@dataclass(frozen=True, slots=True)
class Trade:
    symbol: str
    day: date
    side: str
    quantity: float
    price: float
    currency: str
    fees: float = 0.0
    id: int | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        object.__setattr__(self, "currency", self.currency.strip().upper())
        if self.side not in SIDES:
            raise DomainError(f"side muss buy oder sell sein, nicht {self.side!r}")
        for name, value in (("quantity", self.quantity), ("price", self.price)):
            if not math.isfinite(value) or value <= 0:
                raise DomainError(f"{name} muss größer als 0 sein, nicht {value}")
        if not math.isfinite(self.fees) or self.fees < 0:
            raise DomainError(f"Gebühren dürfen nicht negativ sein, nicht {self.fees}")


def _number(text: str) -> float:
    t = text.strip().replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    return float(t) if t else 0.0


def _day(text: str) -> date:
    t = text.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise DomainError(f"Unbekanntes Datum {t!r}")


def parse_trades_csv(text: str) -> list[Trade]:
    """CSV mit Kopfzeile symbol;date;side;quantity;price;currency;fees (Semikolon oder Komma).

    Datum als 2026-02-09, 09.02.2026 oder 09.02.26; Zahlen mit Komma oder Punkt.
    """
    header = text.splitlines()[0] if text.strip() else ""
    delimiter = "," if header.count(",") > header.count(";") else ";"
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    trades: list[Trade] = []
    for line, row in enumerate(reader, start=2):
        try:
            trades.append(Trade(
                symbol=row["symbol"], day=_day(row["date"]), side=row["side"].strip().lower(),
                quantity=_number(row["quantity"]), price=_number(row["price"]),
                currency=row.get("currency") or "", fees=_number(row.get("fees") or "0"),
            ))
        except (DomainError, KeyError, ValueError) as exc:
            raise DomainError(f"Zeile {line}: {exc}") from None
    return trades
