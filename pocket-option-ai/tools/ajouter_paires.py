"""Ajoute des paires à la liste surveillée de l'application en cours d'exécution.

Usage (application lancée, dans une autre session Termux) :
    python tools/ajouter_paires.py CADJPY_otc EURHUF_otc

Chaque paire est vérifiée dans la liste des actifs de Pocket Option avant l'ajout :
une faute de frappe est signalée au lieu d'être ajoutée.
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"


def token() -> str:
    tok = os.getenv("APP_API_TOKEN", "")
    env = os.path.join(os.path.dirname(__file__), "..", ".env")
    if not tok and os.path.exists(env):
        for line in open(env, encoding="utf-8"):
            if line.strip().startswith("APP_API_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip('"').strip("'")
    return tok


def call(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", "X-API-Token": token()})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


wanted = sys.argv[1:]  # sans paire : la liste est seulement nettoyée de ses doublons

try:
    s = call("GET", "/api/settings")
    assets = {a["symbol"]: a for a in call("GET", "/api/assets?filter=all")}
except urllib.error.URLError as e:
    raise SystemExit(f"Application injoignable ({e}). Lancez d'abord : python -m app.main")

by_lower = {k.lower(): k for k in assets}
wl = list(dict.fromkeys(s["trading"]["watchlist"]))  # doublons retirés, ordre conservé
dupes = len(wl) != len(s["trading"]["watchlist"])
if dupes:
    print("  doublons retirés de la liste")
added = []
for w in wanted:
    sym = by_lower.get(w.lower())
    if not sym or assets[sym].get("payout") is None:
        print(f"  {w} : introuvable chez Pocket Option, non ajoutée")
        continue
    if sym in wl:
        print(f"  {sym} : déjà surveillée (payout {assets[sym]['payout']} %)")
        continue
    wl.append(sym)
    added.append(sym)
    print(f"  {sym} : ajoutée (payout {assets[sym]['payout']} %)")

if added or dupes:
    s["trading"]["watchlist"] = wl
    try:
        s = call("PUT", "/api/settings", s)
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:300]
        raise SystemExit(f"Réglages refusés ({e.code}) : {msg}\n"
                         "En mode RÉEL, confirmez d'abord le trading réel dans l'application, puis relancez.")

print("Paires surveillées :", ", ".join(s["trading"]["watchlist"]))
print("Mode :", s["trading"]["mode"], "· auto-trade :", "oui" if s["trading"]["auto_trade"] else "non")
