from datetime import date

from chartapp.gaps import CRYPTO_WEEK, STOCK_WEEK, find_gaps
from tests.fakes import daily, make_bars


def bars_on(*days: tuple[int, int, int]) -> list:  # type: ignore[type-arg]
    return [make_bars(daily(*d), [1])[0] for d in days]


def test_weekend_is_not_a_gap_for_stocks() -> None:
    # Fr 5.1.2024 -> Mo 8.1.2024
    assert find_gaps(bars_on((2024, 1, 5), (2024, 1, 8)), STOCK_WEEK) == []


def test_missing_wednesday_is_a_gap() -> None:
    gaps = find_gaps(bars_on((2024, 1, 9), (2024, 1, 11)), STOCK_WEEK)
    assert gaps == [(date(2024, 1, 10), date(2024, 1, 10))]


def test_exchange_holiday_is_not_a_gap() -> None:
    # 1.1.2024 Neujahr: Fr 29.12.2023 -> Di 2.1.2024
    bars = bars_on((2023, 12, 29), (2024, 1, 2))
    assert find_gaps(bars, STOCK_WEEK, holidays=[date(2024, 1, 1)]) == []


def test_several_missing_days_form_one_gap() -> None:
    gaps = find_gaps(bars_on((2024, 1, 2), (2024, 1, 8)), STOCK_WEEK)
    assert gaps == [(date(2024, 1, 3), date(2024, 1, 5))]


def test_crypto_trades_on_weekends() -> None:
    gaps = find_gaps(bars_on((2024, 1, 5), (2024, 1, 8)), CRYPTO_WEEK)
    assert gaps == [(date(2024, 1, 6), date(2024, 1, 7))]


def test_short_series_have_no_gaps() -> None:
    assert find_gaps([], STOCK_WEEK) == []
    assert find_gaps(bars_on((2024, 1, 5)), STOCK_WEEK) == []
