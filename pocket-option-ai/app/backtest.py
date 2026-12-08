"""Backtest de la stratégie sur bougies historiques (une source à la fois)."""
from __future__ import annotations

from typing import Any

import pandas as pd

from .analysis.engine import MIN_BARS, compute_frame, evaluate
from .config import AnalysisProfile
from .data.yahoo import resample
from .risk import equity_stats

RULES = {60: "1min", 180: "3min", 300: "5min", 900: "15min", 1800: "30min", 3600: "1h", 14400: "4h"}


def run_backtest(df: pd.DataFrame, profile: AnalysisProfile, timeframe_s: int, expiry_min: int,
                 payout: float, higher_tf_s: int | None = None, stake: float = 1.0,
                 max_trades_shown: int = 300) -> dict[str, Any]:
    df = df.reset_index(drop=True)
    if len(df) < MIN_BARS + 10:
        raise ValueError(f"Historique trop court ({len(df)} bougies)")
    horizon = max(1, round(expiry_min * 60 / timeframe_s))
    fr = compute_frame(df, profile)
    higher = resample(df, RULES[higher_tf_s]) if higher_tf_s and higher_tf_s in RULES else None

    trades: list[dict[str, Any]] = []
    i = MIN_BARS
    n = len(df)
    while i < n - horizon:
        h = None
        if higher is not None:
            bar_end = int(df["time"].iloc[i]) + timeframe_s
            h = higher[higher["time"] + higher_tf_s <= bar_end]  # uniquement les bougies clôturées
        sig = evaluate(df.iloc[: i + 1], profile, higher=h, frame=fr.iloc[: i + 1])
        if sig.direction in ("CALL", "PUT"):
            entry = float(df["close"].iloc[i])
            exit_ = float(df["close"].iloc[i + horizon])
            if exit_ == entry:
                result, pnl = "draw", 0.0
            elif (exit_ > entry) == (sig.direction == "CALL"):
                result, pnl = "win", stake * payout / 100
            else:
                result, pnl = "loss", -stake
            t0 = int(df["time"].iloc[i]) + timeframe_s
            trades.append({
                "opened_at": t0, "expires_at": t0 + expiry_min * 60, "closed_at": t0 + expiry_min * 60,
                "direction": sig.direction, "confidence": sig.confidence, "entry_price": entry,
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
