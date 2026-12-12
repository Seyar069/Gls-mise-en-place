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
        # bougies construites par les ticks en direct : l'historique n'y touche jamais
        self._live: dict[tuple[str, int], set[int]] = defaultdict(set)
        # bougies en direct commencées en cours de route (démarrage / reconnexion) :
        # t -> instant du premier tick. Leur ouverture, haut et bas sont complétés par
        # l'historique dès qu'il arrive (sinon l'ouverture = cours au redémarrage).
        self._partial: dict[tuple[str, int], dict[int, float]] = defaultdict(dict)
        self._lock = threading.Lock()

    def track(self, asset: str, period: int) -> None:
        with self._lock:
            self._periods[asset].add(period)

    def periods(self, asset: str) -> set[int]:
        return set(self._periods.get(asset, set()))

    def set_history(self, asset: str, period: int, candles: list[dict]) -> None:
        limit = time.time() + 5
        with self._lock:
            self._periods[asset].add(period)
            series = self._data[(asset, period)]
            live = self._live[(asset, period)]
            partial = self._partial[(asset, period)]
            for c in candles:
                t = int(c["time"]) // period * period
                if t > limit:
                    continue  # historique « dans le futur » (mal décalé)
                if t in live:
                    if t in partial:  # compléter le début manqué, sans toucher au direct
                        self._complete(series, partial, t, c["open"], c["high"], c["low"])
                    continue
                series[t] = [c["open"], c["high"], c["low"], c["close"], float(c.get("volume", 0) or 0)]
            self._trim(series, live)

    def history_from_ticks(self, asset: str, period: int, ticks: list[tuple[float, float]]) -> None:
        """Bougies reconstruites à partir d'un lot de ticks d'historique, dans l'ordre chronologique.
        Le lot REMPLACE la bougie (pas d'addition : recevoir deux fois le même lot ne double rien)
        et ne touche jamais une bougie construite en direct ni une minute future."""
        limit = time.time() + 5
        built: dict[int, list[float]] = {}
        first: dict[int, float] = {}
        for ts, price in sorted(ticks):
            if ts > limit:
                continue
            t = int(ts) // period * period
            c = built.get(t)
            if c is None:
                built[t] = [price, price, price, price, 1.0]
                first[t] = ts
            else:
                c[1] = max(c[1], price)
                c[2] = min(c[2], price)
                c[3] = price
                c[4] += 1
        with self._lock:
            self._periods[asset].add(period)
            series = self._data[(asset, period)]
            live = self._live[(asset, period)]
            partial = self._partial[(asset, period)]
            for t, c in built.items():
                old = series.get(t)
                if t in live and t in partial and first[t] < partial[t]:
                    self._complete(series, partial, t, c[0], c[1], c[2])
                    continue
                if t in live or (old is not None and old[4] > c[4]):
                    continue
                series[t] = c
            self._trim(series, live)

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
            live = self._live[(asset, period)]
            c = series.get(t)
            if c is None or t not in live:
                # première donnée en direct pour cette bougie : elle repart du tick réel
                # (une bougie d'historique au même instant pouvait venir d'un autre flux)
                if c is not None and abs(price / c[3] - 1) < 0.002:
                    series[t] = [c[0], max(c[1], price), min(c[2], price), price, c[4] + 1]
                else:
                    series[t] = [price, price, price, price, 1.0]
                    if ts - t > 1.0:  # bougie prise en cours : début à compléter
                        partial = self._partial[(asset, period)]
                        for k in [k for k in partial if k < t - 50 * period]:
                            del partial[k]  # trop ancienne : l'historique ne viendra plus
                        partial[t] = ts
                live.add(t)
                self._trim(series, live)
            else:
                c[1] = max(c[1], price)
                c[2] = min(c[2], price)
                c[3] = price
                c[4] += 1

    @staticmethod
    def _complete(series: dict[int, list[float]], partial: dict[int, float], t: int,
                  o: float, h: float, lo: float) -> None:
        """Donne à une bougie en direct prise en cours l'ouverture/haut/bas de l'historique.
        Garde-fou : le premier cours vu en direct doit tomber dans la plage de l'historique
        (à 0,2 % près), sinon le lot est d'un autre instant et on n'y touche pas."""
        c = series.get(t)
        if c is None or not (lo * 0.998 <= c[0] <= h * 1.002):
            return
        c[0] = o
        c[1] = max(c[1], h)
        c[2] = min(c[2], lo)
        partial.pop(t, None)

    def _trim(self, series: dict[int, list[float]], live: set[int] | None = None) -> None:
        if len(series) > self.max:
            for k in sorted(series)[: len(series) - self.max]:
                del series[k]
                if live is not None:
                    live.discard(k)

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
