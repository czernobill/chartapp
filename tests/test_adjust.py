from datetime import date

import pytest

from chartapp.adjust import dividend_adjust, split_adjust
from chartapp.domain import Bar
from tests.fakes import daily, dividend, make_bars, split


def test_apple_four_to_one_split_of_31_august_2020() -> None:
    # Rohkurse: Schluss 28.08.2020 = 499.23 USD, am 31.08. nach dem Split 129.04 USD.
    raw = [Bar(daily(2020, 8, 28), 504.05, 505.77, 498.31, 499.23, 46_907_500),
           Bar(daily(2020, 8, 31), 127.58, 131.00, 126.00, 129.04, 225_702_700)]
    adj = split_adjust(raw, [split(date(2020, 8, 31), 4.0)])
    assert adj[0].close == pytest.approx(124.8075)
    assert adj[0].volume == pytest.approx(187_630_000)
    assert adj[1] == raw[1]


def test_several_splits_multiply() -> None:
    bars = make_bars(daily(2000, 1, 3), [100, 100, 100])
    adj = split_adjust(bars, [split(date(2000, 1, 4), 2.0), split(date(2000, 1, 5), 7.0)])
    assert [round(b.close, 6) for b in adj] == [round(100 / 14, 6), round(100 / 7, 6), 100]


def test_no_actions_changes_nothing() -> None:
    bars = make_bars(daily(2024, 1, 2), [1, 2, 3])
    assert split_adjust(bars, []) == bars
    assert dividend_adjust(bars, []) == bars


def test_dividend_adjustment_changes_only_older_prices() -> None:
    bars = make_bars(daily(2024, 1, 1), [100, 100, 98, 98])
    adj = dividend_adjust(bars, [dividend(date(2024, 1, 3), 2.0)])
    assert [round(b.close, 6) for b in adj] == [98, 98, 98, 98]
    assert adj[-1] == bars[-1]
    assert adj[0].volume == bars[0].volume


def test_dividend_on_a_non_trading_day_uses_last_close_before() -> None:
    bars = [make_bars(daily(2024, 1, 5), [100])[0], make_bars(daily(2024, 1, 8), [95])[0]]
    adj = dividend_adjust(bars, [dividend(date(2024, 1, 6), 5.0)])
    assert adj[0].close == pytest.approx(95)


def test_dividend_before_first_bar_is_ignored() -> None:
    bars = make_bars(daily(2024, 1, 2), [10, 10])
    assert dividend_adjust(bars, [dividend(date(2023, 6, 1), 1.0)]) == bars


def test_split_actions_do_not_affect_dividend_adjustment() -> None:
    bars = make_bars(daily(2024, 1, 2), [10, 10])
    assert dividend_adjust(bars, [split(date(2024, 1, 3), 2.0)]) == bars
