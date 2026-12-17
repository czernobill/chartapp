from datetime import UTC, datetime
from pathlib import Path

import pytest

from chartapp import cli
from chartapp.domain import Bar, Interval
from chartapp.providers.router import ProviderRegistry
from chartapp.service import ChartService
from chartapp.storage import Repository
from tests.fakes import AAPL, EURUSD, SAP, FakeProvider, daily, make_bars


@pytest.fixture
def svc() -> ChartService:
    yahoo = FakeProvider(
        "yahoo", {"AAPL": AAPL, "SAP.DE": SAP, "EURUSD=X": EURUSD},
        {("AAPL", Interval.D1): make_bars(daily(2024, 1, 1), [100.0, 110.0, 121.0]),
         ("SAP.DE", Interval.D1): make_bars(daily(2024, 1, 1), [50.0, 50.0, 55.0]),
         ("EURUSD=X", Interval.D1): [Bar(daily(2024, 1, 1), 2, 2, 2, 2, None)]})
    return ChartService(Repository(":memory:"), ProviderRegistry({"yahoo": yahoo}),
                        now=lambda: datetime(2026, 12, 17, tzinfo=UTC))


def run(svc: ChartService, *argv: str) -> int:
    return cli.main(list(argv), service_factory=lambda _db: svc)


def test_fetch_prints_last_bars(svc: ChartService, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(svc, "fetch", "AAPL", "--interval", "1d", "--last", "2") == 0
    out = capsys.readouterr().out
    assert "AAPL" in out and "USD" in out
    assert "2024-01-03" in out and "121.00" in out
    assert "2024-01-01" not in out


def test_chart_overlay_prints_percent(svc: ChartService,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    assert run(svc, "chart", "AAPL", "SAP.DE", "--overlay") == 0
    out = capsys.readouterr().out
    assert "+21.00 %" in out and "+10.00 %" in out
    assert "Währungen gemischt" in out
    assert run(svc, "chart", "AAPL", "SAP.DE") == 0
    assert "121.00" in capsys.readouterr().out


def test_indicator_command(svc: ChartService, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(svc, "indicator", "AAPL", "sma", "--param", "period=2") == 0
    assert "115.50" in capsys.readouterr().out


def test_watchlist_and_collect(svc: ChartService, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(svc, "watchlist", "add", "AAPL") == 0
    assert run(svc, "watchlist") == 0
    assert "AAPL" in capsys.readouterr().out
    assert run(svc, "collect") == 0
    out = capsys.readouterr().out
    assert "AAPL: 3 Kerzen" in out and "EURUSD=X: 1 Kerzen" in out
    assert run(svc, "watchlist", "remove", "AAPL") == 0


def test_errors_are_printed_not_raised(svc: ChartService,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    assert run(svc, "fetch", "NOPE") == 1
    assert "Symbol nicht gefunden" in capsys.readouterr().err
    assert run(svc, "indicator", "AAPL", "sma", "--param", "period") == 1


def test_default_database_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CHARTAPP_DB", str(tmp_path / "x.duckdb"))
    assert cli.default_db_path() == tmp_path / "x.duckdb"
    monkeypatch.delenv("CHARTAPP_DB")
    assert cli.default_db_path().name == "chartapp.duckdb"


def test_build_service_uses_real_providers(tmp_path: Path) -> None:
    svc = cli.build_service(tmp_path / "db.duckdb")
    assert svc.watchlist() == []


def test_import_trades_command(svc: ChartService, capsys: pytest.CaptureFixture[str],
                               tmp_path: Path) -> None:
    f = tmp_path / "t.csv"
    f.write_text("symbol;date;side;quantity;price;currency;fees\n"
                 "AAPL;03.01.24;buy;2;101,50;USD;0\n", encoding="utf-8")
    assert run(svc, "trades", "import", str(f)) == 0
    assert "1 neue Käufe/Verkäufe" in capsys.readouterr().out
    assert run(svc, "trades", "list", "AAPL") == 0
    assert "2024-01-03" in capsys.readouterr().out
