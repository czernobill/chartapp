"""Schicht 3: dauerhafter Speicher in einer DuckDB-Datei.

Gespeichert werden Tageskurse, Kapitalmaßnahmen, Instrumente und die Watchlist.
Zeitstempel liegen als Unix-Sekunden (UTC) vor.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from chartapp.domain import ActionKind, AssetClass, Bar, CorporateAction, Instrument
from chartapp.domain import normalize_symbol as norm
from chartapp.providers.base import FetchResult
from chartapp.trades import Trade

SCHEMA = """
CREATE TABLE IF NOT EXISTS instruments (
    symbol VARCHAR PRIMARY KEY, asset_class VARCHAR, currency VARCHAR, exchange VARCHAR,
    timezone VARCHAR, name VARCHAR, source VARCHAR, split_adjusted BOOLEAN DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS bars_daily (
    symbol VARCHAR, ts BIGINT, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    volume DOUBLE, PRIMARY KEY (symbol, ts));
CREATE TABLE IF NOT EXISTS actions (
    symbol VARCHAR, day DATE, kind VARCHAR, value DOUBLE, PRIMARY KEY (symbol, day, kind));
CREATE TABLE IF NOT EXISTS watchlist (symbol VARCHAR PRIMARY KEY, position INTEGER);
CREATE TABLE IF NOT EXISTS kv (key VARCHAR PRIMARY KEY, value VARCHAR);
CREATE SEQUENCE IF NOT EXISTS trade_ids START 1;
CREATE TABLE IF NOT EXISTS trades (
    id BIGINT PRIMARY KEY DEFAULT nextval('trade_ids'), symbol VARCHAR, day DATE,
    side VARCHAR, quantity DOUBLE, price DOUBLE, currency VARCHAR, fees DOUBLE);
"""


def _ts(dt: datetime) -> int:
    return int(dt.timestamp())


EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _dt(sec: int) -> datetime:
    # Reine Arithmetik: unter Windows scheitert die Umwandlung negativer Zeitstempel.
    return EPOCH + timedelta(seconds=sec)


class Repository:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = duckdb.connect(str(path))
        self._db.execute(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # --- Instrumente -------------------------------------------------------

    def upsert_instrument(self, inst: Instrument, source: str,
                          split_adjusted: bool = True) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO instruments VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [inst.symbol, inst.asset_class.value, inst.currency, inst.exchange, inst.timezone,
             inst.name, source, split_adjusted])

    def _instrument_row(self, symbol: str) -> tuple[Any, ...] | None:
        return self._db.execute(
            "SELECT symbol, asset_class, currency, exchange, timezone, name, source,"
            " split_adjusted FROM instruments WHERE symbol = ?", [norm(symbol)]).fetchone()

    def get_instrument(self, symbol: str) -> Instrument | None:
        row = self._instrument_row(symbol)
        if row is None:
            return None
        return Instrument(row[0], AssetClass(row[1]), row[2], row[3], row[4], row[5])

    def source_of(self, symbol: str) -> str | None:
        row = self._instrument_row(symbol)
        return None if row is None else str(row[6])

    def is_split_adjusted(self, symbol: str) -> bool:
        row = self._instrument_row(symbol)
        return True if row is None else bool(row[7])

    # --- Kerzen ------------------------------------------------------------

    def upsert_bars(self, symbol: str, bars: Iterable[Bar]) -> int:
        sym = norm(symbol)
        rows = [(sym, _ts(b.ts), b.open, b.high, b.low, b.close, b.volume) for b in bars]
        if rows:
            self._db.executemany(
                "INSERT OR REPLACE INTO bars_daily VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def get_bars(self, symbol: str, start: datetime | None = None,
                 end: datetime | None = None) -> list[Bar]:
        sql = ("SELECT ts, open, high, low, close, volume FROM bars_daily WHERE symbol = ?")
        params: list[Any] = [norm(symbol)]
        if start is not None:
            sql += " AND ts >= ?"
            params.append(_ts(start))
        if end is not None:
            sql += " AND ts < ?"
            params.append(_ts(end))
        sql += " ORDER BY ts"
        return [Bar(_dt(r[0]), r[1], r[2], r[3], r[4], r[5])
                for r in self._db.execute(sql, params).fetchall()]

    def last_bar_ts(self, symbol: str) -> datetime | None:
        row = self._db.execute("SELECT max(ts) FROM bars_daily WHERE symbol = ?",
                               [norm(symbol)]).fetchone()
        return None if row is None or row[0] is None else _dt(row[0])

    # --- Kapitalmaßnahmen --------------------------------------------------

    def upsert_actions(self, symbol: str, actions: Iterable[CorporateAction]) -> None:
        sym = norm(symbol)
        rows = [(sym, a.day, a.kind.value, a.value) for a in actions]
        if rows:
            self._db.executemany("INSERT OR REPLACE INTO actions VALUES (?, ?, ?, ?)", rows)

    def get_actions(self, symbol: str) -> list[CorporateAction]:
        rows = self._db.execute(
            "SELECT day, kind, value FROM actions WHERE symbol = ? ORDER BY day, kind",
            [norm(symbol)]).fetchall()
        return [CorporateAction(_as_date(r[0]), ActionKind(r[1]), r[2]) for r in rows]

    def save_fetch(self, source: str, res: FetchResult) -> int:
        """Instrument, Kerzen und Maßnahmen in einer Transaktion: ganz oder gar nicht."""
        self._db.execute("BEGIN TRANSACTION")
        try:
            self.upsert_instrument(res.instrument, source, res.split_adjusted)
            n = self.upsert_bars(res.instrument.symbol, res.bars)
            self.upsert_actions(res.instrument.symbol, res.actions)
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")
        return n

    # --- Watchlist ---------------------------------------------------------

    def watchlist(self) -> list[str]:
        return [r[0] for r in
                self._db.execute("SELECT symbol FROM watchlist ORDER BY position").fetchall()]

    def set_watchlist(self, symbols: Sequence[str]) -> None:
        unique = list(dict.fromkeys(norm(s) for s in symbols))
        self._db.execute("BEGIN TRANSACTION")
        self._db.execute("DELETE FROM watchlist")
        if unique:
            self._db.executemany("INSERT INTO watchlist VALUES (?, ?)",
                                 [(s, i) for i, s in enumerate(unique)])
        self._db.execute("COMMIT")

    def add_to_watchlist(self, symbol: str) -> None:
        current = self.watchlist()
        if norm(symbol) not in current:
            self.set_watchlist([*current, symbol])

    def remove_from_watchlist(self, symbol: str) -> None:
        self.set_watchlist([s for s in self.watchlist() if s != norm(symbol)])


    # --- Ablage für die Oberfläche (Zeichnungen, Vorlagen) -----------------

    def get_value(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key = ?", [key]).fetchone()
        return None if row is None else str(row[0])

    def set_value(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO kv VALUES (?, ?)", [key, value])

    def delete_value(self, key: str) -> None:
        self._db.execute("DELETE FROM kv WHERE key = ?", [key])


    # --- Eigene Käufe und Verkäufe ---------------------------------------------

    def add_trade(self, t: Trade) -> int:
        row = self._db.execute(
            "INSERT INTO trades (symbol, day, side, quantity, price, currency, fees)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            [t.symbol, t.day, t.side, t.quantity, t.price, t.currency, t.fees]).fetchone()
        assert row is not None
        return int(row[0])

    def get_trades(self, symbol: str) -> list[Trade]:
        rows = self._db.execute(
            "SELECT id, symbol, day, side, quantity, price, currency, fees FROM trades"
            " WHERE symbol = ? ORDER BY day, id", [norm(symbol)]).fetchall()
        return [Trade(r[1], _as_date(r[2]), r[3], r[4], r[5], r[6], r[7], id=int(r[0]))
                for r in rows]

    def delete_trade(self, trade_id: int) -> None:
        self._db.execute("DELETE FROM trades WHERE id = ?", [trade_id])

    def import_trades(self, trades: Iterable[Trade]) -> int:
        """Legt nur an, was noch nicht gespeichert ist; ein zweiter Import ändert nichts."""
        added = 0
        for t in trades:
            if t not in self.get_trades(t.symbol):
                self.add_trade(t)
                added += 1
        return added


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))
