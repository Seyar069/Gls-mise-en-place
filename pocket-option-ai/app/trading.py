"""Exécution des trades : paper (simulation), démo Pocket Option, réel (verrouillé).

Le trading réel exige TROIS conditions :
  1. PO_ALLOW_REAL_TRADING=true dans le .env ;
  2. une confirmation explicite saisie dans l'interface pour la session en cours ;
  3. le mode safe non déclenché (drawdown < seuil).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .db import Database
from .pocket.client import OrderNotSent, OrderRejected, parse_close_payload

log = logging.getLogger("trading")

REAL_CONFIRMATION_PHRASE = "JE CONFIRME LE TRADING REEL"


class Executor:
    def __init__(self, db: Database, client, store, env):
        self.db = db
        self.client = client
        self.store = store
        self.env = env
        self.real_confirmed = False
        self._order_lock = asyncio.Lock()   # un seul ordre en vol à la fois

    # ------------------------------------------------------------ réel
    def confirm_real(self, phrase: str) -> None:
        if not self.env.allow_real:
            raise PermissionError("Trading réel désactivé : PO_ALLOW_REAL_TRADING=false dans le .env")
        if phrase.strip().upper() != REAL_CONFIRMATION_PHRASE:
            raise PermissionError(f"Phrase de confirmation incorrecte (attendu : « {REAL_CONFIRMATION_PHRASE} »)")
        self.real_confirmed = True

    def real_allowed(self) -> bool:
        return self.env.allow_real and self.real_confirmed

    # ------------------------------------------------------------ prix
    def current_price(self, asset: str, fallback: float | None = None) -> float | None:
        """Prix de règlement : prix Pocket Option si disponible (c'est lui qui fait foi chez le broker)."""
        last = self.store.last_price(asset)
        if last and time.time() - last[0] < 120:
            return last[1]
        return fallback

    # ------------------------------------------------------------ ouverture
    async def open(self, *, mode: str, signal: dict[str, Any], signal_id: int | None, amount: float,
                   price_fallback: float | None) -> dict[str, Any]:
        if mode == "real" and not self.real_allowed():
            raise PermissionError("Trading réel non confirmé")
        now = time.time()
        expiry_s = signal["expiry_min"] * 60
        trade = {
            "signal_id": signal_id, "opened_at": now, "expires_at": now + expiry_s,
            "asset": signal["asset"], "kind": signal["kind"], "source": signal["source"], "mode": mode,
            "direction": signal["direction"], "expiry_min": signal["expiry_min"], "amount": amount,
            "payout": signal.get("payout") or 0, "confidence": signal["confidence"],
            "entry_price": self.current_price(signal["asset"], price_fallback),
        }
        if mode in ("demo", "real"):
            if self._order_lock.locked():
                raise RuntimeError("Un ordre est déjà en cours d'envoi : attendez sa confirmation")
            async with self._order_lock:
                await self.client.set_demo(mode == "demo")
                # Le trade est inscrit AVANT l'envoi : si l'application est arrêtée (CTRL+C) ou si la
                # confirmation se perd, l'ordre éventuellement exécuté reste dans le journal et les limites.
                trade["broker_id"] = None
                trade["entry_price"] = trade["entry_price"] or price_fallback or 0.0
                trade["id"] = self.db.insert_trade(trade)
                try:
                    res = await self.client.open_order(signal["asset"], signal["direction"], amount, expiry_s)
                except (OrderRejected, OrderNotSent):
                    self.db.delete_trade(trade["id"])  # refusé par Pocket Option ou jamais parti : aucun trade
                    raise
                except BaseException as e:
                    # Toute autre erreur APRÈS l'envoi : l'ordre a pu être exécuté chez Pocket Option
                    # (nuit du 11-12/12 : deux trades réels absents du journal). On le garde inscrit.
                    if mode == "real":
                        self.real_confirmed = False
                    log.error("Ordre %s %s %s envoyé SANS confirmation de Pocket Option (trade #%s inscrit). "
                              "Vérifiez l'onglet Transactions de Pocket Option.%s", mode, signal["asset"],
                              signal["direction"], trade["id"],
                              " Trading réel suspendu : reconfirmez-le après vérification." if mode == "real" else "")
                    if not isinstance(e, Exception):
                        raise
                    raise RuntimeError(f"Ordre envoyé sans confirmation de Pocket Option ({type(e).__name__}: {e}) : "
                                       "vérifiez vos Transactions" + (" (trading réel suspendu)" if mode == "real" else ""))
                trade["broker_id"] = res.broker_id
                if res.open_price:
                    trade["entry_price"] = res.open_price
                self.db.update_trade(trade["id"], broker_id=trade["broker_id"], entry_price=trade["entry_price"])
                log.info("Trade %s ouvert : %s %s %s x%s", mode, trade["asset"], trade["direction"],
                         trade["expiry_min"], amount)
                return trade
        if trade["entry_price"] is None:
            raise RuntimeError("Prix d'entrée indisponible")
        trade["id"] = self.db.insert_trade(trade)
        log.info("Trade %s ouvert : %s %s %s x%s", mode, trade["asset"], trade["direction"],
                 trade["expiry_min"], amount)
        return trade

    # ------------------------------------------------------------ clôture
    def _settle(self, t: dict[str, Any], exit_price: float, profit: float | None = None,
                open_price: float | None = None, write: bool = True) -> dict[str, Any]:
        entry = open_price or t["entry_price"]
        fields: dict[str, Any] = {}
        if profit is not None and t["mode"] != "paper":
            # Le montant renvoyé par Pocket Option fait foi (pas le payout noté au signal).
            amount = t["amount"]
            if profit > amount + 0.005:          # retour brut (mise + gain)
                result, pnl = "win", round(profit - amount, 2)
            elif abs(profit - amount) <= 0.005:  # mise remboursée : égalité
                result, pnl = "draw", 0.0
            elif profit > 0:                     # gain net
                result, pnl = "win", round(profit, 2)
            elif profit == 0 and open_price and exit_price == open_price:
                result, pnl = "draw", 0.0
            else:
                result, pnl = "loss", round(max(profit, -amount) if profit < 0 else -amount, 2)
            if result == "win" and amount:
                fields["payout"] = round(pnl / amount * 100, 1)
            if open_price:
                fields["entry_price"] = open_price
        elif exit_price == entry:
            result, pnl = "draw", 0.0
        elif (exit_price > entry) == (t["direction"] == "CALL"):
            result, pnl = "win", round(t["amount"] * t["payout"] / 100, 2)
        else:
            result, pnl = "loss", -t["amount"]
        fields.update({"closed_at": t.get("closed_at") or time.time(), "exit_price": exit_price,
                       "result": result, "pnl": pnl})
        if write:
            self.db.update_trade(t["id"], **fields)
        return {**t, **fields}

    def on_broker_close(self, data: Any) -> list[dict[str, Any]]:
        """Résultats envoyés par Pocket Option (successcloseOrder ou liste updateClosedDeals).
        Ils font foi : un trade déjà clôturé par estimation locale est corrigé s'il diffère."""
        deals = parse_close_payload(data)
        if not deals:
            return []
        closed = []
        by_broker = {t["broker_id"]: t for t in self.db.open_trades() if t.get("broker_id")}
        recent = {t["broker_id"]: t for t in self.db.trades(since=time.time() - 12 * 3600)
                  if t.get("broker_id") and t.get("result") and t["mode"] != "paper"}
        for d in deals:
            t = by_broker.get(d["id"])
            if t:
                exit_price = d["close_price"] or self.current_price(t["asset"], t["entry_price"])
                closed.append(self._settle(t, exit_price, d["profit"], d.get("open_price")))
                continue
            t = recent.get(d["id"])
            if t and d["profit"] is not None:
                exit_price = d["close_price"] or t.get("exit_price") or t["entry_price"]
                new = self._settle(t, exit_price, d["profit"], d.get("open_price"), write=False)
                if (new["result"], new["pnl"]) != (t["result"], t["pnl"]):
                    self._settle(t, exit_price, d["profit"], d.get("open_price"))
                    log.warning("Trade %s #%s corrigé par Pocket Option : %s %+.2f -> %s %+.2f", t["mode"], t["id"],
                                t["result"], t["pnl"] or 0, new["result"], new["pnl"])
                    closed.append({**new, "corrected": True})
        return closed

    def resolve_expired(self, price_lookup) -> list[dict[str, Any]]:
        """Paper : clôture à l'expiration. Démo/réel : repli si le broker n'a rien renvoyé après 90 s."""
        now = time.time()
        closed = []
        for t in self.db.open_trades():
            grace = 1 if t["mode"] == "paper" else 90
            if now < t["expires_at"] + grace:
                continue
            price = self.current_price(t["asset"]) or price_lookup(t["asset"])
            if price is None:
                if now > t["expires_at"] + 600:
                    self.db.update_trade(t["id"], closed_at=now, result="draw", pnl=0.0)
                continue
            if t["mode"] != "paper":
                log.warning("Trade %s #%s : pas de résultat Pocket Option, clôture estimée sur le prix local",
                            t["mode"], t["id"])
            closed.append(self._settle(t, price))
        return closed
