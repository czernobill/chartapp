"""Schicht 5: ChartService verbindet Speicher, Datenquellen, Bereinigung und Indikatoren."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from chartapp.adjust import dividend_adjust, split_adjust
from chartapp.collector import Collector, CollectReport, fx_symbol
from chartapp.domain import (
    Bar,
    CorporateAction,
    DomainError,
    Instrument,
    Interval,
    Series,
    normalize_symbol,
)
from chartapp.fx import convert_bars
from chartapp.indicators import Lines, compute
from chartapp.overlay import OverlayResult, build_overlay
from chartapp.providers.router import ProviderRegistry
from chartapp.resample import resample
from chartapp.storage import Repository
from chartapp.trades import Trade

ADJUST_OPTIONS = ("split", "split_div")
CURRENCY_OPTIONS = ("native", "EUR")
INTRADAY_TTL = timedelta(seconds=60)
INTRADAY_LOOKBACK = timedelta(days=5)


@dataclass(frozen=True)
class _Daily:
    instrument: Instrument
    bars: list[Bar]
    actions: list[CorporateAction]
    split_adjusted: bool


@dataclass(frozen=True)
class _Intraday:
    fetched_at: datetime
    instrument: Instrument
    bars: list[Bar]


class ChartService:
    def __init__(self, repo: Repository, providers: ProviderRegistry,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._repo = repo
        self._providers = providers
        self._collector = Collector(repo, providers)
        self._now = now
        self._session_daily: dict[str, _Daily] = {}
        self._intraday: dict[tuple[str, Interval], _Intraday] = {}

    # --- Abfragen ----------------------------------------------------------

    def search(self, text: str, limit: int = 10) -> list[tuple[str, Instrument]]:
        return self._providers.search(text, limit)

    def instrument(self, symbol: str) -> Instrument:
        sym = normalize_symbol(symbol)
        stored = self._repo.get_instrument(sym)
        if stored is not None:
            return stored
        _, provider = self._providers.for_symbol(sym)
        return provider.describe(sym)

    def bars(self, symbol: str, interval: Interval, start: datetime | None = None,
             end: datetime | None = None, adjust: str = "split", currency: str = "native",
             refresh: bool = False) -> Series:
        if adjust not in ADJUST_OPTIONS:
            raise DomainError(f"adjust muss eines von {ADJUST_OPTIONS} sein")
        if currency not in CURRENCY_OPTIONS:
            raise DomainError(f"currency muss eines von {CURRENCY_OPTIONS} sein")
        sym = normalize_symbol(symbol)
        if refresh:
            self.refresh(sym)
        if interval.is_intraday:
            inst, bars = self._intraday_bars(sym, interval)
        else:
            daily = self._daily(sym)
            inst, bars = daily.instrument, daily.bars
            if not daily.split_adjusted:
                bars = split_adjust(bars, daily.actions)
            if adjust == "split_div":
                bars = dividend_adjust(bars, daily.actions)
        if currency == "EUR" and inst.currency not in ("EUR", ""):
            rates = self._daily(fx_symbol(inst.currency)).bars
            bars = convert_bars(bars, inst.currency, rates)
            inst = replace(inst, currency="EUR")
        if interval.is_calendar:
            bars = resample(bars, Interval.D1, interval)
        bars = [b for b in bars
                if (start is None or b.ts >= start) and (end is None or b.ts < end)]
        return Series(inst, interval, tuple(bars))

    def indicator(self, symbol: str, interval: Interval, name: str,
                  params: Mapping[str, Any] | None = None, **bar_options: Any
                  ) -> tuple[Series, Lines]:
        s = self.bars(symbol, interval, **bar_options)
        return s, compute(name, s.bars, **dict(params or {}))

    def overlay(self, symbols: Sequence[str], interval: Interval, start: datetime | None = None,
                end: datetime | None = None, currency: str = "native",
                adjust: str = "split") -> OverlayResult:
        return build_overlay([self.bars(s, interval, start, end, adjust, currency)
                              for s in symbols])

    # --- Aktualisieren und Watchlist --------------------------------------

    def refresh(self, symbol: str) -> CollectReport:
        sym = normalize_symbol(symbol)
        for key in [k for k in self._intraday if k[0] == sym]:
            del self._intraday[key]
        self._session_daily.pop(sym, None)
        if sym in self._repo.watchlist() or self._repo.last_bar_ts(sym) is not None:
            return self._collector.collect([sym])
        return CollectReport()

    def collect(self) -> CollectReport:
        return self._collector.collect()

    def watchlist(self) -> list[str]:
        return self._repo.watchlist()

    def watchlist_details(self) -> list[tuple[str, Instrument]]:
        out = []
        for sym in self._repo.watchlist():
            inst = self._repo.get_instrument(sym) or self.instrument(sym)
            out.append((self.source_for(sym), inst))
        return out

    def source_for(self, symbol: str) -> str:
        sym = normalize_symbol(symbol)
        return self._providers.for_symbol(sym, self._repo.source_of(sym))[0]

    def add_to_watchlist(self, symbol: str) -> Instrument:
        sym = normalize_symbol(symbol)
        source, provider = self._providers.for_symbol(sym, self._repo.source_of(sym))
        inst = self._repo.get_instrument(sym) or provider.describe(sym)
        self._repo.upsert_instrument(inst, source, self._repo.is_split_adjusted(sym))
        self._repo.add_to_watchlist(sym)
        return inst

    def remove_from_watchlist(self, symbol: str) -> None:
        self._repo.remove_from_watchlist(symbol)

    def set_watchlist(self, symbols: Sequence[str]) -> None:
        self._repo.set_watchlist(symbols)

    # --- Ablage für die Oberfläche ------------------------------------------

    def storage_get(self, key: str) -> str | None:
        return self._repo.get_value(key)

    def storage_set(self, key: str, value: str) -> None:
        self._repo.set_value(key, value)

    def storage_delete(self, key: str) -> None:
        self._repo.delete_value(key)

    # --- Eigene Käufe und Verkäufe ---------------------------------------------

    def trades(self, symbol: str) -> list[Trade]:
        return self._repo.get_trades(symbol)

    def add_trade(self, trade: Trade) -> int:
        return self._repo.add_trade(trade)

    def delete_trade(self, trade_id: int) -> None:
        self._repo.delete_trade(trade_id)

    def import_trades(self, trades: Sequence[Trade]) -> int:
        return self._repo.import_trades(trades)

    # --- intern -----------------------------------------------------------

    def _daily(self, sym: str) -> _Daily:
        stored = self._repo.last_bar_ts(sym) is not None
        if stored or sym in self._repo.watchlist():
            if not stored:
                self._collector.update_symbol(sym)
            inst = self._repo.get_instrument(sym)
            assert inst is not None
            return _Daily(inst, self._repo.get_bars(sym), self._repo.get_actions(sym),
                          self._repo.is_split_adjusted(sym))
        if sym not in self._session_daily:
            _, provider = self._providers.for_symbol(sym)
            res = provider.fetch(sym, Interval.D1)
            self._session_daily[sym] = _Daily(res.instrument, list(res.bars), list(res.actions),
                                              res.split_adjusted)
        return self._session_daily[sym]

    def _intraday_bars(self, sym: str, interval: Interval) -> tuple[Instrument, list[Bar]]:
        fetch_iv = Interval.M5 if interval in (Interval.M5, Interval.M15) else interval
        key = (sym, fetch_iv)
        cached = self._intraday.get(key)
        now = self._now()
        if cached is None or now - cached.fetched_at > INTRADAY_TTL:
            _, provider = self._providers.for_symbol(sym, self._repo.source_of(sym))
            start = now - INTRADAY_LOOKBACK if fetch_iv is Interval.M5 else None
            res = provider.fetch(sym, fetch_iv, start=start)
            cached = _Intraday(now, res.instrument, list(res.bars))
            self._intraday[key] = cached
        inst, bars = cached.instrument, cached.bars
        if fetch_iv is Interval.M5 and bars:
            zone = ZoneInfo(inst.timezone)
            last_day = bars[-1].ts.astimezone(zone).date()
            bars = [b for b in bars if b.ts.astimezone(zone).date() == last_day]
            if interval is Interval.M15:
                bars = resample(bars, Interval.M5, Interval.M15, inst.timezone)
        return inst, bars
