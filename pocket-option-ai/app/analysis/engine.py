"""Moteur de signal : indicateurs -> votes pondérés -> indice de confiance -> CALL/PUT/NO TRADE.

Chaque indicateur produit un « vote » dans [-1, 1] (positif = haussier).
Indice de confiance global = 50 + 50 × moyenne pondérée des votes (0–100).
  score > seuil haut  -> CALL
  score < seuil bas   -> PUT
  sinon               -> NO TRADE
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from ..config import AnalysisProfile
from . import indicators as ind

MIN_BARS = 40

# Multiplicateurs de poids selon le régime de marché
REGIME_MULTIPLIERS = {
    "trend": {"ema": 1.5, "macd": 1.3, "atr": 1.2, "rvol": 1.0, "rsi": 0.6, "bollinger": 0.5, "ml": 1.0},
    "range": {"ema": 0.6, "macd": 0.8, "atr": 0.8, "rvol": 1.0, "rsi": 1.3, "bollinger": 1.5, "ml": 1.0},
}


@dataclass
class Signal:
    direction: str  # CALL | PUT | NO TRADE
    score: float
    confidence: float
    aligned: int = 0
    required_aligned: int = 0
    regime: str = "unknown"
    price: float | None = None
    candle_time: int | None = None
    votes: dict[str, float] = field(default_factory=dict)
    effective_weights: dict[str, float] = field(default_factory=dict)
    values: dict[str, float] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    disabled: list[str] = field(default_factory=list)
    mtf_trend: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("votes", "effective_weights", "values"):
            d[k] = {a: (None if b is None or (isinstance(b, float) and math.isnan(b)) else round(float(b), 6))
                    for a, b in d[k].items()}
        return d

    def block(self, reason: str) -> "Signal":
        """Force NO TRADE en conservant le diagnostic."""
        self.reasons.append(reason)
        self.direction = "NO TRADE"
        return self


def compute_frame(df: pd.DataFrame, profile: AnalysisProfile) -> pd.DataFrame:
    """Calcule indicateurs et votes pour toutes les bougies (vectorisé : utilisé par backtest et ML)."""
    close = df["close"].astype(float)
    out = pd.DataFrame(index=df.index)
    out["close"] = close

    # --- RSI : retour à la moyenne en zones extrêmes, léger momentum au centre
    r = ind.rsi(close, profile.rsi_period)
    ob, os_ = profile.rsi_overbought, profile.rsi_oversold
    v_rsi = np.where(
        r >= ob, -(0.5 + 0.5 * np.clip((r - ob) / max(1e-9, 100 - ob) * 2, 0, 1)),
        np.where(r <= os_, 0.5 + 0.5 * np.clip((os_ - r) / max(1e-9, os_) * 2, 0, 1),
                 (r - 50) / max(1e-9, ob - 50) * 0.4),
    )
    out["rsi"] = r
    out["v_rsi"] = v_rsi

    # --- MACD : croisement récent = signal fort ; sinon histogramme normalisé ; divergence
    m = ind.macd(close)
    hist = m["hist"]
    hist_std = hist.rolling(50, min_periods=20).std().replace(0, np.nan)
    v_macd = (hist / (2 * hist_std)).clip(-0.7, 0.7)
    cross_up = (hist > 0) & (hist.shift(1) <= 0)
    cross_dn = (hist < 0) & (hist.shift(1) >= 0)
    v_macd = v_macd.where(~cross_up, 1.0).where(~cross_dn, -1.0)
    # divergence : prix fait un plus haut / plus bas que le macd ne confirme pas
    w = 10
    price_hh = close.rolling(w).max() > close.shift(w).rolling(w).max()
    macd_lh = m["macd"].rolling(w).max() < m["macd"].shift(w).rolling(w).max()
    price_ll = close.rolling(w).min() < close.shift(w).rolling(w).min()
    macd_hl = m["macd"].rolling(w).min() > m["macd"].shift(w).rolling(w).min()
    bear_div = price_hh & macd_lh
    bull_div = price_ll & macd_hl
    v_macd = (v_macd - 0.3 * bear_div.astype(float) + 0.3 * bull_div.astype(float)).clip(-1, 1)
    out["macd"] = m["macd"]
    out["macd_hist"] = hist
    out["macd_divergence"] = np.where(bear_div, -1, np.where(bull_div, 1, 0))
    out["v_macd"] = v_macd.fillna(0)

    # --- EMA 9 / 21 : écart normalisé par l'ATR + croisement
    a = ind.atr(df, 14)
    e9, e21 = ind.ema(close, 9), ind.ema(close, 21)
    spread = (e9 - e21) / a.replace(0, np.nan)
    v_ema = spread.clip(-1, 1) * 0.8
    pos = np.sign(close - e9) * 0.2
    v_ema = v_ema + pos
    xu = (e9 > e21) & (e9.shift(1) <= e21.shift(1))
    xd = (e9 < e21) & (e9.shift(1) >= e21.shift(1))
    v_ema = v_ema.where(~xu, 1.0).where(~xd, -1.0)
    out["ema9"], out["ema21"] = e9, e21
    out["v_ema"] = v_ema.clip(-1, 1).fillna(0)

    # --- Bollinger : %B -> retour à la moyenne
    bb = ind.bollinger(close, 20, 2.0)
    out["bb_upper"], out["bb_lower"], out["bb_pct_b"] = bb["upper"], bb["lower"], bb["pct_b"]
    out["v_bollinger"] = ((0.5 - bb["pct_b"]) * 2).clip(-1, 1).fillna(0)

    # --- ATR : filtre de volatilité + momentum normalisé par l'ATR
    out["atr"] = a
    out["atr_pct"] = a / close * 100
    mom = (close - close.shift(5)) / (2 * a.replace(0, np.nan))
    out["v_atr"] = mom.clip(-1, 1).fillna(0)

    # --- Volume relatif (désactivé automatiquement si volume absent)
    if "volume" in df and ind.volume_usable(df["volume"]):
        rv = ind.relative_volume(df["volume"].astype(float))
        body = np.sign(close - df["open"].astype(float))
        out["rvol"] = rv
        out["v_rvol"] = (body * (rv - 1).clip(0, 1)).fillna(0)
    else:
        out["rvol"] = np.nan
        out["v_rvol"] = np.nan

    # --- Régime
    out["adx"] = ind.adx(df, 14)
    out["regime"] = np.where(out["adx"] >= profile.adx_trend_level, "trend", "range")
    return out


def _higher_tf_trend(higher: pd.DataFrame | None) -> str | None:
    if higher is None or len(higher) < 25:
        return None
    c = higher["close"].astype(float)
    e9, e21 = ind.ema(c, 9).iloc[-1], ind.ema(c, 21).iloc[-1]
    last = c.iloc[-1]
    if e9 > e21 and last >= e21:
        return "up"
    if e9 < e21 and last <= e21:
        return "down"
    return "flat"


def score_row(row: pd.Series, profile: AnalysisProfile, ml_vote: float | None = None
              ) -> tuple[float, dict[str, float], dict[str, float], list[str]]:
    """Agrège les votes d'une bougie -> (score 0-100, votes, poids effectifs, indicateurs désactivés)."""
    votes: dict[str, float] = {}
    for name in ("rsi", "macd", "ema", "bollinger", "atr", "rvol"):
        v = row.get(f"v_{name}")
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            votes[name] = float(v)
    if ml_vote is not None:
        votes["ml"] = float(ml_vote)

    regime = row.get("regime", "range")
    mult = REGIME_MULTIPLIERS.get(regime, {}) if profile.regime_filter else {}
    disabled = [n for n in ("rsi", "macd", "ema", "bollinger", "atr", "rvol") if n not in votes]
    eff: dict[str, float] = {}
    for name, v in votes.items():
        w = float(profile.weights.get(name, 0)) * mult.get(name, 1.0)
        if w > 0:
            eff[name] = w
    total = sum(eff.values())
    if total <= 0:
        return 50.0, votes, {}, disabled
    s = sum(eff[n] * votes[n] for n in eff) / total
    # normalisation des poids effectifs en % (le poids d'un indicateur désactivé est redistribué)
    eff_pct = {n: 100 * w / total for n, w in eff.items()}
    return 50 + 50 * float(np.clip(s, -1, 1)), votes, eff_pct, disabled


