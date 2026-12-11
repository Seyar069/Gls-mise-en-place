"""Gestion des risques : les options binaires n'ont pas de stop-loss natif,
toutes les protections sont donc appliquées ici avant chaque trade."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .config import RiskSettings
from .db import Database


@dataclass
class RiskDecision:
    allowed: bool
    stake: float = 0.0
    reasons: list[str] = field(default_factory=list)


def day_start(tz: str, now: float | None = None) -> float:
    z = ZoneInfo(tz)
    d = datetime.fromtimestamp(now or time.time(), z)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def equity_stats(trades: list[dict[str, Any]], start: float = 0.0) -> dict[str, Any]:
    closed = [t for t in trades if t.get("result")]
    wins = [t for t in closed if t["result"] == "win"]
    losses = [t for t in closed if t["result"] == "loss"]
    gross_win = sum(t["pnl"] or 0 for t in wins)
    gross_loss = -sum(t["pnl"] or 0 for t in losses)
    eq, peak, max_dd, max_dd_pct, curve = start, start, 0.0, 0.0, []
    for t in closed:
        eq += t["pnl"] or 0
        peak = max(peak, eq)
        dd = peak - eq
        max_dd = max(max_dd, dd)
        if peak > 0:
            max_dd_pct = max(max_dd_pct, dd / peak * 100)
        curve.append({"time": int(t.get("closed_at") or t["expires_at"]), "equity": round(eq, 2)})
    decided = len(wins) + len(losses)
    return {
        "trades": len(closed), "wins": len(wins), "losses": len(losses),
        "draws": len(closed) - decided,
        "win_rate": round(len(wins) / decided * 100, 2) if decided else None,
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else (None if not wins else float("inf")),
        "net_pnl": round(gross_win - gross_loss, 2),
        "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round(max_dd_pct, 2),
        "equity_curve": curve,
    }


def performance(trades: list[dict[str, Any]], start: float = 0.0) -> dict[str, Any]:
    """Statistiques globales et séparées OTC / marché réel."""
    def fix(d: dict[str, Any]) -> dict[str, Any]:
        if d["profit_factor"] == float("inf"):
            d["profit_factor"] = "∞"
        return d
    return {
        "all": fix(equity_stats(trades, start)),
        "otc": fix(equity_stats([t for t in trades if t["kind"] == "otc"], start)),
        "real": fix(equity_stats([t for t in trades if t["kind"] == "real"], start)),
    }


class RiskManager:
    def __init__(self, db: Database, tz: str = "Europe/Paris"):
        self.db = db
        self.tz = tz

    def balance(self, mode: str, broker_balance: float | None, cfg: RiskSettings) -> float:
        if mode == "paper":
            pnl = sum(t["pnl"] or 0 for t in self.db.trades(mode="paper") if t["result"])
            return cfg.paper_start_balance + pnl
        return broker_balance or 0.0

    def reset_drawdown(self, mode: str = "real") -> None:
        """Le mode safe mesure la baisse DEPUIS la dernière confirmation du trading réel : sinon une
        ancienne baisse (ou un dépôt entre-temps) le déclencherait pour toujours."""
        self.db.set_setting(f"drawdown_since_{mode}", time.time())

    def status(self, mode: str, broker_balance: float | None, cfg: RiskSettings) -> dict[str, Any]:
        now = time.time()
        today = self.db.trades(since=day_start(self.tz, now), mode=mode)
        closed_today = [t for t in today if t["result"]]
        pnl_today = sum(t["pnl"] or 0 for t in closed_today)
        bal = self.balance(mode, broker_balance, cfg)
        start_bal = bal - pnl_today
        loss_limit = start_bal * cfg.daily_loss_limit_pct / 100
        all_mode = self.db.trades(mode=mode)
        # série de pertes comptée sur les derniers trades fermés, même d'un jour sur l'autre (usage non-stop)
        streak = 0
        last_loss_at = None
        for t in reversed([t for t in all_mode if t["result"]]):
            if t["result"] == "loss":
                streak += 1
                last_loss_at = last_loss_at or (t["closed_at"] or t["expires_at"])
            elif t["result"] == "win":
                break
        paused_until = None
        if streak >= cfg.max_consecutive_losses and last_loss_at:
            until = last_loss_at + cfg.pause_minutes * 60
            if until > now:
                paused_until = until
        since = float(self.db.get_setting(f"drawdown_since_{mode}") or 0)
        window = [t for t in all_mode if t["opened_at"] >= since]
        if mode == "paper":
            base = cfg.paper_start_balance + sum(t["pnl"] or 0 for t in all_mode if t["result"] and t["opened_at"] < since)
        else:
            base = max(0.0, bal - sum(t["pnl"] or 0 for t in window if t["result"]))
        dd = 0.0
        if window:  # baisse ACTUELLE depuis le plus haut atteint (pas le pire creux passé)
            eq = peak = base
            for t in window:
                if t["result"]:
                    eq += t["pnl"] or 0
                    peak = max(peak, eq)
            dd = round((peak - eq) / peak * 100, 2) if peak > 0 else 0.0
        return {
            "mode": mode, "balance": round(bal, 2), "start_of_day_balance": round(start_bal, 2),
            "pnl_today": round(pnl_today, 2), "loss_limit": round(loss_limit, 2),
            "loss_limit_reached": -pnl_today >= loss_limit > 0,
            "trades_today": len(today), "max_trades": cfg.max_trades_per_day,
            "consecutive_losses": streak, "paused_until": paused_until,
            "open_trades": len([t for t in today if not t["result"]]),
            "drawdown_pct": dd, "safe_mode_triggered": mode == "real" and dd >= cfg.safe_mode_drawdown_pct,
        }

    def check(self, *, mode: str, asset: str, payout: float | None, confidence: float,
              min_confidence: float, broker_balance: float | None, cfg: RiskSettings,
              data_blocked: str | None = None) -> RiskDecision:
        st = self.status(mode, broker_balance, cfg)
        reasons: list[str] = []
        if data_blocked:
            reasons.append(f"Données : {data_blocked}")
        if payout is None:
            reasons.append("Payout inconnu")
        elif payout < cfg.min_payout:
            reasons.append(f"Payout {payout:.0f}% < minimum {cfg.min_payout:.0f}%")
        if confidence < min_confidence:
            reasons.append(f"Confiance {confidence:.1f} < {min_confidence:.0f}")
        if st["loss_limit_reached"]:
            reasons.append(f"Limite de perte quotidienne atteinte ({st['pnl_today']} / -{st['loss_limit']})")
        if st["trades_today"] >= cfg.max_trades_per_day:
            reasons.append(f"Nombre max de trades atteint ({cfg.max_trades_per_day})")
        if st["paused_until"]:
            mins = (st["paused_until"] - time.time()) / 60
            reasons.append(f"Pause après {st['consecutive_losses']} pertes consécutives ({mins:.0f} min restantes)")
        if st["safe_mode_triggered"]:
            reasons.append(f"Mode safe : drawdown {st['drawdown_pct']:.1f}% ≥ {cfg.safe_mode_drawdown_pct}%")
        if any(t["asset"] == asset and not t["result"] for t in self.db.open_trades()):
            reasons.append("Un trade est déjà ouvert sur cet actif")

        bal = st["balance"]
        stake = cfg.stake_fixed if cfg.stake_mode == "fixed" else bal * cfg.stake_percent / 100
        remaining = st["loss_limit"] + st["pnl_today"]  # perte encore autorisée aujourd'hui
        stake = min(stake, remaining) if remaining > 0 else stake
        stake = round(max(1.0, stake), 2)
        if stake > bal:
            reasons.append(f"Solde insuffisant ({bal})")
        return RiskDecision(not reasons, stake, reasons)
