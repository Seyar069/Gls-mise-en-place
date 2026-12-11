"""Applique les réglages de risque conseillés à l'application en cours d'exécution.

Usage (application lancée, dans une autre session Termux) :
    python tools/reglages_conseilles.py
"""
import json
import os
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/api/settings"

RISK = {
    "stake_fixed": 1,
    "max_consecutive_losses": 3,
    "pause_minutes": 30,
    "safe_mode_drawdown_pct": 30,
    "validation_min_trades": 25,
    "validation_margin_pct": 2,
    "validation_live_trades": 10,
    "min_payout": 80,
}
ADD = ["AUDUSD_otc", "NZDUSD_otc", "EURJPY_otc", "GBPJPY_otc", "CHFJPY_otc", "EURNZD_otc"]
REMOVE = ["GBPUSD_otc"]


def token() -> str:
    tok = os.getenv("APP_API_TOKEN", "")
    env = os.path.join(os.path.dirname(__file__), "..", ".env")
    if not tok and os.path.exists(env):
        for line in open(env, encoding="utf-8"):
            if line.strip().startswith("APP_API_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip('"').strip("'")
    return tok


def call(method: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(URL, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", "X-API-Token": token()})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


try:
    s = call("GET")
except urllib.error.URLError as e:
    raise SystemExit(f"Application injoignable ({e}). Lancez d'abord : python -m app.main")

before = {k: s["risk"].get(k) for k in RISK}
s["risk"].update(RISK)
wl = [a for a in s["trading"]["watchlist"] if a not in REMOVE]
wl += [a for a in ADD if a not in wl]
s["trading"]["watchlist"] = wl

try:
    s = call("PUT", s)
except urllib.error.HTTPError as e:
    msg = e.read().decode(errors="replace")[:300]
    raise SystemExit(f"Réglages refusés ({e.code}) : {msg}\n"
                     "En mode RÉEL, confirmez d'abord le trading réel dans l'application, puis relancez.")

print("Réglages appliqués :")
for k, v in RISK.items():
    print(f"  {k:28} {before[k]!s:>6} -> {s['risk'][k]}")
print("Paires surveillées :", ", ".join(s["trading"]["watchlist"]))
print("Mode :", s["trading"]["mode"], "· auto-trade :", "oui" if s["trading"]["auto_trade"] else "non")
