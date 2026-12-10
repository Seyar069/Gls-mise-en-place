"""Indicateurs techniques (pandas/numpy pur, aucune dépendance externe).

Toutes les fonctions prennent des Series pandas et renvoient des Series alignées.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, period: int) -> pd.Series:
    return s.ewm(span=period, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """RSI de Wilder."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    # pas de perte -> RSI 100 ; pas de mouvement -> 50
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_loss == 0) & (avg_gain == 0)), 50.0)
    return out


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def bollinger(close: pd.Series, period: int = 20, std: float = 2.0) -> pd.DataFrame:
    mid = close.rolling(period).mean()
    dev = close.rolling(period).std(ddof=0)
    upper, lower = mid + std * dev, mid - std * dev
    width = (upper - lower).replace(0, np.nan)
    return pd.DataFrame(
        {"mid": mid, "upper": upper, "lower": lower, "pct_b": (close - lower) / width,
         "bandwidth": (upper - lower) / mid}
    )


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    return pd.concat(
        [df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1
    ).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ADX (force de tendance) pour le filtre de régime."""
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    tr = true_range(df).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean() / tr.replace(0, np.nan)
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean() / tr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def stochastic(df: pd.DataFrame, period: int = 14, smooth: int = 3) -> pd.DataFrame:
    """Oscillateur stochastique : %K (lissé) et %D."""
    lo = df["low"].rolling(period).min()
    hi = df["high"].rolling(period).max()
    raw = 100 * (df["close"] - lo) / (hi - lo).replace(0, np.nan)
    k = raw.rolling(smooth).mean()
    return pd.DataFrame({"k": k, "d": k.rolling(smooth).mean()})


def cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Commodity Channel Index."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    ma = tp.rolling(period).mean()
    mad = tp.rolling(period).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    return (tp - ma) / (0.015 * mad.replace(0, np.nan))


def supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> pd.Series:
    """Direction SuperTrend : +1 haussier, -1 baissier (NaN au début)."""
    a = atr(df, period).to_numpy()
    hl2 = ((df["high"] + df["low"]) / 2).to_numpy()
    close = df["close"].to_numpy(dtype=float)
    n = len(close)
    up, dn = hl2 - mult * a, hl2 + mult * a
    direction = np.full(n, np.nan)
    fu, fd, d = np.nan, np.nan, 1.0
    for i in range(n):
        if np.isnan(a[i]):
            continue
        if np.isnan(fu):
            fu, fd = up[i], dn[i]
        else:
            fu = max(up[i], fu) if close[i - 1] > fu else up[i]
            fd = min(dn[i], fd) if close[i - 1] < fd else dn[i]
        if close[i] > fd:
            d = 1.0
        elif close[i] < fu:
            d = -1.0
        direction[i] = d
    return pd.Series(direction, index=df.index)


def relative_volume(volume: pd.Series, period: int = 20) -> pd.Series:
    avg = volume.rolling(period).mean().shift(1)
    return volume / avg.replace(0, np.nan)


def volume_usable(volume: pd.Series | None, period: int = 20) -> bool:
    """Le volume Yahoo forex est souvent nul : on détecte s'il est exploitable."""
    if volume is None:
        return False
    v = volume.tail(period * 2).dropna()
    if len(v) < period:
        return False
    nonzero = (v > 0).mean()
    return bool(nonzero >= 0.8 and v.nunique() > 3)
