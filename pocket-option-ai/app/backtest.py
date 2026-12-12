"""Backtest de la stratégie sur bougies historiques (une source à la fois)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .analysis import indicators as ind
from .analysis.engine import INDICATORS, MIN_BARS, REGIME_MULTIPLIERS, compute_frame
from .config import AnalysisProfile
from .data.yahoo import resample
from .risk import equity_stats

RULES = {60: "1min", 180: "3min", 300: "5min", 900: "15min", 1800: "30min", 3600: "1h", 14400: "4h"}


def signal_arrays(df: pd.DataFrame, fr: pd.DataFrame, profile: AnalysisProfile, timeframe_s: int,
                  higher: pd.DataFrame | None, higher_tf_s: int | None) -> tuple[np.ndarray, np.ndarray]:
    """Décision du moteur (engine.evaluate) pour TOUTES les bougies d'un coup.

    Même résultat que d'appeler evaluate() bougie par bougie (vérifié par les tests), mais
    sans boucle Python : une validation passe de ~25 s à moins d'une seconde sur téléphone.
    Renvoie direction (+1 CALL, -1 PUT, 0 aucun trade) et confiance.
    """
    n = len(fr)
    regime = fr["regime"].to_numpy()
    num = np.zeros(n)
    total = np.zeros(n)
    active_w: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name in INDICATORS:
        v = fr[f"v_{name}"].to_numpy(dtype=float)
        base = float(profile.weights.get(name, 0))
        if profile.regime_filter:
            mult = np.array([REGIME_MULTIPLIERS.get(r, {}).get(name, 1.0) for r in ("trend", "range")])
            w = np.where(regime == "trend", base * mult[0], base * mult[1])
        else:
            w = np.full(n, base)
        w = np.where(np.isnan(v) | (w <= 0), 0.0, w)
        active_w[name] = (np.nan_to_num(v), w)
        num += w * np.nan_to_num(v)
        total += w
    with np.errstate(invalid="ignore", divide="ignore"):
        s = np.where(total > 0, num / np.where(total > 0, total, 1), 0.0)
    score = np.where(total > 0, 50 + 50 * np.clip(s, -1, 1), 50.0)

    call = score > profile.call_threshold
    put = (score < profile.put_threshold) & ~call
    conf = np.where(call, np.round(score, 2), np.round(100 - score, 2))
    sign = np.where(call, 1, np.where(put, -1, 0))
    ok = (call | put) & (conf >= profile.min_confidence)

    aligned = np.zeros(n, dtype=int)
    n_active = np.zeros(n, dtype=int)
    for v, w in active_w.values():
        on = w > 0
        n_active += on
        aligned += on & (v * sign > 0.15)
    ok &= aligned >= np.minimum(n_active, profile.min_aligned)

    atr_pct = np.nan_to_num(fr["atr_pct"].to_numpy(dtype=float), nan=0.0)
    ok &= ~(atr_pct < profile.min_atr_pct)

    if profile.mtf_confirm and higher is not None and higher_tf_s:
        hc = higher["close"].astype(float)
        e9 = ind.ema(hc, 9).to_numpy()
        e21 = ind.ema(hc, 21).to_numpy()
        last = hc.to_numpy()
        up = (e9 > e21) & (last >= e21)
        down = (e9 < e21) & (last <= e21)
        closed_end = higher["time"].to_numpy() + higher_tf_s          # fin de chaque bougie supérieure
        bar_end = df["time"].to_numpy() + timeframe_s
        k = np.searchsorted(closed_end, bar_end, side="right")        # bougies supérieures clôturées
        has = k >= 25
        j = np.clip(k - 1, 0, max(len(hc) - 1, 0))
        if len(hc):
            opposed = has & ((down[j] & (sign > 0)) | (up[j] & (sign < 0)))
            ok &= ~opposed
    direction = np.where(ok, sign, 0)
    return direction, conf


def run_backtest(df: pd.DataFrame, profile: AnalysisProfile, timeframe_s: int, expiry_min: int,
                 payout: float, higher_tf_s: int | None = None, stake: float = 1.0,
                 max_trades_shown: int = 300) -> dict[str, Any]:
    df = df.reset_index(drop=True)
    if len(df) < MIN_BARS + 10:
        raise ValueError(f"Historique trop court ({len(df)} bougies)")
    horizon = max(1, round(expiry_min * 60 / timeframe_s))
    fr = compute_frame(df, profile)
    higher = resample(df, RULES[higher_tf_s]) if higher_tf_s and higher_tf_s in RULES else None

    direction, confidence = signal_arrays(df, fr, profile, timeframe_s, higher, higher_tf_s)
    closes = df["close"].to_numpy(dtype=float)
    times = df["time"].to_numpy()
    trades: list[dict[str, Any]] = []
    i = MIN_BARS
    n = len(df)
    while i < n - horizon:
        if direction[i]:
            sig_dir = "CALL" if direction[i] > 0 else "PUT"
            entry = float(closes[i])
            exit_ = float(closes[i + horizon])
            if exit_ == entry:
                result, pnl = "draw", 0.0
            elif (exit_ > entry) == (sig_dir == "CALL"):
                result, pnl = "win", stake * payout / 100
            else:
                result, pnl = "loss", -stake
            t0 = int(times[i]) + timeframe_s
            trades.append({
                "opened_at": t0, "expires_at": t0 + expiry_min * 60, "closed_at": t0 + expiry_min * 60,
                "direction": sig_dir, "confidence": float(confidence[i]), "entry_price": entry,
                "exit_price": exit_, "result": result, "pnl": round(pnl, 4), "kind": "bt",
            })
            i += horizon  # pas de chevauchement de positions
        else:
            i += 1
    stats = equity_stats(trades, 0.0)
    if stats["profit_factor"] == float("inf"):
        stats["profit_factor"] = "∞"
    breakeven = 100 / (100 + payout) * 100
    return {
        "bars": n, "horizon_bars": horizon, "payout": payout,
        "breakeven_win_rate": round(breakeven, 2), "stats": stats,
        "signals_rate": round(len(trades) / max(1, n - MIN_BARS) * 100, 2),
        "trades": trades[-max_trades_shown:],
    }
