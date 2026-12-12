"""Orchestrateur : scanner multi-actifs, signaux, notifications, auto-trading, résolution."""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from typing import Any

import pandas as pd

from .analysis.engine import Signal, evaluate
from .analysis.ml import MLModels, build_features, make_dataset
from .backtest import run_backtest
from .config import EnvSettings, Settings
from .data.candles import CandleStore
from .data.market_hours import is_market_open
from .data.router import DataRouter, MarketSnapshot, is_otc, kind_of
from .data.yahoo import YahooFeed
from .db import Database
from .notify import Notifier, format_result, format_signal, format_trade_opened
from .pocket.client import PocketOptionClient
from .pocket.simulator import SimulatedPocketOption
from .risk import RiskManager, performance
from .trading import Executor

log = logging.getLogger("core")


def _wr(trades: list[dict[str, Any]], inverse: bool = False) -> float | None:
    wins = sum(t["result"] == ("loss" if inverse else "win") for t in trades)
    decided = sum(t["result"] in ("win", "loss") for t in trades)
    return round(wins / decided * 100, 2) if decided else None


def choose_variant(trades: list[dict[str, Any]], allow_inverse: bool, test_share: float = 0.3) -> dict[str, Any]:
    """Choisit « suivre » ou « inverser » les signaux d'après les trades simulés (ordre chronologique).

    Le choix se fait sur la partie ancienne (70 %) ; la partie récente (30 %), jamais utilisée pour
    choisir, sert de contrôle hors échantillon.
    """
    k = int(len(trades) * (1 - test_share))
    train, test = trades[:k], trades[k:]
    out = {}
    for name in ("follow", "inverse") if allow_inverse else ("follow",):
        inv = name == "inverse"
        out[name] = {"win_rate": _wr(trades, inv), "train_wr": _wr(train, inv), "test_wr": _wr(test, inv)}
    best = max(out, key=lambda n: (out[n]["train_wr"] or 0, n == "follow"))
    return {"variant": best, "test_trades": len(test), **out[best], "all": out}


def clean(o: Any) -> Any:
    """Rend un objet sérialisable JSON (NaN -> None)."""
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else o
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    return o


class Hub:
    """Diffusion temps réel vers les navigateurs connectés (WebSocket)."""

    def __init__(self) -> None:
        self.clients: set[Any] = set()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(clean(msg))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


VALIDATION_BARS = 6000      # ~4 jours de bougies 1 min pour la validation par backtest
HISTORY_PAGE = 150          # Pocket Option renvoie ~150 bougies par requête


