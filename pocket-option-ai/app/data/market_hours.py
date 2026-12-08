"""Horaires de marché des actifs non-OTC (les OTC sont ouverts 24/7)."""
from __future__ import annotations

from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
PARIS = ZoneInfo("Europe/Paris")
CRYPTO = {"BTC", "ETH", "LTC", "XRP", "SOL", "DOGE", "BNB", "ADA", "DOT", "LINK", "TRX", "AVAX", "MATIC"}


def asset_class(asset: str, yahoo_symbol: str | None = None) -> str:
    a = asset.upper().replace("_OTC", "")
    ys = (yahoo_symbol or "").upper()
    if ys.endswith("-USD") or any(a.startswith(c) for c in CRYPTO):
        return "crypto"
    if ys in {"^GSPC", "^IXIC", "^DJI"} or a in {"SP500", "NASUSD", "DJI30"}:
        return "index_us"
    if ys in {"^FCHI", "^GDAXI", "^FTSE", "^STOXX50E"} or a in {"F40EUR", "D30EUR", "100GBP", "E50EUR"}:
        return "index_eu"
    if a.startswith("#") or (ys and ys.isalpha() and len(ys) <= 5 and "=" not in ys):
        return "stock_us"
    if ys.endswith("=F") or a.startswith(("XAU", "XAG", "UKBRENT", "USCRUDE", "XNG", "XPT", "XPD")):
        return "commodity"
    return "forex"


def is_market_open(asset: str, yahoo_symbol: str | None = None, now: datetime | None = None) -> tuple[bool, str]:
    """Renvoie (ouvert, explication). Les jours fériés ne sont pas gérés : la fraîcheur
    des données Yahoo sert de second garde-fou (pas de nouvelles bougies -> NO TRADE)."""
    if asset.lower().endswith("_otc"):
        return True, "OTC 24/7"
    now = now or datetime.now(timezone.utc)
    cls = asset_class(asset, yahoo_symbol)
    if cls == "crypto":
        return True, "Crypto 24/7"
    if cls in ("forex", "commodity"):
        ny = now.astimezone(NY)
        wd, t = ny.weekday(), ny.time()
        # forex : dim 17:00 NY -> ven 17:00 NY
        if wd == 5 or (wd == 4 and t >= dtime(17, 0)) or (wd == 6 and t < dtime(17, 0)):
            return False, "Marché forex fermé (week-end)"
        if cls == "commodity" and dtime(17, 0) <= t < dtime(18, 0):
            return False, "Pause quotidienne des futures (17h-18h NY)"
        return True, "Séance ouverte"
    if cls in ("index_us", "stock_us"):
        ny = now.astimezone(NY)
        if ny.weekday() >= 5:
            return False, "Bourse US fermée (week-end)"
        if not (dtime(9, 30) <= ny.time() < dtime(16, 0)):
            return False, "Hors séance US (9h30-16h NY)"
        return True, "Séance US ouverte"
    if cls == "index_eu":
        pa = now.astimezone(PARIS)
        if pa.weekday() >= 5:
            return False, "Bourse européenne fermée (week-end)"
        if not (dtime(9, 0) <= pa.time() < dtime(17, 30)):
            return False, "Hors séance Europe (9h-17h30 Paris)"
        return True, "Séance Europe ouverte"
    return True, "Inconnu"
