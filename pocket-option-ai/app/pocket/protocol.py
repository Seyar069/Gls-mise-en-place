"""Décodage du protocole socket.io (Engine.IO v4) utilisé par Pocket Option.

Trames texte :
  0{...}            open (sid, pingInterval…)
  2 / 3             ping / pong
  40 / 40{"sid"}    connexion au namespace
  41                déconnexion
  42["evt",data]    événement
  451-["evt",{"_placeholder":true,"num":0}]  événement dont la charge utile
                    arrive dans la trame binaire suivante
Les charges utiles binaires sont du JSON UTF-8.

L'API étant non officielle, le parsing est volontairement défensif.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

_BINARY_RE = re.compile(r"^45(\d+)-(.*)$", re.S)


@dataclass
class Frame:
    type: str  # open | ping | pong | connect | disconnect | event | binary_event | error | unknown
    event: str | None = None
    data: Any = None
    attachments: int = 0


def parse_text(msg: str) -> Frame:
    if not msg:
        return Frame("unknown")
    if msg[0] == "0":
        return Frame("open", data=_loads(msg[1:]))
    if msg == "2":
        return Frame("ping")
    if msg == "3":
        return Frame("pong")
    if msg.startswith("40"):
        return Frame("connect", data=_loads(msg[2:]) if len(msg) > 2 else None)
    if msg.startswith("41"):
        return Frame("disconnect")
    if msg.startswith("44"):
        return Frame("error", data=_loads(msg[2:]))
    if msg.startswith("42"):
        arr = _loads(msg[2:])
        if isinstance(arr, list) and arr:
            return Frame("event", event=str(arr[0]), data=arr[1] if len(arr) > 1 else None)
        return Frame("unknown", data=msg)
    m = _BINARY_RE.match(msg)
    if m:
        arr = _loads(m.group(2))
        if isinstance(arr, list) and arr:
            return Frame("binary_event", event=str(arr[0]), data=arr[1] if len(arr) > 1 else None,
                         attachments=int(m.group(1)))
    return Frame("unknown", data=msg)


def parse_binary(payload: bytes) -> Any:
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def encode_event(event: str, data: Any = None) -> str:
    arr = [event] if data is None else [event, data]
    return "42" + json.dumps(arr, separators=(",", ":"))


def auth_message(session: str, uid: int, is_demo: bool, template: dict | None = None) -> str:
    if template:
        # Renvoyer le message du navigateur à l'identique ; seul le compte (démo/réel) change.
        msg = dict(template)
        if "isDemo" in msg:   # format récent : pas d'isDemo, le compte dépend du serveur (démo / réel)
            msg["isDemo"] = 1 if is_demo else 0
        if uid and not msg.get("uid"):
            msg["uid"] = uid
        return encode_event("auth", msg)
    return encode_event("auth", {
        "session": session, "isDemo": 1 if is_demo else 0, "uid": uid, "platform": 2,
        "isFastHistory": True, "isOptimized": True,
    })


def _loads(s: str) -> Any:
    if not s:
        return None
    try:
        return json.loads(s)
    except ValueError:
        return s


# ---------------------------------------------------------------------------
# Interprétation des charges utiles
# ---------------------------------------------------------------------------

def parse_ticks(data: Any) -> list[tuple[str, float, float]]:
    """updateStream : [["EURUSD_otc", 1700000000.123, 1.08123], ...]"""
    out: list[tuple[str, float, float]] = []
    if isinstance(data, list):
        rows = data if data and isinstance(data[0], list) else [data]
        for r in rows:
            if isinstance(r, list) and len(r) >= 3 and isinstance(r[0], str):
                try:
                    out.append((r[0], float(r[1]), float(r[2])))
                except (TypeError, ValueError):
                    continue
    return out


def parse_assets(data: Any) -> list[dict[str, Any]]:
    """updateAssets : liste de tableaux [id, symbole, nom, type, ?, payout, ..., is_active(14), ...]."""
    out: list[dict[str, Any]] = []
    if not isinstance(data, list):
        return out
    for a in data:
        if not isinstance(a, list) or len(a) < 6 or not isinstance(a[1], str):
            continue
        symbol = a[1]
        payout = a[5] if isinstance(a[5], (int, float)) else None
        active = a[14] if len(a) > 14 and isinstance(a[14], bool) else True
        out.append({
            "id": a[0], "symbol": symbol, "name": a[2] if isinstance(a[2], str) else symbol,
            "type": a[3] if isinstance(a[3], str) else "", "payout": payout,
            "is_otc": symbol.lower().endswith("_otc"), "is_active": active,
        })
    return out


def _candle_from(obj: Any) -> dict[str, float] | None:
    if isinstance(obj, dict):
        try:
            return {"time": float(obj.get("time") or obj.get("t")), "open": float(obj["open"]),
                    "high": float(obj["high"]), "low": float(obj["low"]), "close": float(obj["close"]),
                    "volume": float(obj.get("volume", 0) or 0)}
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(obj, list) and len(obj) >= 5:
        # format Pocket Option : [time, open, close, high, low]
        try:
            t, o, c, h, l = (float(x) for x in obj[:5])
            return {"time": t, "open": o, "close": c, "high": max(h, o, c), "low": min(l, o, c), "volume": 0.0}
        except (TypeError, ValueError):
            return None
    return None


def parse_history(data: Any) -> dict[str, Any]:
    """updateHistoryNewFast / loadHistoryPeriod -> {asset, period, index, candles, ticks}."""
    res: dict[str, Any] = {"asset": None, "period": None, "index": None, "candles": [], "ticks": []}
    if not isinstance(data, dict):
        return res
    res["asset"] = data.get("asset")
    res["period"] = data.get("period")
    res["index"] = data.get("index")
    for key in ("candles", "data"):
        for c in data.get(key) or []:
            cd = _candle_from(c)
            if cd:
                res["candles"].append(cd)
                if not res["asset"] and isinstance(c, dict) and c.get("asset"):
                    res["asset"] = c["asset"]
    for h in data.get("history") or []:
        if isinstance(h, list) and len(h) >= 2:
            try:
                res["ticks"].append((float(h[0]), float(h[1])))
            except (TypeError, ValueError):
                continue
    return res
