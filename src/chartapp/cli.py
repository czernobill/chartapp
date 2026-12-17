"""Kommandozeile: `chartapp serve | fetch | chart | indicator | collect | watchlist`."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from chartapp.domain import Interval
from chartapp.errors import ChartAppError
from chartapp.providers.binance import BinanceProvider
from chartapp.providers.router import ProviderRegistry
from chartapp.providers.yahoo import YahooProvider
from chartapp.service import ChartService
from chartapp.storage import Repository
from chartapp.trades import parse_trades_csv

ServiceFactory = Callable[[Path], ChartService]


def default_db_path() -> Path:
    env = os.environ.get("CHARTAPP_DB")
    return Path(env) if env else Path.home() / ".chartapp" / "chartapp.duckdb"


def build_service(db: Path) -> ChartService:
    registry = ProviderRegistry({"yahoo": YahooProvider(), "binance": BinanceProvider()})
    return ChartService(Repository(db), registry)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="chartapp", description="Lokale Chart-App (Backend)")
    p.add_argument("--db", type=Path, default=None, help="DuckDB-Datei (Standard: ~/.chartapp)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def bar_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--interval", default="1d", choices=[iv.value for iv in Interval])
        sp.add_argument("--adjust", default="split", choices=["split", "split_div"])
        sp.add_argument("--currency", default="native", choices=["native", "EUR"])
        sp.add_argument("--last", type=int, default=10, help="nur die letzten N Zeilen")

    s = sub.add_parser("serve", help="Backend starten")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--frontend", type=Path, default=None, help="Ordner mit gebauter Oberfläche")

    f = sub.add_parser("fetch", help="Kerzen eines Symbols anzeigen")
    f.add_argument("symbol")
    bar_opts(f)

    c = sub.add_parser("chart", help="mehrere Symbole, mit --overlay in Prozent")
    c.add_argument("symbols", nargs="+")
    c.add_argument("--overlay", action="store_true")
    bar_opts(c)

    i = sub.add_parser("indicator", help="Indikator berechnen")
    i.add_argument("symbol")
    i.add_argument("name")
    i.add_argument("--param", action="append", default=[], help="z. B. period=20")
    bar_opts(i)

    sub.add_parser("collect", help="Tageskurse der Watchlist aktualisieren")

    t = sub.add_parser("trades", help="eigene Käufe/Verkäufe importieren oder anzeigen")
    t.add_argument("action", choices=["import", "list"])
    t.add_argument("target", help="CSV-Datei (import) oder Symbol (list)")

    w = sub.add_parser("watchlist", help="Watchlist anzeigen oder ändern")
    w.add_argument("action", nargs="?", choices=["list", "add", "remove"], default="list")
    w.add_argument("symbol", nargs="?")
    return p


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:,.2f}"


def main(argv: Sequence[str] | None = None,
         service_factory: ServiceFactory = build_service) -> int:
    args = _parser().parse_args(argv)
    db = args.db or default_db_path()
    if args.cmd == "serve":  # pragma: no cover - startet einen Server
        import uvicorn

        from chartapp.api import create_app
        from chartapp.providers.binance import BinanceLive

        app = create_app(service_factory(db), live=BinanceLive(), frontend_dir=args.frontend)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0
    svc = service_factory(db)
    try:
        return _run(svc, args)
    except (ChartAppError, ValueError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1


def _run(svc: ChartService, args: argparse.Namespace) -> int:
    if args.cmd == "fetch":
        s = svc.bars(args.symbol, Interval.parse(args.interval), adjust=args.adjust,
                     currency=args.currency)
        print(f"{s.instrument.symbol}  {s.instrument.name}  ({s.instrument.currency}, "
              f"{s.interval.value}, {len(s)} Kerzen)")
        print(f"{'Zeit':<17} {'Open':>12} {'High':>12} {'Low':>12} {'Close':>12} {'Volumen':>16}")
        for b in s.bars[-args.last:]:
            when = b.ts.strftime("%Y-%m-%d %H:%M")
            print(f"{when:<17} {_fmt(b.open):>12} {_fmt(b.high):>12} {_fmt(b.low):>12} "
                  f"{_fmt(b.close):>12} {_fmt(b.volume):>16}")
    elif args.cmd == "chart":
        iv = Interval.parse(args.interval)
        if args.overlay:
            res = svc.overlay(args.symbols, iv, currency=args.currency, adjust=args.adjust)
            start = res.start.date() if res.start else "-"
            print(f"Überlagerung ab {start}" + ("  (Währungen gemischt)"
                                               if res.mixed_currencies else ""))
            for line in res.lines:
                last = line.points[-1][1]
                print(f"{line.symbol:<12} {line.currency:<4} {last:+.2f} %")
        else:
            for sym in args.symbols:
                s = svc.bars(sym, iv, adjust=args.adjust, currency=args.currency)
                close = s.bars[-1].close if s.bars else None
                print(f"{s.instrument.symbol:<12} {s.instrument.currency:<4} {_fmt(close)}")
    elif args.cmd == "indicator":
        params: dict[str, int] = {}
        for p in args.param:
            key, sep, value = p.partition("=")
            if not sep:
                raise ValueError(f"Parameter {p!r} braucht die Form name=wert")
            params[key] = int(value)
        s, lines = svc.indicator(args.symbol, Interval.parse(args.interval), args.name, params,
                                 adjust=args.adjust, currency=args.currency)
        names = list(lines)
        print(f"{'Zeit':<17} " + " ".join(f"{n:>12}" for n in names))
        for idx in range(max(0, len(s) - args.last), len(s)):
            when = s.bars[idx].ts.strftime("%Y-%m-%d %H:%M")
            print(f"{when:<17} " + " ".join(f"{_fmt(lines[n][idx]):>12}" for n in names))
    elif args.cmd == "collect":
        report = svc.collect()
        for sym, n in report.fetched.items():
            print(f"{sym}: {n} Kerzen")
        for sym, err in report.errors.items():
            print(f"{sym}: FEHLER {err}", file=sys.stderr)
    elif args.cmd == "trades":
        if args.action == "import":
            text = Path(args.target).read_text(encoding="utf-8-sig")
            added = svc.import_trades(parse_trades_csv(text))
            print(f"{added} neue Käufe/Verkäufe gespeichert")
        else:
            for tr in svc.trades(args.target):
                print(f"{tr.day.isoformat()}  {tr.side:<4} {tr.quantity:>8g} x "
                      f"{_fmt(tr.price)} {tr.currency}  Gebühren {_fmt(tr.fees)}")
    elif args.cmd == "watchlist":
        if args.action == "add" and args.symbol:
            svc.add_to_watchlist(args.symbol)
        elif args.action == "remove" and args.symbol:
            svc.remove_from_watchlist(args.symbol)
        for sym in svc.watchlist():
            print(sym)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
