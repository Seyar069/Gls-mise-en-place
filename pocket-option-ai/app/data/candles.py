"""Stockage en mémoire des bougies Pocket Option, construites à partir des ticks."""
from __future__ import annotations

import threading
import time
from collections import defaultdict

import pandas as pd

COLUMNS = ["time", "open", "high", "low", "close", "volume"]


class CandleStore:
    """Bougies par (actif, période). Le « volume » OTC = nombre de ticks par bougie."""

    def __init__(self, max_candles: int = 2000):
        self.max = max_candles
        self._data: dict[tuple[str, int], dict[int, list[float]]] = defaultdict(dict)
        self._periods: dict[str, set[int]] = defaultdict(set)
        self.last_tick: dict[str, tuple[float, float]] = {}  # asset -> (ts, price)
        self._lock = threading.Lock()

    def track(self, asset: str, period: int) -> None:
        with self._lock:
            self._periods[asset].add(period)

    def periods(self, asset: str) -> set[int]:
        return set(self._periods.get(asset, set()))

    def set_history(self, asset: str, period: int, candles: list[dict]) -> None:
        with self._lock:
            self._periods[asset].add(period)
            series = self._data[(asset, period)]
            for c in candles:
                t = int(c["time"]) // period * period
                series[t] = [c["open"], c["high"], c["low"], c["close"], float(c.get("volume", 0) or 0)]
            self._trim(series)

    def history_from_ticks(self, asset: str, period: int, ticks: list[tuple[float, float]]) -> None:
        for ts, price in ticks:
            self._apply(asset, period, ts, price)

    def apply_tick(self, asset: str, ts: float, price: float) -> None:
        with self._lock:
            self.last_tick[asset] = (ts, price)
            periods = list(self._periods.get(asset, ()))
        for p in periods:
            self._apply(asset, p, ts, price)

    def _apply(self, asset: str, period: int, ts: float, price: float) -> None:
        t = int(ts) // period * period
        with self._lock:
            series = self._data[(asset, period)]
            c = series.get(t)
            if c is None:
                series[t] = [price, price, price, price, 1.0]
                self._trim(series)
            else:
                c[1] = max(c[1], price)
                c[2] = min(c[2], price)
                c[3] = price
                c[4] += 1

    def _trim(self, series: dict[int, list[float]]) -> None:
        if len(series) > self.max:
            for k in sorted(series)[: len(series) - self.max]:
                del series[k]

    def candles(self, asset: str, period: int, n: int | None = None, closed_only: bool = False) -> pd.DataFrame:
        with self._lock:
            series = dict(self._data.get((asset, period), {}))
        if not series:
            return pd.DataFrame(columns=COLUMNS)
        keys = sorted(series)
        if closed_only and keys and keys[-1] + period > time.time():
            keys = keys[:-1]
        if n:
            keys = keys[-n:]
        rows = [[k, *series[k]] for k in keys]
        return pd.DataFrame(rows, columns=COLUMNS)

    def last_price(self, asset: str) -> tuple[float, float] | None:
        return self.last_tick.get(asset)
