from datetime import date
from pathlib import Path

import pytest

from chartapp.domain import DomainError
from chartapp.storage import Repository
from chartapp.trades import Trade, parse_trades_csv


def test_trade_validates_values() -> None:
    t = Trade("now", date(2026, 2, 9), "buy", 6, 85.10, "eur", 0.0)
    assert (t.symbol, t.currency) == ("NOW", "EUR")
    with pytest.raises(DomainError):
        Trade("NOW", date(2026, 2, 9), "hold", 6, 85.10, "EUR")
    with pytest.raises(DomainError):
        Trade("NOW", date(2026, 2, 9), "buy", 0, 85.10, "EUR")
    with pytest.raises(DomainError):
        Trade("NOW", date(2026, 2, 9), "buy", 6, -1, "EUR")


def test_trades_round_trip_and_replace_by_id() -> None:
    repo = Repository(":memory:")
    a = repo.add_trade(Trade("NOW", date(2026, 2, 9), "buy", 6, 85.10, "EUR"))
    b = repo.add_trade(Trade("NOW", date(2026, 2, 18), "buy", 6, 89.70, "EUR"))
    repo.add_trade(Trade("AAPL", date(2026, 1, 5), "buy", 1, 200, "USD"))
    got = repo.get_trades("now")
    assert [t.day for t in got] == [date(2026, 2, 9), date(2026, 2, 18)]
    assert got[0].id == a
    repo.delete_trade(b)
    assert len(repo.get_trades("NOW")) == 1


def test_parse_csv_with_german_numbers_and_dates(tmp_path: Path) -> None:
    f = tmp_path / "t.csv"
    f.write_text(
        "symbol;date;side;quantity;price;currency;fees\n"
        "NOW;09.02.26;buy;6;85,10;EUR;0\n"
        "NOW;2026-03-06;buy;4;104.32;EUR;4,00\n",
        encoding="utf-8",
    )
    trades = parse_trades_csv(f.read_text(encoding="utf-8"))
    assert [(t.day, t.price, t.fees) for t in trades] == [
        (date(2026, 2, 9), 85.10, 0.0),
        (date(2026, 3, 6), 104.32, 4.0),
    ]


def test_parse_csv_reports_the_bad_line() -> None:
    with pytest.raises(DomainError, match="Zeile 2"):
        parse_trades_csv("symbol;date;side;quantity;price;currency;fees\nNOW;kaputt;buy;6;1;EUR;0\n")


def test_import_skips_trades_already_stored() -> None:
    repo = Repository(":memory:")
    t = Trade("NOW", date(2026, 2, 9), "buy", 6, 85.10, "EUR")
    assert repo.import_trades([t, t]) == 1
    assert repo.import_trades([t]) == 0
    assert len(repo.get_trades("NOW")) == 1
