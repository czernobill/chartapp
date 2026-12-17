import math

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chartapp.domain import DomainError
from chartapp.indicators import (
    INDICATORS,
    awesome_oscillator,
    awesome_oscillator_pct,
    compute,
    ema,
    macd,
    rsi,
    slow_stochastic,
    sma,
)
from tests.fakes import daily, make_bars


def same(a: np.ndarray, b: list[float], places: int = 6) -> None:
    assert len(a) == len(b)
    for x, y in zip(a, b, strict=True):
        if math.isnan(y):
            assert math.isnan(x)
        else:
            assert x == pytest.approx(y, abs=10**-places)


NAN = float("nan")


# --- von Hand gerechnet ---------------------------------------------------

def test_sma_by_hand() -> None:
    same(sma(np.array([1, 2, 3, 4, 5.0]), 3), [NAN, NAN, 2, 3, 4])


def test_ema_by_hand_is_seeded_with_sma() -> None:
    same(ema(np.array([2, 4, 6, 8, 10, 12.0]), 2), [NAN, 3, 5, 7, 9, 11])


def test_ema_skips_leading_gaps() -> None:
    same(ema(np.array([NAN, NAN, 1, 2, 3.0]), 2), [NAN, NAN, NAN, 1.5, 2.5])


def test_rsi_by_hand_uses_wilder_smoothing() -> None:
    same(rsi(np.array([1, 2, 3, 2, 3.0]), 2), [NAN, NAN, 100, 50, 75])


def test_slow_stochastic_by_hand() -> None:
    k, d = slow_stochastic(np.array([3, 4, 5, 6.0]), np.array([1, 2, 3, 4.0]),
                           np.array([2, 4, 4, 5.0]), k_period=3, smooth=1, d_period=2)
    same(k, [NAN, NAN, 75, 75])
    same(d, [NAN, NAN, NAN, 75])


def test_stochastic_flat_market_is_fifty() -> None:
    k, _ = slow_stochastic(np.ones(5), np.ones(5), np.ones(5), k_period=3, smooth=1, d_period=1)
    assert k[-1] == 50


def test_awesome_oscillator_by_hand() -> None:
    hi = np.array([2, 3, 4, 5, 6.0])
    lo = np.array([0, 1, 2, 3, 4.0])
    same(awesome_oscillator(hi, lo, fast=2, slow=3), [NAN, NAN, 0.5, 0.5, 0.5])


def test_awesome_oscillator_percent_by_hand() -> None:
    hi = np.array([2, 3, 4, 5, 6.0])
    lo = np.array([0, 1, 2, 3, 4.0])
    # median 1..5; SMA2 - SMA3 = 0.5; relativ zu SMA3 (2, 3, 4) in Prozent
    same(awesome_oscillator_pct(hi, lo, fast=2, slow=3), [NAN, NAN, 25, 50 / 3, 12.5])


# --- Abgleich mit unabhängigen pandas-Referenzen ---------------------------

PRICES = 100 + np.cumsum(np.random.default_rng(42).normal(0, 1.5, 400))
HIGH = PRICES + np.abs(np.random.default_rng(1).normal(0, 1, 400))
LOW = PRICES - np.abs(np.random.default_rng(2).normal(0, 1, 400))


def ref_ema(x: pd.Series, n: int) -> pd.Series:
    first = x.first_valid_index()
    assert first is not None
    vals = x.loc[first:]
    seed = vals.iloc[:n].mean()
    rest = pd.concat([pd.Series([seed], index=[vals.index[n - 1]]), vals.iloc[n:]])
    out = rest.ewm(span=n, adjust=False).mean()
    return out.reindex(x.index)


def test_ema_matches_pandas_reference() -> None:
    s = pd.Series(PRICES)
    same(ema(PRICES, 20), list(ref_ema(s, 20)))


def test_macd_matches_pandas_reference() -> None:
    s = pd.Series(PRICES)
    line_ref = ref_ema(s, 12) - ref_ema(s, 26)
    sig_ref = ref_ema(line_ref, 9)
    line, sig, hist = macd(PRICES)
    same(line, list(line_ref))
    same(sig, list(sig_ref))
    same(hist, list(line_ref - sig_ref))
    assert np.isnan(sig[32]) and not np.isnan(sig[33])


def test_rsi_matches_pandas_reference() -> None:
    s = pd.Series(PRICES)
    diff = s.diff()
    gain, loss = diff.clip(lower=0), (-diff).clip(lower=0)
    n = 14

    def wilder(x: pd.Series) -> pd.Series:
        seed = x.iloc[1:n + 1].mean()
        rest = pd.concat([pd.Series([seed], index=[n]), x.iloc[n + 1:]])
        return rest.ewm(alpha=1 / n, adjust=False).mean().reindex(x.index)

    ref = 100 - 100 / (1 + wilder(gain) / wilder(loss))
    same(rsi(PRICES, n), list(ref))


