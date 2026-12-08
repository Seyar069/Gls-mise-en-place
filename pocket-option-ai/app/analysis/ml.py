"""Modèle ML léger (scikit-learn) pour affiner le signal.

Règle stricte : un modèle par type de données ("otc" = flux synthétique Pocket Option,
"real" = marché réel Yahoo Finance). Les deux ne sont JAMAIS mélangés dans un même
entraînement : chaque jeu de données est étiqueté par sa source et vérifié.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..config import AnalysisProfile
from .engine import compute_frame

FEATURES = [
    "v_rsi", "v_macd", "v_ema", "v_bollinger", "v_atr", "rsi", "bb_pct_b", "atr_pct", "adx",
    "ret_1", "ret_3", "ret_5", "range_pct",
]
SOURCE_OF_KIND = {"otc": "pocket_option", "real": "yahoo"}


def build_features(df: pd.DataFrame, profile: AnalysisProfile) -> pd.DataFrame:
    fr = compute_frame(df, profile)
    c = df["close"].astype(float)
    fr["ret_1"] = c.pct_change(1) * 100
    fr["ret_3"] = c.pct_change(3) * 100
    fr["ret_5"] = c.pct_change(5) * 100
    fr["range_pct"] = (df["high"] - df["low"]) / c * 100
    return fr


@dataclass
class Dataset:
    kind: str  # otc | real
    source: str  # pocket_option | yahoo
    X: pd.DataFrame
    y: pd.Series


def make_dataset(candle_sets: list[tuple[str, pd.DataFrame]], kind: str, horizon: int,
                 profile: AnalysisProfile) -> Dataset:
    """candle_sets = [(source, df), ...]. Refuse tout mélange OTC / réel."""
    expected = SOURCE_OF_KIND[kind]
    Xs, ys = [], []
    for source, df in candle_sets:
        if source != expected:
            raise ValueError(f"Mélange interdit : données '{source}' dans un modèle '{kind}' ({expected} attendu)")
        if len(df) < 100:
            continue
        fr = build_features(df, profile)
        future = df["close"].shift(-horizon)
        label = (future > df["close"]).astype(float)
        label[future.isna() | (future == df["close"])] = np.nan
        part = fr[FEATURES].assign(_y=label).replace([np.inf, -np.inf], np.nan).dropna()
        Xs.append(part[FEATURES])
        ys.append(part["_y"].astype(int))
    if not Xs:
        raise ValueError("Pas assez de données pour entraîner")
    return Dataset(kind, expected, pd.concat(Xs, ignore_index=True), pd.concat(ys, ignore_index=True))


class MLModels:
    def __init__(self, directory: str = "data/models"):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._models: dict[str, Any] = {}
        self.meta: dict[str, dict[str, Any]] = {}
        self._load_all()

    def _key(self, kind: str, timeframe: int) -> str:
        return f"{kind}_{timeframe}"

    def _load_all(self) -> None:
        try:
            import joblib
        except ImportError:
            return
        for f in self.dir.glob("*.joblib"):
            try:
                obj = joblib.load(f)
                self._models[f.stem] = obj["model"]
                self.meta[f.stem] = obj["meta"]
            except Exception:  # fichier corrompu : ignoré
                continue

    def train(self, ds: Dataset, timeframe: int, horizon: int) -> dict[str, Any]:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.metrics import accuracy_score
        import joblib

        n = len(ds.X)
        if n < 300:
            raise ValueError(f"Jeu de données trop petit ({n} lignes, 300 minimum)")
        split = int(n * 0.8)  # découpage chronologique : pas de fuite du futur
        model = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200,
                                               l2_regularization=1.0)
        model.fit(ds.X.iloc[:split], ds.y.iloc[:split])
        acc = float(accuracy_score(ds.y.iloc[split:], model.predict(ds.X.iloc[split:])))
        base = float(max(ds.y.iloc[split:].mean(), 1 - ds.y.iloc[split:].mean()))
        model.fit(ds.X, ds.y)
        key = self._key(ds.kind, timeframe)
        meta = {
            "kind": ds.kind, "source": ds.source, "timeframe": timeframe, "horizon": horizon,
            "rows": n, "test_accuracy": round(acc, 4), "baseline": round(base, 4),
            "trained_at": time.time(),
        }
        joblib.dump({"model": model, "meta": meta}, self.dir / f"{key}.joblib")
        self._models[key] = model
        self.meta[key] = meta
        return meta

    def vote(self, kind: str, timeframe: int, features_row: pd.Series) -> float | None:
        """Renvoie 2p-1 dans [-1, 1] ou None si aucun modèle pour ce type de données."""
        model = self._models.get(self._key(kind, timeframe))
        if model is None:
            return None
        x = features_row.reindex(FEATURES).astype(float)
        if x.isna().any():
            return None
        p = float(model.predict_proba(x.to_frame().T)[0][1])
        return 2 * p - 1
