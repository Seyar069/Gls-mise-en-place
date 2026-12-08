"""Simulateur local d'un flux OTC (PO_SIMULATOR=true).

Permet de tester toute la chaîne (analyse, notifications, risque, paper trading)
sans SSID et sans aucune connexion à Pocket Option. Les prix sont synthétiques :
aucun résultat obtenu ici n'a de valeur prédictive pour le marché réel.
"""
from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Any

from ..data.candles import CandleStore

SIM_ASSETS = {
    "EURUSD_otc": (1.0850, 92), "GBPUSD_otc": (1.2700, 90), "USDJPY_otc": (151.20, 88),
    "AUDCAD_otc": (0.9050, 85), "BTCUSD_otc": (64000.0, 78), "EURUSD": (1.0850, 82),
    "GBPUSD": (1.2700, 80), "BTCUSD": (64000.0, 75),
}


class SimulatedPocketOption:
    def __init__(self, store: CandleStore, on_event=None, seed: int | None = None):
        self.store = store
        self.on_event = on_event
        self.rng = random.Random(seed)
        self.is_demo = True
        self.assets: dict[str, dict[str, Any]] = {
            s: {"id": i, "symbol": s, "name": s.replace("_otc", " OTC"), "type": "currency",
                "payout": pay, "is_otc": s.endswith("_otc"), "is_active": True}
            for i, (s, (_, pay)) in enumerate(SIM_ASSETS.items())
        }
        self.price = {s: p for s, (p, _) in SIM_ASSETS.items()}
        self.drift = {s: 0.0 for s in SIM_ASSETS}
        self.balance = 10000.0
        self.connected = self.authenticated = False
        self.subscriptions: set[str] = set()
        self.last_error = None
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._seed_history()
        self.connected = self.authenticated = True
        self._task = asyncio.create_task(self._run(), name="po-simulator")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def set_demo(self, demo: bool) -> None:
        self.is_demo = True  # le simulateur n'a pas de compte réel

    def _step(self, s: str, dt: float) -> float:
        base = SIM_ASSETS[s][0]
        vol = 0.00012 * math.sqrt(dt)
        # régimes alternés : dérive persistante (tendance) ou retour à la moyenne
        if self.rng.random() < 0.002 * dt:
            self.drift[s] = self.rng.choice([0.0, 0.0, 1, -1]) * 0.00003
        mean_rev = -0.002 * (self.price[s] / base - 1)
        r = self.drift[s] * dt + mean_rev * dt + self.rng.gauss(0, vol)
        self.price[s] *= 1 + r
        return self.price[s]

    def _seed_history(self) -> None:
        now = time.time()
        start = now - 3 * 86400
        for s in SIM_ASSETS:
            for per in (60, 300, 900, 3600):
                self.store.track(s, per)
            ticks = []
            t = start
            while t < now:
                ticks.append((t, self._step(s, 15)))
                t += 15
            for per in self.store.periods(s):
                self.store.history_from_ticks(s, per, ticks)
            self.store.last_tick[s] = ticks[-1]

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(1)
            now = time.time()
            for s in SIM_ASSETS:
                self.store.apply_tick(s, now, self._step(s, 1))
            if self.rng.random() < 0.01:  # variation de payout occasionnelle
                s = self.rng.choice(list(self.assets))
                self.assets[s]["payout"] = max(60, min(92, self.assets[s]["payout"] + self.rng.choice([-2, 2])))

    async def subscribe(self, asset: str, periods: list[int]) -> None:
        for per in periods:
            self.store.track(asset, per)
        self.subscriptions.add(asset)

    async def open_order(self, *a, **k):
        raise RuntimeError("Simulateur : utilisez le mode paper trading")

    def status(self) -> dict[str, Any]:
        return {"configured": True, "connected": True, "authenticated": True, "region": "simulateur local",
                "account": "demo", "balance": None, "last_message_at": time.time(),
                "last_error": None, "simulator": True}