def test_slow_stochastic_matches_pandas_reference() -> None:
    h, lo, c = pd.Series(HIGH), pd.Series(LOW), pd.Series(PRICES)
    hh, ll = h.rolling(14).max(), lo.rolling(14).min()
    fast = 100 * (c - ll) / (hh - ll)
    k_ref = fast.rolling(3).mean()
    d_ref = k_ref.rolling(3).mean()
    k, d = slow_stochastic(HIGH, LOW, PRICES)
    same(k, list(k_ref))
    same(d, list(d_ref))


def test_awesome_oscillator_matches_pandas_reference() -> None:
    med = (pd.Series(HIGH) + pd.Series(LOW)) / 2
    ref = med.rolling(5).mean() - med.rolling(34).mean()
    same(awesome_oscillator(HIGH, LOW), list(ref))


def test_awesome_oscillator_percent_matches_the_users_pandas_formula() -> None:
    df = pd.DataFrame({"High": HIGH, "Low": LOW})
    median_price = (df["High"] + df["Low"]) / 2
    ref = (median_price.rolling(5).mean() - median_price.rolling(34).mean()) / \
        median_price.rolling(34).mean() * 100
    same(awesome_oscillator_pct(HIGH, LOW), list(ref))


# --- Eigenschaften ---------------------------------------------------------

prices = st.lists(st.floats(min_value=0.01, max_value=1e6, allow_nan=False), min_size=1,
                  max_size=120).map(np.array)


@settings(max_examples=150)
@given(prices)
def test_rsi_stays_between_0_and_100(x: np.ndarray) -> None:
    r = rsi(x, 14)
    finite = r[~np.isnan(r)]
    assert np.all((finite >= 0) & (finite <= 100))


@settings(max_examples=150)
@given(prices, prices)
def test_stochastic_stays_between_0_and_100(a: np.ndarray, b: np.ndarray) -> None:
    n = min(len(a), len(b))
    hi, lo = np.maximum(a[:n], b[:n]), np.minimum(a[:n], b[:n])
    close = (hi + lo) / 2
    k, d = slow_stochastic(hi, lo, close)
    for arr in (k, d):
        finite = arr[~np.isnan(arr)]
        assert np.all((finite >= -1e-9) & (finite <= 100 + 1e-9))


@given(st.floats(min_value=0.01, max_value=1e6), st.integers(min_value=1, max_value=60))
def test_averages_of_a_constant_are_the_constant(c: float, n: int) -> None:
    x = np.full(80, c)
    assert sma(x, n)[-1] == pytest.approx(c)
    assert ema(x, n)[-1] == pytest.approx(c)
    line, _sig, _ = macd(x)
    assert line[-1] == pytest.approx(0, abs=1e-6 * c)


@given(prices, st.integers(min_value=1, max_value=50))
def test_warmup_length_is_exact(x: np.ndarray, n: int) -> None:
    out = sma(x, n)
    assert len(out) == len(x)
    assert int(np.isnan(out).sum()) == min(len(x), n - 1)


def test_too_short_series_give_only_empty_values() -> None:
    x = np.array([1.0, 2.0])
    assert np.isnan(sma(x, 5)).all()
    assert np.isnan(ema(x, 5)).all()
    assert np.isnan(rsi(x, 14)).all()
    assert all(np.isnan(a).all() for a in macd(x))
    assert np.isnan(awesome_oscillator(x, x)).all()
    assert all(np.isnan(a).all() for a in slow_stochastic(x, x, x))
    assert len(sma(np.array([]), 3)) == 0


def test_invalid_period_is_rejected() -> None:
    with pytest.raises(DomainError):
        sma(np.ones(5), 0)


# --- Registry für die Dienste ---------------------------------------------

def test_compute_returns_named_lines_with_none_for_warmup() -> None:
    bars = make_bars(daily(2024, 1, 1), [float(i) for i in range(1, 41)])
    out = compute("macd", bars)
    assert set(out) == {"macd", "signal", "hist"}
    assert out["macd"][0] is None
    assert isinstance(out["macd"][-1], float)
    assert set(compute("stoch", bars)) == {"k", "d"}
    assert set(compute("ao", bars)) == {"ao"}
    assert set(compute("ao_pct", bars)) == {"ao_pct"}
    assert compute("sma", bars, period=3)["sma"][2] == pytest.approx(2.0)
    assert set(INDICATORS) == {"sma", "ema", "macd", "rsi", "stoch", "ao", "ao_pct"}


def test_compute_rejects_unknown_indicator_and_parameters() -> None:
    bars = make_bars(daily(2024, 1, 1), [1.0, 2.0])
    with pytest.raises(DomainError):
        compute("vwap", bars)
    with pytest.raises(DomainError):
        compute("sma", bars, length=3)