class TradingApp:
    def __init__(self, env: EnvSettings | None = None, db: Database | None = None):
        self.env = env or EnvSettings.load()
        self.db = db or Database(self.env.db_path)
        stored = self.db.get_setting("settings")
        self.settings = Settings.model_validate(stored) if stored else Settings()
        self.store = CandleStore(max_candles=VALIDATION_BARS)
        self.yahoo = YahooFeed(self.db)
        self.router = DataRouter(self.store, self.yahoo)
        self.hub = Hub()
        if self.env.simulator:
            self.client = SimulatedPocketOption(self.store, self._on_po_event)
        else:
            self.client = PocketOptionClient(self.env, self.store, self._on_po_event)
        models_dir = str((self.env.db_path.rsplit("/", 1)[0] if "/" in self.env.db_path else ".") + "/models")
        self.ml = MLModels(models_dir)
        self.risk = RiskManager(self.db, self.env.timezone)
        self.executor = Executor(self.db, self.client, self.store, self.env)
        self.notifier = Notifier(self.hub.broadcast, self.db)
        self.latest: dict[str, dict[str, Any]] = {}
        self._emitted: dict[str, int] = {}
        self._validation: dict[str, dict[str, Any]] = {}
        self._refreshing: set[str] = set()
        self._history_requested: dict[tuple[str, int], float] = {}
        self._payout_alerted: dict[str, bool] = {}
        self._tasks: list[asyncio.Task] = []
        self.started_at = time.time()
        if self.settings.trading.mode == "real":  # jamais de réel au démarrage sans reconfirmation
            self.settings.trading.mode = "paper"
            self.settings.trading.auto_trade = False

    # ---------------------------------------------------------------- cycle
    async def start(self) -> None:
        self.client.start()
        await self._subscribe_watchlist()
        self._tasks = [
            asyncio.create_task(self._loop(self.scan_once, lambda: self.settings.trading.scan_interval_s), name="scanner"),
            asyncio.create_task(self._loop(self.resolve_once, lambda: 2), name="resolver"),
            asyncio.create_task(self._loop(self.broadcast_status, lambda: 5), name="status"),
        ]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await self.client.stop()

    async def _loop(self, fn, interval) -> None:
        await asyncio.sleep(2)
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Erreur dans %s", fn.__name__)
            await asyncio.sleep(interval())

    async def _subscribe_watchlist(self) -> None:
        tfs = self.settings.trading.timeframes
        periods = sorted({p for e in self.settings.trading.expiries for p in tfs[str(e)]} | {60})
        for asset in self.settings.trading.watchlist:
            # actifs non-OTC aussi : le prix Pocket Option sert au contrôle de cohérence
            # (toutes les périodes aussi pour les paires réelles : repli si Yahoo est indisponible)
            await self.client.subscribe(asset, periods)

    def save_settings(self, new: Settings) -> None:
        if new.trading.mode == "real" and not self.executor.real_allowed():
            raise PermissionError("Le mode réel exige PO_ALLOW_REAL_TRADING=true et une confirmation explicite")
        old_watch = (self.settings.trading.watchlist, self.settings.trading.expiries)
        self.settings = new
        self.db.set_setting("settings", new.model_dump())
        if (new.trading.watchlist, new.trading.expiries) != old_watch:
            asyncio.get_event_loop().create_task(self._subscribe_watchlist())
        # Changer de compte tout de suite (pas au premier trade) : démo ↔ réel = autres serveurs
        if new.trading.mode in ("demo", "real") and hasattr(self.client, "set_demo"):
            asyncio.get_event_loop().create_task(self.client.set_demo(new.trading.mode == "demo"))

    # ---------------------------------------------------------------- PO events
    async def _on_po_event(self, name: str, data: Any) -> None:
        if name == "status":
            await self.hub.broadcast({"type": "status", "data": self.status()})
        elif name == "assets":
            await self._check_payout_alerts()
        elif name == "order_closed":
            for t in self.executor.on_broker_close(data):
                await self._trade_closed(t)

    # ---------------------------------------------------------------- analyse
    def payout_of(self, asset: str) -> float | None:
        a = self.client.assets.get(asset)
        return float(a["payout"]) if a and a.get("payout") is not None else None

    async def snapshot(self, asset: str, expiry: int, lookback: int | None = None) -> MarketSnapshot:
        tf, htf = self.settings.trading.timeframes[str(expiry)]
        prof = self.settings.profile_for(kind_of(asset))
        return await self.router.snapshot(
            asset, tf, htf, symbol_map=self.settings.symbol_map,
            max_age_s=self.settings.risk.max_data_age_s,
            max_dev_pct=self.settings.risk.max_price_deviation_pct,
            yahoo_poll_s=self.settings.trading.yahoo_poll_s, lookback=lookback or prof.lookback + 60,
            fallback_po=self.settings.trading.real_fallback_pocket_option,
        )

    def _evaluate_cached(self, asset: str, expiry: int, snap: Any, prof: Any, ml_vote: float | None) -> Signal:
        """Le signal ne dépend que des bougies CLÔTURÉES : tant qu'aucune nouvelle bougie ne s'est
        fermée (et que les réglages n'ont pas changé), on réutilise le calcul précédent au lieu de
        tout recalculer toutes les 15 s pour chaque paire (gain de temps sur téléphone)."""
        def tip(df: Any) -> tuple:
            if df is None or len(df) == 0:
                return (0,)
            last = df.iloc[-1]
            return (len(df), int(last["time"]), float(last["open"]), float(last["high"]),
                    float(last["low"]), float(last["close"]), float(df["close"].iloc[0]))
        key = (tip(snap.df), tip(snap.higher), prof.model_dump_json(),
               None if ml_vote is None else round(float(ml_vote), 6))
        cache = self.__dict__.setdefault("_sig_cache", {})
        hit = cache.get((asset, expiry))
        if hit and hit[0] == key:
            return copy.deepcopy(hit[1])
        sig: Signal = evaluate(snap.df, prof, snap.higher, ml_vote)
        cache[(asset, expiry)] = (key, copy.deepcopy(sig))
        return sig

    async def analyze(self, asset: str, expiry: int) -> dict[str, Any]:
        kind = kind_of(asset)
        prof = self.settings.profile_for(kind)
        snap = await self.snapshot(asset, expiry)
        ml_vote = None
        if prof.weights.get("ml", 0) > 0 and len(snap.df) >= 60:
            feats = build_features(snap.df, prof)
            ml_vote = self.ml.vote(kind, snap.timeframe_s, feats.iloc[-1])
        sig = self._evaluate_cached(asset, expiry, snap, prof, ml_vote)
        payout = self.payout_of(asset)
        po_asset = self.client.assets.get(asset)
        if snap.blocked:
            sig.block(snap.blocked)
        elif po_asset is not None and po_asset.get("is_active") is False:
            sig.block("Actif fermé sur Pocket Option")
        elif payout is not None and payout < self.settings.risk.min_payout:
            sig.block(f"Payout {payout:.0f}% < minimum {self.settings.risk.min_payout:.0f}%")
        elif payout is None:
            sig.reasons.append("Payout inconnu (actif non listé par Pocket Option)")
        res = {
            "asset": asset, "kind": kind, "source": snap.source, "expiry_min": expiry,
            "timeframe_s": snap.timeframe_s, "payout": payout, "ts": time.time(),
            "signal": sig.to_dict(), "data": snap.meta(),
        }
        self.latest[f"{asset}|{expiry}"] = clean(res)
        return res

    def _tradable_now(self, asset: str) -> bool:
        """Faux si l'actif ne peut pas être tradé en ce moment (fermé, ou payout sous le minimum) :
        on ne dépense alors ni analyse ni validation pour lui (réactivité avec une longue liste)."""
        a = self.client.assets.get(asset)
        if a is not None and a.get("is_active") is False:
            return False
        p = self.payout_of(asset)
        return p is None or p >= self.settings.risk.min_payout

    def _active_watchlist(self) -> list[str]:
        tr = self.settings.trading
        live = [a for a in tr.watchlist if self._tradable_now(a)]
        return sorted(live, key=lambda a: -(self.payout_of(a) or 0))  # meilleurs payouts d'abord

    async def scan_once(self) -> None:
        tr = self.settings.trading
        best = []
        active = self._active_watchlist()
        for key in [k for k in self.latest if k.split("|")[0] not in active]:
            self.latest.pop(key, None)  # pas d'ancien signal affiché pour une paire mise de côté
        for asset in active:
            for expiry in list(tr.expiries):
                try:
                    res = await self.analyze(asset, expiry)
                except Exception as e:
                    log.warning("Analyse %s/%s échouée : %s", asset, expiry, e)
                    continue
                sig = res["signal"]
                key = f"{asset}|{expiry}"
                if sig["direction"] in ("CALL", "PUT") and self._emitted.get(key) != sig["candle_time"]:
                    self._emitted[key] = sig["candle_time"]
                    best.append(res)
        await self.hub.broadcast({"type": "analysis", "data": list(self.latest.values())})
        # meilleures opportunités en premier
        for res in sorted(best, key=lambda r: -r["signal"]["confidence"]):
            await self._handle_signal(res)
        # auto-trade : préparer à l'avance une validation périmée par passage (évite d'attendre le
        # backtest au moment du signal, ce qui retarderait l'entrée)
        if tr.auto_trade and self.settings.risk.validation_enabled:
            for asset in self._active_watchlist():
                for expiry in list(tr.expiries):
                    v = self._validation.get(f"{asset}|{expiry}")
                    if not v or time.time() - v["ts"] > self.VALIDATION_TTL_S:
                        try:
                            await self.validate(asset, expiry, self.payout_of(asset))
                        except Exception as e:
                            log.warning("Validation %s/%s échouée : %s", asset, expiry, e)
                        return

    VALIDATION_TTL_S = 900
    VALIDATION_STALE_OK_S = 3600  # au moment d'un signal, un résultat de moins d'1 h reste utilisable

    async def _refresh_validation(self, asset: str, expiry: int, payout: float | None) -> None:
        try:
            await self.validate(asset, expiry, payout)
        except Exception as e:
            log.warning("Validation %s/%s échouée : %s", asset, expiry, e)
        finally:
            self._refreshing.discard(f"{asset}|{expiry}")

    async def _load_long_history(self, asset: str, tf: int) -> None:
        try:
            await self.client.load_history_pages(asset, tf, pages=VALIDATION_BARS // HISTORY_PAGE)
        except Exception as e:
            log.warning("Historique %s %ss : chargement complémentaire impossible (%s)", asset, tf, e)

    async def validate(self, asset: str, expiry: int, payout: float | None, max_age: float | None = None) -> str | None:
        """Raison de refuser un trade automatique, ou None s'il est validé.

        1. Backtest de la stratégie actuelle sur l'historique récent de la paire et de la durée
           (même source de données que le signal : jamais de mélange OTC / Yahoo).
        2. Résultat des vrais trades récents (démo/réel) sur cette paire et cette durée.
        Un trade n'est accepté que si le taux de réussite dépasse le seuil de rentabilité
        (100 / (100 + payout)) d'au moins `validation_margin_pct` points.
        """
        rk, mode = self.settings.risk, self.settings.trading.mode
        if not rk.validation_enabled:
            return None
        pay = payout or 80.0
        breakeven = 100 / (100 + pay) * 100
        need = breakeven + rk.validation_margin_pct

        # 2. vrais trades récents
        live = [t for t in self.db.trades(mode=mode) if t["asset"] == asset and t["expiry_min"] == expiry
                and t["result"] in ("win", "loss")][-rk.validation_live_trades:]
        if len(live) >= rk.validation_live_trades:
            wr = sum(t["result"] == "win" for t in live) / len(live) * 100
            if wr < breakeven:
                return (f"Validation : {wr:.0f}% de réussite sur les {len(live)} derniers trades {mode} "
                        f"{asset} {expiry} min (seuil {breakeven:.0f}%)")

        # 1. backtest récent (mis en cache 15 min)
        key = f"{asset}|{expiry}"
        v = self._validation.get(key)
        if not v or time.time() - v["ts"] > (max_age or self.VALIDATION_TTL_S):
            tf, htf = self.settings.trading.timeframes[str(expiry)]
            prof = self.settings.profile_for(kind_of(asset))
            snap = await self.snapshot(asset, expiry, lookback=VALIDATION_BARS)
            hk = (asset, tf)
            if (len(snap.df) < VALIDATION_BARS * 0.9 and snap.source == "pocket_option"
                    and hasattr(self.client, "load_history_pages")
                    and time.time() - self._history_requested.get(hk, 0) > 1800):
                self._history_requested[hk] = time.time()
                # historique long (~4 jours en 1 min), page par page, en arrière-plan (~12 s),
                # une fois par demi-heure au plus ; la validation est refaite 2 min plus tard
                self._tasks = [t for t in self._tasks if not t.done()]
                self._tasks.append(asyncio.create_task(self._load_long_history(asset, tf)))
            try:
                bt = await asyncio.to_thread(run_backtest, snap.df, prof, tf, expiry, pay,
                                             htf if prof.mtf_confirm else None, max_trades_shown=100_000)
                st = bt["stats"]
                ch = choose_variant(bt.get("trades") or [], rk.validation_allow_inverse)
                v = {"ts": time.time(), "trades": st["trades"], "win_rate": st["win_rate"], "bars": bt["bars"],
                     "variant": "follow", "test_wr": ch["test_wr"]}
                if bt.get("trades") and ch["win_rate"] is not None:
                    v.update(variant=ch["variant"], win_rate=ch["win_rate"])
            except ValueError as e:
                v = {"ts": time.time() - self.VALIDATION_TTL_S + 120, "trades": 0, "win_rate": None,
                     "bars": len(snap.df), "error": str(e)}
            if v["trades"] < rk.validation_min_trades:
                v["ts"] = time.time() - self.VALIDATION_TTL_S + 120  # historique en cours de chargement : réessai dans 2 min
            self._validation[key] = v
            log.info("Validation %s %s min : %s trades simulés, réussite %s%s (récent %s) (seuil %.1f%% + %.0f) sur %s bougies",
                     asset, expiry, v["trades"], f"{v['win_rate']}%" if v["win_rate"] is not None else "—",
                     " en INVERSÉ" if v.get("variant") == "inverse" else "",
                     f"{v['test_wr']}%" if v.get("test_wr") is not None else "—",
                     breakeven, rk.validation_margin_pct, v["bars"])
        if v["trades"] < rk.validation_min_trades:
            return (f"Validation : historique insuffisant ({v['trades']} trades simulés sur {v['bars']} bougies, "
                    f"minimum {rk.validation_min_trades})")
        inv = " (signaux inversés)" if v.get("variant") == "inverse" else ""
        if (v["win_rate"] or 0) < need:
            return (f"Validation : la stratégie{inv} ne gagne que {v['win_rate']:.1f}% sur l'historique récent "
                    f"de {asset} {expiry} min (il faut {need:.1f}%)")
        if v.get("test_wr") is not None and v["test_wr"] < breakeven:
            return (f"Validation : sur la partie la plus récente de l'historique, la stratégie{inv} ne gagne que "
                    f"{v['test_wr']:.1f}% sur {asset} {expiry} min (seuil {breakeven:.1f}%)")
        return None

    def validated_variant(self, asset: str, expiry: int) -> str:
        v = self._validation.get(f"{asset}|{expiry}") or {}
        return v.get("variant", "follow") if self.settings.risk.validation_allow_inverse else "follow"

    async def _handle_signal(self, res: dict[str, Any]) -> None:
        sig = res["signal"]
        record = {
            "ts": time.time(), "asset": res["asset"], "kind": res["kind"], "source": res["source"],
            "direction": sig["direction"], "expiry_min": res["expiry_min"], "timeframe_s": res["timeframe_s"],
            "score": sig["score"], "confidence": sig["confidence"], "payout": res["payout"],
            "price": sig["price"], "regime": sig["regime"], "aligned": sig["aligned"],
            "reasons": sig["reasons"], "details": {"candle_time": sig["candle_time"], "votes": sig["votes"], "weights": sig["effective_weights"],
                                                   "data": res["data"]},
        }
        record["id"] = self.db.insert_signal(record)
        await self.hub.broadcast({"type": "signal", "data": record})
        ncfg = self.settings.notifications
        if ncfg.signal_alerts and sig["confidence"] >= ncfg.min_confidence:  # mode silencieux sous le seuil
            title, body = format_signal(record)
            await self.notifier.send(title, body, ncfg, "signal", record)
        log.info("Signal %s %s %s min · confiance %.1f · payout %s%%", record["asset"], record["direction"],
                 record["expiry_min"], record["confidence"], record.get("payout"))
        if self.settings.trading.auto_trade:
            out = await self.try_trade(record, source="auto")
            if not out["ok"]:
                log.info("Auto-trade %s : pas de trade (%s)", self.settings.trading.mode, " ; ".join(out["reasons"]))

    async def try_trade(self, record: dict[str, Any], source: str = "manual") -> dict[str, Any]:
        tr, rk = self.settings.trading, self.settings.risk
        mode = tr.mode
        if mode == "real" and not self.executor.real_allowed():
            return {"ok": False, "reasons": ["Trading réel non confirmé"]}
        if mode in ("demo", "real") and self.env.simulator:
            return {"ok": False, "reasons": ["Simulateur actif : seul le paper trading est possible"]}
        prof = self.settings.profile_for(record["kind"])
        blocked = record.get("details", {}).get("data", {}).get("blocked")
        decision = self.risk.check(
            mode=mode, asset=record["asset"], payout=record.get("payout"),
            # trade manuel = décision de l'utilisateur : pas de seuil de confiance (les autres limites restent)
            confidence=record["confidence"], min_confidence=0 if source == "manual" else prof.min_confidence,
            broker_balance=self.client.balance if mode != "paper" else None, cfg=rk, data_blocked=blocked,
        )
        st = self.risk.status(mode, self.client.balance, rk)
        if st["safe_mode_triggered"] and mode == "real":
            await self._enter_safe_mode(st)
        if decision.allowed and source == "auto":
            asset, expiry = record["asset"], record["expiry_min"]
            v = self._validation.get(f"{asset}|{expiry}")
            if v and time.time() - v["ts"] > self.VALIDATION_TTL_S and f"{asset}|{expiry}" not in self._refreshing:
                # résultat un peu ancien : on décide tout de suite avec lui (le backtest prend ~25 s
                # sur téléphone, l'entrée serait trop tardive) et on le rafraîchit en arrière-plan
                self._refreshing.add(f"{asset}|{expiry}")
                self._tasks = [t for t in self._tasks if not t.done()]
                self._tasks.append(asyncio.create_task(self._refresh_validation(asset, expiry, record.get("payout"))))
            why = await self.validate(asset, expiry, record.get("payout"), max_age=self.VALIDATION_STALE_OK_S)
            late = time.time() - record.get("ts", time.time())
            max_late = max(10.0, expiry * 60 * 0.1)
            if not why and late > max_late:
                why = f"Signal trop ancien ({late:.0f} s > {max_late:.0f} s) : entrée trop tardive, trade annulé"
            if why:
                decision.allowed = False
                decision.reasons.append(why)
            elif self.validated_variant(record["asset"], record["expiry_min"]) == "inverse":
                # sur cette paire/durée, l'historique montre que le signal inverse gagne : on le suit
                record = {**record, "direction": "PUT" if record["direction"] == "CALL" else "CALL",
                          "reasons": [*(record.get("reasons") or []), "Signal inversé (stratégie adaptative)"]}
                log.info("Auto-trade : signal %s %s min inversé → %s", record["asset"], record["expiry_min"],
                         record["direction"])
        if not decision.allowed:
            await self.hub.broadcast({"type": "risk_block", "data": {"asset": record["asset"], "reasons": decision.reasons}})
            return {"ok": False, "reasons": decision.reasons}
        try:
            trade = await self.executor.open(mode=mode, signal=record, signal_id=record.get("id"),
                                             amount=decision.stake, price_fallback=record.get("price"))
        except Exception as e:
            log.warning("Ouverture du trade refusée : %s", e)
            return {"ok": False, "reasons": [str(e)]}
        await self.hub.broadcast({"type": "trade_opened", "data": trade})
        ncfg = self.settings.notifications
        if ncfg.trade_alerts and mode != "paper":
            title, body = format_trade_opened(trade)
            await self.notifier.send(title, body, ncfg, "trade", trade)
        return {"ok": True, "trade": trade}

    async def _enter_safe_mode(self, st: dict[str, Any]) -> None:
        self.settings.trading.mode = "paper"
        self.executor.real_confirmed = False
        self.db.set_setting("settings", self.settings.model_dump())
        await self.notifier.send("⚠️ Mode safe activé",
                                 f"Drawdown {st['drawdown_pct']}% : trading réel désactivé, retour en paper trading.",
                                 self.settings.notifications, "safe_mode")

    async def resolve_once(self) -> None:
        def lookup(asset: str) -> float | None:
            if is_otc(asset):
                return None
            for (sym, tf), state in self.yahoo._state.items():
                if sym == self.settings.symbol_map.get(asset) and not state.df.empty:
                    return float(state.df["close"].iloc[-1])
            return None

        for t in self.executor.resolve_expired(lookup):
            await self._trade_closed(t)

    async def _trade_closed(self, t: dict[str, Any]) -> None:
        await self.hub.broadcast({"type": "trade_closed", "data": t})
        ncfg = self.settings.notifications
        if ncfg.result_alerts:
            title, body = format_result(t)
            await self.notifier.send(title, body, ncfg, "result", t)

    async def _check_payout_alerts(self) -> None:
        ncfg = self.settings.notifications
        if not ncfg.payout_alerts:
            return
        for asset in self.settings.trading.watchlist:
            p = self.payout_of(asset)
            if p is None:
                continue
            above = p >= ncfg.payout_alert_threshold
            if above and not self._payout_alerted.get(asset):
                await self.notifier.send(f"💰 Payout {asset} : {p:.0f}%",
                                         f"Le payout de {asset} dépasse {ncfg.payout_alert_threshold:.0f}%.",
                                         ncfg, "payout")
            self._payout_alerted[asset] = above

    async def broadcast_status(self) -> None:
        if self.env.simulator:
            await self._check_payout_alerts()
        await self.hub.broadcast({"type": "status", "data": self.status()})

    # ---------------------------------------------------------------- vues
    def status(self) -> dict[str, Any]:
        mode = self.settings.trading.mode
        return {
            "pocket_option": self.client.status(),
            "mode": mode, "auto_trade": self.settings.trading.auto_trade,
            "real_allowed_env": self.env.allow_real, "real_confirmed": self.executor.real_confirmed,
            "risk": self.risk.status(mode, self.client.balance, self.settings.risk),
            "notifications": self.notifier.configured(), "ml_models": self.ml.meta,
            "server_time": time.time(),
        }

    def assets(self, filt: str = "all") -> list[dict[str, Any]]:
        names = set(self.client.assets) | set(self.settings.trading.watchlist)
        out = []
        for name in sorted(names):
            a = self.client.assets.get(name, {})
            otc = is_otc(name)
            if (filt == "otc" and not otc) or (filt == "real" and otc):
                continue
            ysym = None if otc else self.settings.symbol_map.get(name)
            last = self.store.last_price(name)
            is_open, note = is_market_open(name, ysym)
            out.append({
                "symbol": name, "name": a.get("name", name), "type": a.get("type", ""),
                "payout": a.get("payout"), "is_otc": otc, "badge": "OTC" if otc else "Réel (Yahoo)",
                "source": "pocket_option" if otc else "yahoo", "yahoo_symbol": ysym,
                "po_active": a.get("is_active", None), "market_open": is_open and a.get("is_active", True),
                "market_note": note, "last_tick": last[0] if last else None, "price": last[1] if last else None,
                "watched": name in self.settings.trading.watchlist,
                "payout_ok": a.get("payout") is not None and a["payout"] >= self.settings.risk.min_payout,
            })
        return out

    async def chart(self, asset: str, tf: int, n: int = 300) -> dict[str, Any]:
        from .analysis.engine import compute_frame

        if is_otc(asset):
            df = self.store.candles(asset, tf, n=n)
            source = "pocket_option"
        else:
            ysym = self.settings.symbol_map.get(asset)
            df = pd.DataFrame()
            if ysym:
                df, _ = await self.yahoo.candles(ysym, tf, self.settings.trading.yahoo_poll_s)
                df = df.tail(n)
            source = "yahoo"
            if df.empty and self.settings.trading.real_fallback_pocket_option:
                df, source = self.store.candles(asset, tf, n=n), "pocket_option"
            if df.empty and not ysym:
                return {"candles": [], "source": "yahoo", "error": "Symbole Yahoo inconnu"}
        overlays: dict[str, list] = {}
        if len(df) >= 30:
            fr = compute_frame(df.reset_index(drop=True), self.settings.profile_for(kind_of(asset)))
            for col in ("ema9", "ema21", "bb_upper", "bb_lower"):
                overlays[col] = [{"time": int(t), "value": float(v)} for t, v in zip(df["time"], fr[col]) if not pd.isna(v)]
        sigs = [s for s in self.db.recent_signals(500) if s["asset"] == asset and s["timeframe_s"] == tf]
        return clean({
            "asset": asset, "source": source, "timeframe_s": tf,
            "candles": df.to_dict("records"), "overlays": overlays,
            "markers": [{"time": int(s["details"].get("candle_time") or s["ts"] // tf * tf),
                         "direction": s["direction"], "confidence": s["confidence"]} for s in sigs],
        })

    def performance(self, mode: str | None) -> dict[str, Any]:
        trades = self.db.trades(mode=mode)
        start = self.settings.risk.paper_start_balance if mode == "paper" else 0.0
        return performance(trades, start)

    async def history_for(self, asset: str, tf: int) -> tuple[str, pd.DataFrame]:
        """Historique d'un actif depuis SA source (jamais de mélange)."""
        if is_otc(asset):
            if hasattr(self.client, "load_history") and self.client.authenticated:
                await self.client.load_history(asset, tf, count=1000)
                await asyncio.sleep(3)
            return "pocket_option", self.store.candles(asset, tf, closed_only=True)
        ysym = self.settings.symbol_map.get(asset)
        if not ysym:
            raise ValueError(f"Symbole Yahoo inconnu pour {asset}")
        df, _ = await self.yahoo.candles(ysym, tf)
        return "yahoo", df

    async def backtest(self, asset: str, expiry: int, payout: float | None) -> dict[str, Any]:
        tf, htf = self.settings.trading.timeframes[str(expiry)]
        source, df = await self.history_for(asset, tf)
        prof = self.settings.profile_for(kind_of(asset))
        pay = payout or self.payout_of(asset) or 80
        res = await asyncio.to_thread(run_backtest, df, prof, tf, expiry, pay, htf if prof.mtf_confirm else None)
        return clean({**res, "asset": asset, "source": source, "expiry_min": expiry, "timeframe_s": tf})

    async def train(self, kind: str, expiry: int, assets: list[str] | None = None) -> dict[str, Any]:
        tf, _ = self.settings.trading.timeframes[str(expiry)]
        horizon = max(1, round(expiry * 60 / tf))
        assets = assets or [a for a in self.settings.trading.watchlist if kind_of(a) == kind]
        sets = []
        for a in assets:
            if kind_of(a) != kind:
                raise ValueError(f"{a} n'est pas un actif '{kind}' : mélange OTC / réel interdit")
            sets.append(await self.history_for(a, tf))
        prof = self.settings.profile_for(kind)
        ds = await asyncio.to_thread(make_dataset, sets, kind, horizon, prof)
        return await asyncio.to_thread(self.ml.train, ds, tf, horizon)
