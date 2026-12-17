"""Schicht 6: FastAPI-Backend, einzige Schnittstelle zur Oberfläche.

Zeiten sind Unix-Sekunden (UTC), wie sie TradingView Lightweight Charts erwartet.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from chartapp.domain import Bar, DomainError, Instrument, Interval
from chartapp.errors import ChartAppError, ProviderError, SymbolNotFound
from chartapp.service import ChartService
from chartapp.trades import Trade

DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


class LiveSource(Protocol):
    def stream(self, symbol: str, interval: Interval) -> AsyncIterator[Bar]: ...


class BarOut(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None


class BarsOut(BaseModel):
    symbol: str
    interval: str
    currency: str
    name: str
    bars: list[BarOut]


class InstrumentOut(BaseModel):
    symbol: str
    name: str
    asset_class: str
    currency: str
    exchange: str
    source: str


class IndicatorOut(BaseModel):
    symbol: str
    interval: str
    name: str
    time: list[int]
    lines: dict[str, list[float | None]]


class PointOut(BaseModel):
    time: int
    value: float


class OverlayLineOut(BaseModel):
    symbol: str
    currency: str
    base: float
    points: list[PointOut]


class OverlayOut(BaseModel):
    start: int | None
    mixed_currencies: bool
    lines: list[OverlayLineOut]


class ReportOut(BaseModel):
    fetched: dict[str, int]
    errors: dict[str, str]


class ValueIO(BaseModel):
    value: str | None


class TradeIn(BaseModel):
    symbol: str
    day: date
    side: str
    quantity: float
    price: float
    currency: str
    fees: float = 0.0


class TradeOut(TradeIn):
    id: int
    time: int


class SymbolIn(BaseModel):
    symbol: str


class SymbolsIn(BaseModel):
    symbols: list[str]


def _bar(b: Bar) -> BarOut:
    return BarOut(time=int(b.ts.timestamp()), open=b.open, high=b.high, low=b.low,
                  close=b.close, volume=b.volume)


def _inst(source: str, i: Instrument) -> InstrumentOut:
    return InstrumentOut(symbol=i.symbol, name=i.name, asset_class=i.asset_class.value,
                         currency=i.currency, exchange=i.exchange, source=source)


EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_KEY_RE = re.compile(r"^[A-Za-z0-9_.:^=\-]{1,200}$")


def _when(sec: int | None) -> datetime | None:
    # Reine Arithmetik: unter Windows scheitert die Umwandlung negativer Zeitstempel.
    return None if sec is None else EPOCH + timedelta(seconds=sec)


def _key(key: str) -> str:
    if not _KEY_RE.fullmatch(key):
        raise DomainError(f"Ungültiger Schlüssel {key[:40]!r}")
    return key


def create_app(service: ChartService, live: LiveSource | None = None,
               frontend_dir: Path | None = None,
               origins: Sequence[str] = DEV_ORIGINS) -> FastAPI:
    app = FastAPI(title="chartapp", version="0.1.0")
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_methods=["*"],
                       allow_headers=["*"])
    lock = threading.Lock()

    def locked[T](fn: Callable[[], T]) -> T:
        # DuckDB-Verbindung und Caches sind nicht threadsicher: eine Anfrage nach der anderen.
        with lock:
            return fn()

    def error(status: int) -> Callable[[Request, Exception], JSONResponse]:
        def handler(_: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=status)
        return handler

    app.add_exception_handler(SymbolNotFound, error(404))
    app.add_exception_handler(DomainError, error(422))
    app.add_exception_handler(ProviderError, error(502))
    app.add_exception_handler(ChartAppError, error(400))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/bars")
    def bars(symbol: str, interval: str, from_: int | None = Query(None, alias="from"),
             to: int | None = None, limit: int | None = Query(None, ge=1),
             adjust: str = "split", currency: str = "native") -> BarsOut:
        iv = Interval.parse(interval)
        s = locked(lambda: service.bars(symbol, iv, _when(from_), _when(to), adjust, currency))
        rows = s.bars[-limit:] if limit else s.bars
        return BarsOut(symbol=s.instrument.symbol, interval=iv.value,
                       currency=s.instrument.currency, name=s.instrument.name,
                       bars=[_bar(b) for b in rows])

    @app.get("/api/indicators")
    def indicators(symbol: str, interval: str, name: str, params: str = "{}",
                   adjust: str = "split", currency: str = "native") -> IndicatorOut:
        iv = Interval.parse(interval)
        try:
            parsed: Any = json.loads(params)
        except json.JSONDecodeError as exc:
            raise DomainError(f"params ist kein gültiges JSON: {exc}") from None
        if not isinstance(parsed, dict):
            raise DomainError("params muss ein JSON-Objekt sein")
        s, lines = locked(lambda: service.indicator(symbol, iv, name, parsed, adjust=adjust,
                                                    currency=currency))
        return IndicatorOut(symbol=s.instrument.symbol, interval=iv.value, name=name,
                            time=[int(b.ts.timestamp()) for b in s.bars], lines=lines)

    @app.get("/api/overlay")
    def overlay(symbols: str, interval: str, from_: int | None = Query(None, alias="from"),
                to: int | None = None, currency: str = "native",
                adjust: str = "split") -> OverlayOut:
        iv = Interval.parse(interval)
        syms = [s for s in symbols.split(",") if s.strip()]
        res = locked(lambda: service.overlay(syms, iv, _when(from_), _when(to), currency,
                                             adjust))
        return OverlayOut(
            start=None if res.start is None else int(res.start.timestamp()),
            mixed_currencies=res.mixed_currencies,
            lines=[OverlayLineOut(symbol=line.symbol, currency=line.currency, base=line.base,
                                  points=[PointOut(time=int(t.timestamp()), value=v)
                                          for t, v in line.points])
                   for line in res.lines])

    @app.get("/api/instruments/search")
    def search(q: str, limit: int = Query(10, ge=1, le=50)) -> list[InstrumentOut]:
        return [_inst(src, i) for src, i in locked(lambda: service.search(q, limit))]

    @app.get("/api/instruments/{symbol}")
    def instrument(symbol: str) -> InstrumentOut:
        inst = locked(lambda: service.instrument(symbol))
        return _inst(locked(lambda: service.source_for(symbol)), inst)

    @app.get("/api/watchlist")
    def get_watchlist() -> list[InstrumentOut]:
        return [_inst(src, i) for src, i in locked(service.watchlist_details)]

    @app.post("/api/watchlist")
    def add_watchlist(body: SymbolIn) -> InstrumentOut:
        inst = locked(lambda: service.add_to_watchlist(body.symbol))
        return _inst(locked(lambda: service.source_for(inst.symbol)), inst)

    @app.put("/api/watchlist")
    def put_watchlist(body: SymbolsIn) -> list[str]:
        locked(lambda: service.set_watchlist(body.symbols))
        return locked(service.watchlist)

    @app.delete("/api/watchlist/{symbol}")
    def delete_watchlist(symbol: str) -> list[str]:
        locked(lambda: service.remove_from_watchlist(symbol))
        return locked(service.watchlist)

    @app.post("/api/refresh")
    def refresh(symbol: str) -> ReportOut:
        r = locked(lambda: service.refresh(symbol))
        return ReportOut(fetched=r.fetched, errors=r.errors)

    @app.post("/api/collect")
    def collect() -> ReportOut:
        r = locked(service.collect)
        return ReportOut(fetched=r.fetched, errors=r.errors)

    @app.get("/api/storage/{key}")
    def get_value(key: str) -> ValueIO:
        k = _key(key)
        return ValueIO(value=locked(lambda: service.storage_get(k)))

    @app.put("/api/storage/{key}")
    def put_value(key: str, body: ValueIO) -> ValueIO:
        k = _key(key)
        if body.value is None:
            locked(lambda: service.storage_delete(k))
        else:
            value = body.value
            locked(lambda: service.storage_set(k, value))
        return body

    @app.delete("/api/storage/{key}")
    def delete_value(key: str) -> ValueIO:
        k = _key(key)
        locked(lambda: service.storage_delete(k))
        return ValueIO(value=None)

    @app.get("/api/trades")
    def get_trades(symbol: str) -> list[TradeOut]:
        out = []
        for t in locked(lambda: service.trades(symbol)):
            when = datetime(t.day.year, t.day.month, t.day.day, tzinfo=UTC)
            out.append(TradeOut(id=t.id or 0, symbol=t.symbol, day=t.day, side=t.side,
                                quantity=t.quantity, price=t.price, currency=t.currency,
                                fees=t.fees, time=int(when.timestamp())))
        return out

    @app.post("/api/trades")
    def post_trade(body: TradeIn) -> dict[str, int]:
        trade = Trade(body.symbol, body.day, body.side, body.quantity, body.price,
                      body.currency, body.fees)
        return {"id": locked(lambda: service.add_trade(trade))}

    @app.delete("/api/trades/{trade_id}")
    def delete_trade(trade_id: int) -> dict[str, int]:
        locked(lambda: service.delete_trade(trade_id))
        return {"id": trade_id}

    @app.websocket("/api/live/{symbol}")
    async def live_bars(ws: WebSocket, symbol: str, interval: str = "5m") -> None:
        await ws.accept()
        try:
            iv = Interval.parse(interval)
            source = locked(lambda: service.source_for(symbol))
        except ChartAppError as exc:
            await ws.close(code=4400, reason=str(exc)[:100])
            return
        if live is None or source != "binance":
            await ws.close(code=4400, reason="Live-Kurse gibt es nur für Krypto")
            return
        try:
            async for b in live.stream(symbol, iv):
                await ws.send_json(_bar(b).model_dump())
        except WebSocketDisconnect:  # pragma: no cover - Browser hat geschlossen
            return
        await ws.close()

    if frontend_dir is not None and frontend_dir.is_dir():  # pragma: no cover
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
    return app
