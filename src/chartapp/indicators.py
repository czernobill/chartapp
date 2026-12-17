"""Schicht 4: technische Indikatoren als reine Funktionen auf numpy-Arrays.

Konventionen (wie TA-Lib): Durchschnitte starten mit einem einfachen Mittel der ersten n Werte,
die Anlaufphase ist NaN. Kein Wissen über Datenquellen oder Speicher.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

from chartapp.domain import Bar, DomainError

Arr = NDArray[np.float64]


def _check(n: int) -> None:
    if not isinstance(n, int) or n < 1:
        raise DomainError(f"Periode muss eine positive ganze Zahl sein, nicht {n!r}")


def _nan(size: int) -> Arr:
    return np.full(size, np.nan)


def sma(x: Arr, n: int) -> Arr:
    _check(n)
    x = np.asarray(x, dtype=float)
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = np.lib.stride_tricks.sliding_window_view(x, n).mean(axis=1)
    return out


def ema(x: Arr, n: int) -> Arr:
    """Exponentieller Durchschnitt, gestartet mit dem SMA der ersten n gültigen Werte."""
    _check(n)
    x = np.asarray(x, dtype=float)
    out = _nan(len(x))
    finite = np.flatnonzero(~np.isnan(x))
    if len(finite) == 0:
        return out
    first = int(finite[0])
    if len(x) - first < n:
        return out
    alpha = 2.0 / (n + 1)
    prev = float(x[first:first + n].mean())
    out[first + n - 1] = prev
    for i in range(first + n, len(x)):
        prev = alpha * x[i] + (1 - alpha) * prev
        out[i] = prev
    return out


def macd(close: Arr, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[Arr, Arr, Arr]:
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def rsi(close: Arr, n: int = 14) -> Arr:
    """Relative Stärke nach Wilder (Glättung mit 1/n)."""
    _check(n)
    x = np.asarray(close, dtype=float)
    out = _nan(len(x))
    if len(x) <= n:
        return out
    diff = np.diff(x)
    gains, losses = np.clip(diff, 0, None), np.clip(-diff, 0, None)
    g, lo = float(gains[:n].mean()), float(losses[:n].mean())

    def value(g: float, lo: float) -> float:
        if lo == 0:
            return 50.0 if g == 0 else 100.0
        return 100.0 - 100.0 / (1.0 + g / lo)

    out[n] = value(g, lo)
    for i in range(n + 1, len(x)):
        g = (g * (n - 1) + gains[i - 1]) / n
        lo = (lo * (n - 1) + losses[i - 1]) / n
        out[i] = value(g, lo)
    return out


def slow_stochastic(high: Arr, low: Arr, close: Arr, k_period: int = 14, smooth: int = 3,
                    d_period: int = 3) -> tuple[Arr, Arr]:
    """Slow Stochastic: %K = SMA(smooth) des schnellen %K, %D = SMA(d_period) von %K."""
    for p in (k_period, smooth, d_period):
        _check(p)
    h, lo, c = (np.asarray(a, dtype=float) for a in (high, low, close))
    fast = _nan(len(c))
    if len(c) >= k_period:
        hh = np.lib.stride_tricks.sliding_window_view(h, k_period).max(axis=1)
        ll = np.lib.stride_tricks.sliding_window_view(lo, k_period).min(axis=1)
        rng = hh - ll
        cc = c[k_period - 1:]
        with np.errstate(invalid="ignore", divide="ignore"):
            fast[k_period - 1:] = np.where(rng > 0, 100.0 * (cc - ll) / rng, 50.0)
    k = sma(fast, smooth)
    return k, sma(k, d_period)


def awesome_oscillator(high: Arr, low: Arr, fast: int = 5, slow: int = 34) -> Arr:
    median = (np.asarray(high, dtype=float) + np.asarray(low, dtype=float)) / 2
    return sma(median, fast) - sma(median, slow)


def awesome_oscillator_pct(high: Arr, low: Arr, fast: int = 5, slow: int = 34) -> Arr:
    """Awesome Oscillator relativ zum langsamen Durchschnitt, in Prozent.

    (SMA(fast) - SMA(slow)) / SMA(slow) * 100 des Medianpreises; damit sind Werte über
    Ticker und Jahrzehnte hinweg vergleichbar.
    """
    median = (np.asarray(high, dtype=float) + np.asarray(low, dtype=float)) / 2
    slow_line = sma(median, slow)
    with np.errstate(invalid="ignore", divide="ignore"):
        return (sma(median, fast) - slow_line) / slow_line * 100


# --- Registry -------------------------------------------------------------

Lines = dict[str, list[float | None]]


def _arrays(bars: Sequence[Bar]) -> tuple[Arr, Arr, Arr]:
    return (np.array([b.high for b in bars], dtype=float),
            np.array([b.low for b in bars], dtype=float),
            np.array([b.close for b in bars], dtype=float))


def _lines(**arrays: Arr) -> Lines:
    return {k: [None if np.isnan(v) else float(v) for v in a] for k, a in arrays.items()}


def _sma(bars: Sequence[Bar], period: int = 20) -> Lines:
    return _lines(sma=sma(_arrays(bars)[2], period))


def _ema(bars: Sequence[Bar], period: int = 20) -> Lines:
    return _lines(ema=ema(_arrays(bars)[2], period))


def _macd(bars: Sequence[Bar], fast: int = 12, slow: int = 26, signal: int = 9) -> Lines:
    m, s, h = macd(_arrays(bars)[2], fast, slow, signal)
    return _lines(macd=m, signal=s, hist=h)


def _rsi(bars: Sequence[Bar], period: int = 14) -> Lines:
    return _lines(rsi=rsi(_arrays(bars)[2], period))


def _stoch(bars: Sequence[Bar], k_period: int = 14, smooth: int = 3, d_period: int = 3) -> Lines:
    h, lo, c = _arrays(bars)
    k, d = slow_stochastic(h, lo, c, k_period, smooth, d_period)
    return _lines(k=k, d=d)


def _ao(bars: Sequence[Bar], fast: int = 5, slow: int = 34) -> Lines:
    h, lo, _ = _arrays(bars)
    return _lines(ao=awesome_oscillator(h, lo, fast, slow))


def _ao_pct(bars: Sequence[Bar], fast: int = 5, slow: int = 34) -> Lines:
    h, lo, _ = _arrays(bars)
    return _lines(ao_pct=awesome_oscillator_pct(h, lo, fast, slow))


INDICATORS: Mapping[str, Callable[..., Lines]] = {
    "sma": _sma, "ema": _ema, "macd": _macd, "rsi": _rsi, "stoch": _stoch, "ao": _ao,
    "ao_pct": _ao_pct,
}


def compute(name: str, bars: Sequence[Bar], **params: Any) -> Lines:
    fn = INDICATORS.get(name)
    if fn is None:
        raise DomainError(f"Unbekannter Indikator {name!r}; erlaubt: {', '.join(INDICATORS)}")
    try:
        return fn(bars, **params)
    except TypeError as exc:
        raise DomainError(f"Ungültige Parameter für {name}: {exc}") from None