def evaluate(
    df: pd.DataFrame,
    profile: AnalysisProfile,
    higher: pd.DataFrame | None = None,
    ml_vote: float | None = None,
    frame: pd.DataFrame | None = None,
) -> Signal:
    """Évalue la dernière bougie disponible."""
    if df is None or len(df) < MIN_BARS:
        return Signal("NO TRADE", 50, 50, reasons=[f"Données insuffisantes ({0 if df is None else len(df)} bougies)"])
    df = df.tail(profile.lookback + 60)
    fr = frame if frame is not None else compute_frame(df, profile)
    row = fr.iloc[-1]
    score, votes, eff, disabled = score_row(row, profile, ml_vote)

    sig = Signal(
        direction="NO TRADE",
        score=round(score, 2),
        confidence=round(max(score, 100 - score), 2),
        regime=str(row["regime"]),
        price=float(row["close"]),
        candle_time=int(df["time"].iloc[-1]) if "time" in df else None,
        votes={k: round(v, 4) for k, v in votes.items()},
        effective_weights={k: round(v, 2) for k, v in eff.items()},
        values={
            "rsi": row["rsi"], "macd": row["macd"], "macd_hist": row["macd_hist"],
            "ema9": row["ema9"], "ema21": row["ema21"], "bb_upper": row["bb_upper"],
            "bb_lower": row["bb_lower"], "bb_pct_b": row["bb_pct_b"], "atr": row["atr"],
            "atr_pct": row["atr_pct"], "rvol": row["rvol"], "adx": row["adx"],
        },
        disabled=disabled,
    )
    if "rvol" in disabled:
        sig.reasons.append("RVOL désactivé (volume absent ou non fiable) — poids redistribué")

    if score > profile.call_threshold:
        sig.direction, sig.confidence = "CALL", round(score, 2)
    elif score < profile.put_threshold:
        sig.direction, sig.confidence = "PUT", round(100 - score, 2)
    else:
        sig.reasons.append(f"Score {score:.1f} entre les seuils {profile.put_threshold:.0f}/{profile.call_threshold:.0f}")
        return sig

    # --- Filtres
    if sig.confidence < profile.min_confidence:
        return sig.block(f"Confiance {sig.confidence:.1f} < minimum {profile.min_confidence:.0f}")

    sign = 1 if sig.direction == "CALL" else -1
    active = [n for n in eff if n != "ml"]
    sig.aligned = sum(1 for n in active if votes[n] * sign > 0.15)
    sig.required_aligned = min(len(active), math.ceil(profile.min_aligned * len(active) / 6))
    if sig.aligned < sig.required_aligned:
        return sig.block(f"Seulement {sig.aligned}/{len(active)} indicateurs alignés (min {sig.required_aligned})")

    atr_pct = float(row["atr_pct"]) if not math.isnan(row["atr_pct"]) else 0.0
    if atr_pct < profile.min_atr_pct:
        return sig.block(f"Marché trop plat : ATR {atr_pct:.4f}% < {profile.min_atr_pct}%")

    if profile.mtf_confirm:
        trend = _higher_tf_trend(higher)
        sig.mtf_trend = trend
        if trend is None:
            sig.reasons.append("Confirmation multi-timeframe indisponible")
        elif (trend == "down" and sign > 0) or (trend == "up" and sign < 0):
            return sig.block(f"Tendance supérieure ({trend}) opposée au signal")
    sig.reasons.append(f"{sig.aligned} indicateurs alignés, régime {sig.regime}")
    return sig
