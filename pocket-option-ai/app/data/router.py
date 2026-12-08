"""Routeur de source de données.

  actif "*_otc"  -> flux Pocket Option (synthétique, propre au broker)
  sinon          -> Yahoo Finance (marché réel)

Les deux sources ne sont jamais combinées dans un même calcul : le prix Pocket Option
d'un actif non-OTC sert UNIQUEMENT au contrôle de cohérence.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from .candles import CandleStore
from .market_hours import is_market_open
from .yahoo import YahooFeed


def closed(df: pd.DataFrame, tf: int) -> pd.DataFrame:
    """Retire la bougie en cours de formation."""
    if df is None or df.empty:
        return df
    if int(df["time"].iloc[-1]) + tf > time.time():
        return df.iloc[:-1]
    return df


def is_otc(asset: str) -> bool:
    return asset.lower().endswith("_otc")


def kind_of(asset: str) -> str:
    return "otc" if is_otc(asset) else "real"


@dataclass
class MarketSnapshot:
    asset: str
    kind: str
    source: str  # pocket_option | yahoo
    timeframe_s: int
    df: pd.DataFrame
    higher: pd.DataFrame | None
    last_update: float | None = None
    age_s: float | None = None
    market_open: bool = True
    market_note: str = ""
    yahoo_symbol: str | None = None
    po_price: float | None = None
    yahoo_price: float | None = None
    deviation_pct: float | None = None
    warnings: list[str] = field(default_factory=list)
    blocked: str | None = None  # raison de NO TRADE forcé
    yahoo_unavailable: bool = False  # Yahoo vide, en erreur ou trop ancien
    fallback: bool = False  # données Pocket Option utilisées à la place de Yahoo

    def meta(self) -> dict[str, Any]:
        return {
            "asset": self.asset, "kind": self.kind, "source": self.source, "timeframe_s": self.timeframe_s,
            "last_update": self.last_update, "age_s": None if self.age_s is None else round(self.age_s, 1),
            "market_open": self.market_open, "market_note": self.market_note,
            "yahoo_symbol": self.yahoo_symbol, "po_price": self.po_price, "yahoo_price": self.yahoo_price,
            "deviation_pct": None if self.deviation_pct is None else round(self.deviation_pct, 4),
            "warnings": self.warnings, "blocked": self.blocked, "bars": len(self.df),
            "fallback": self.fallback,
        }


class DataRouter:
    def __init__(self, store: CandleStore, yahoo: YahooFeed):
        self.store = store
        self.yahoo = yahoo

    async def snapshot(self, asset: str, timeframe_s: int, higher_tf_s: int | None, *,
                       symbol_map: dict[str, str], max_age_s: int, max_dev_pct: float,
                       yahoo_poll_s: int = 30, lookback: int = 300,
                       fallback_po: bool = False) -> MarketSnapshot:
        if is_otc(asset):
            return self._otc(asset, timeframe_s, higher_tf_s, max_age_s, lookback)
        snap = await self._real(asset, timeframe_s, higher_tf_s, symbol_map, max_age_s, max_dev_pct,
                                yahoo_poll_s, lookback)
        if fallback_po and snap.market_open and snap.yahoo_unavailable:
            return self._po_fallback(snap, timeframe_s, higher_tf_s, max_age_s, lookback)
        return snap

    def _po_fallback(self, snap: MarketSnapshot, tf: int, htf: int | None, max_age_s: int,
                     lookback: int) -> MarketSnapshot:
        """Yahoo indisponible : on analyse l'actif réel avec les prix Pocket Option.
        La source est clairement indiquée ; le contrôle de cohérence Yahoo/PO est alors impossible."""
        po = self._otc(snap.asset, tf, htf, max_age_s, lookback)
        if po.df.empty or po.blocked:
            return snap  # pas de données PO non plus : on garde le diagnostic Yahoo
        po.kind = "real"
        po.yahoo_symbol = snap.yahoo_symbol
        po.market_open, po.market_note = snap.market_open, snap.market_note
        po.warnings = [w for w in snap.warnings if w.startswith("Yahoo")] + [
            "Repli Pocket Option : Yahoo indisponible, cohérence Yahoo/PO non vérifiée"]
        po.fallback = True
        return po

    def _otc(self, asset: str, tf: int, htf: int | None, max_age_s: int, lookback: int) -> MarketSnapshot:
        df = self.store.candles(asset, tf, n=lookback, closed_only=True)
        higher = self.store.candles(asset, htf, n=200, closed_only=True) if htf else None
        last = self.store.last_price(asset)
        snap = MarketSnapshot(asset, "otc", "pocket_option", tf, df, higher,
                              last_update=last[0] if last else None, market_note="OTC 24/7",
                              po_price=last[1] if last else None)
        if last:
            snap.age_s = time.time() - last[0]
            if snap.age_s > max_age_s:
                snap.blocked = f"Flux Pocket Option figé depuis {snap.age_s:.0f}s"
        else:
            snap.blocked = "Aucun tick Pocket Option reçu pour cet actif"
        return snap

    async def _real(self, asset: str, tf: int, htf: int | None, symbol_map: dict[str, str],
                    max_age_s: int, max_dev_pct: float, poll: int, lookback: int) -> MarketSnapshot:
        ysym = symbol_map.get(asset) or symbol_map.get(asset.upper())
        empty = pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
        snap = MarketSnapshot(asset, "real", "yahoo", tf, empty, None, yahoo_symbol=ysym)
        is_open, note = is_market_open(asset, ysym)
        snap.market_open, snap.market_note = is_open, note
        if not ysym:
            snap.blocked = f"Aucun symbole Yahoo configuré pour {asset} (table de correspondance)"
            snap.yahoo_unavailable = True
            return snap
        if not is_open:
            snap.blocked = note
            return snap
        df, st = await self.yahoo.candles(ysym, tf, poll)
        # l'analyse ne porte que sur des bougies clôturées (pas de « repaint »)
        snap.df = closed(df, tf).tail(lookback).reset_index(drop=True)
        if htf:
            try:
                h, _ = await self.yahoo.candles(ysym, htf, max(poll, 60))
                snap.higher = closed(h, htf).tail(200).reset_index(drop=True)
            except ValueError:
                snap.higher = None
        if st.last_error:
            snap.warnings.append(f"Yahoo : {st.last_error}")
        if df.empty:
            snap.blocked = "Aucune donnée Yahoo disponible"
            snap.yahoo_unavailable = True
            return snap
        snap.last_update = st.fetched_at or None
        snap.age_s = self.yahoo.data_age_s(df, tf)
        snap.yahoo_price = float(df["close"].iloc[-1])
        if snap.age_s is not None and snap.age_s > max_age_s:
            snap.blocked = f"Donnée Yahoo trop ancienne ({snap.age_s:.0f}s > {max_age_s}s)"
            snap.yahoo_unavailable = True
        # contrôle de cohérence avec le prix affiché par Pocket Option (même actif non-OTC)
        po = self.store.last_price(asset)
        if po and time.time() - po[0] < 120:
            snap.po_price = po[1]
            snap.deviation_pct = abs(snap.yahoo_price - po[1]) / po[1] * 100
            if snap.deviation_pct > max_dev_pct:
                msg = f"Écart Yahoo/Pocket Option {snap.deviation_pct:.3f}% > {max_dev_pct}%"
                snap.warnings.append(msg)
                snap.blocked = snap.blocked or msg
        else:
            snap.warnings.append("Prix Pocket Option indisponible : cohérence non vérifiée")
        return snap
