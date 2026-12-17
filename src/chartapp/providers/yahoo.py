"""Yahoo Finance über yfinance: Aktien, ETFs, Indizes, Wechselkurse weltweit.

Die inoffizielle Schnittstelle ist nur für private Nutzung gedacht.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

import pandas as pd

from chartapp.domain import (
    ActionKind,
    AssetClass,
    Bar,
    CorporateAction,
    DomainError,
    Instrument,
    Interval,
    normalize_symbol,
)
from chartapp.errors import ProviderError, RateLimited, SymbolNotFound
from chartapp.providers.base import FetchResult, sanitize_bar, with_retry

INTERVAL_CODES = {Interval.M5: "5m", Interval.M15: "15m", Interval.H1: "1h", Interval.D1: "1d"}

# Wie weit Yahoo je Intervall zurückreicht (Stand 2026).
HISTORY_LIMITS = {
    Interval.M5: timedelta(days=60),
    Interval.M15: timedelta(days=60),
    Interval.H1: timedelta(days=730),
}

ASSET_CLASSES = {
    "EQUITY": AssetClass.STOCK,
    "ETF": AssetClass.ETF,
    "MUTUALFUND": AssetClass.ETF,
    "INDEX": AssetClass.INDEX,
    "CRYPTOCURRENCY": AssetClass.CRYPTO,
    "CURRENCY": AssetClass.FX,
}


class YahooClient(Protocol):
    def history(self, symbol: str, *, interval: str, start: datetime | None,
                end: datetime | None) -> pd.DataFrame: ...

    def metadata(self, symbol: str) -> Mapping[str, Any]: ...

    def search(self, text: str, limit: int) -> list[Mapping[str, Any]]: ...


class YahooProvider:
    def __init__(self, client: YahooClient | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = client if client is not None else YFinanceClient()
        self._now = now
        self._sleep = sleep
        self._meta_cache: dict[str, Instrument] = {}

    def supports(self, interval: Interval) -> bool:
        return interval in INTERVAL_CODES

    def describe(self, symbol: str) -> Instrument:
        sym = normalize_symbol(symbol)
        if sym not in self._meta_cache:
            meta = with_retry(lambda: self._client.metadata(sym), sleep=self._sleep)
            self._meta_cache[sym] = _instrument_from_meta(sym, meta)
        return self._meta_cache[sym]

    def fetch(self, symbol: str, interval: Interval, start: datetime | None = None,
              end: datetime | None = None) -> FetchResult:
        if not self.supports(interval):
            raise DomainError(f"Yahoo liefert {interval.value} nicht direkt; aus Tagesdaten bilden")
        inst = self.describe(symbol)
        clipped: datetime | None = None
        limit = HISTORY_LIMITS.get(interval)
        if limit is not None:
            earliest = self._now() - limit + timedelta(days=1)
            if start is None or start < earliest:
                start = clipped = earliest
        code = INTERVAL_CODES[interval]
        sym = inst.symbol
        frame = with_retry(
            lambda: self._client.history(sym, interval=code, start=start, end=end),
            sleep=self._sleep,
        )
        bars, actions = _parse_frame(frame, interval, inst)
        if not bars:
            raise SymbolNotFound(sym)
        return FetchResult(inst, tuple(bars), tuple(actions), clipped)

    def search(self, text: str, limit: int = 10) -> list[Instrument]:
        out: list[Instrument] = []
        for q in self._client.search(text, limit):
            sym = q.get("symbol")
            if not sym:
                continue
            try:
                out.append(Instrument(
                    symbol=str(sym),
                    asset_class=ASSET_CLASSES.get(str(q.get("quoteType", "")), AssetClass.STOCK),
                    currency=str(q.get("currency", "")),
                    exchange=str(q.get("exchange", "")),
                    name=str(q.get("shortname") or q.get("longname") or ""),
                ))
            except DomainError:
                continue
        return out


def _instrument_from_meta(symbol: str, meta: Mapping[str, Any]) -> Instrument:
    return Instrument(
        symbol=symbol,
        asset_class=ASSET_CLASSES.get(str(meta.get("instrumentType", "")), AssetClass.STOCK),
        currency=str(meta.get("currency") or ""),
        exchange=str(meta.get("exchangeName") or ""),
        timezone=str(meta.get("exchangeTimezoneName") or "UTC"),
        name=str(meta.get("longName") or meta.get("shortName") or ""),
    )


def _parse_frame(frame: pd.DataFrame, interval: Interval,
                 inst: Instrument) -> tuple[list[Bar], list[CorporateAction]]:
    bars: list[Bar] = []
    actions: list[CorporateAction] = []
    if frame.empty:
        return bars, actions
    frame = frame.sort_index()
    seen: set[datetime] = set()
    for pos in range(len(frame)):
        stamp = cast(pd.Timestamp, frame.index[pos])
        row = frame.iloc[pos]
        if interval is Interval.D1:
            # Tageskerzen: Handelstag der Börse, 00:00 UTC, gleich für alle Börsen.
            local_day = stamp.date()
            when = datetime(local_day.year, local_day.month, local_day.day, tzinfo=UTC)
        else:
            when = stamp.tz_convert("UTC").to_pydatetime()
        if when in seen:
            continue
        vol_raw = row.get("Volume")
        vol = None if vol_raw is None else float(vol_raw)
        if inst.asset_class is AssetClass.INDEX and not vol:
            vol = None
        bar = sanitize_bar(when, float(row["Open"]), float(row["High"]), float(row["Low"]),
                           float(row["Close"]), vol)
        if bar is None:
            continue
        seen.add(when)
        bars.append(bar)
        div = float(row.get("Dividends", 0.0) or 0.0)
        spl = float(row.get("Stock Splits", 0.0) or 0.0)
        if div > 0:
            actions.append(CorporateAction(when.date(), ActionKind.DIVIDEND, div))
        if spl > 0:
            actions.append(CorporateAction(when.date(), ActionKind.SPLIT, spl))
    return bars, actions


class YFinanceClient:  # pragma: no cover - dünne Netzwerkschicht, geprüft durch Live-Tests
    """Echter Zugriff über yfinance. Übersetzt dessen Fehler in die der App."""

    def history(self, symbol: str, *, interval: str, start: datetime | None,
                end: datetime | None) -> pd.DataFrame:
        import yfinance as yf
        from yfinance import exceptions as yfe

        kwargs: dict[str, Any] = {"interval": interval, "auto_adjust": False, "actions": True,
                                  "raise_errors": True}
        if start is None:
            kwargs["period"] = "max"
        else:
            kwargs["start"] = start
            if end is not None:
                kwargs["end"] = end
        try:
            frame: pd.DataFrame = yf.Ticker(symbol).history(**kwargs)
        except yfe.YFRateLimitError as exc:
            raise RateLimited(str(exc)) from exc
        except (yfe.YFPricesMissingError, yfe.YFTickerMissingError, yfe.YFTzMissingError):
            return pd.DataFrame()
        except Exception as exc:
            raise ProviderError(f"Yahoo: {exc}") from exc
        return frame

    def metadata(self, symbol: str) -> Mapping[str, Any]:
        import yfinance as yf
        from yfinance import exceptions as yfe

        ticker = yf.Ticker(symbol)
        try:
            frame = ticker.history(period="5d", interval="1d", raise_errors=True)
        except yfe.YFRateLimitError as exc:
            raise RateLimited(str(exc)) from exc
        except (yfe.YFPricesMissingError, yfe.YFTickerMissingError, yfe.YFTzMissingError):
            raise SymbolNotFound(symbol) from None
        except Exception as exc:
            raise ProviderError(f"Yahoo: {exc}") from exc
        meta = dict(ticker.history_metadata or {})
        if frame.empty and not meta.get("currency"):
            raise SymbolNotFound(symbol)
        return meta

    def search(self, text: str, limit: int) -> list[Mapping[str, Any]]:
        import yfinance as yf
        from yfinance import exceptions as yfe

        try:
            res = yf.Search(text, max_results=limit, news_count=0, lists_count=0,
                            raise_errors=True)
        except yfe.YFRateLimitError as exc:
            raise RateLimited(str(exc)) from exc
        except Exception as exc:
            raise ProviderError(f"Yahoo-Suche: {exc}") from exc
        return list(res.quotes)
