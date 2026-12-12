"""Ajoute des paires à la liste surveillée de l'application en cours d'exécution.

Usage (application lancée, dans une autre session Termux) :
    python tools/ajouter_paires.py CADJPY_otc EURHUF_otc
    python tools/ajouter_paires.py --payout 80     # toutes les paires OTC à 80 % ou plus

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


args = sys.argv[1:]  # sans paire : la liste est seulement nettoyée de ses doublons
min_pay = None
if "--payout" in args:
    i = args.index("--payout")
    try:
        min_pay = float(args[i + 1])
    except (IndexError, ValueError):
        raise SystemExit("Indiquez un payout après --payout, par exemple : --payout 80")
    args = args[:i] + args[i + 2:]
wanted = list(args)

try:
    s = call("GET", "/api/settings")
    assets = {a["symbol"]: a for a in call("GET", "/api/assets?filter=all")}
except urllib.error.URLError as e:
    raise SystemExit(f"Application injoignable ({e}). Lancez d'abord : python -m app.main")

by_lower = {k.lower(): k for k in assets}
if min_pay is not None:
    pool = sorted((a for a in assets.values() if a.get("is_otc") and a.get("payout") is not None
                   and a["payout"] >= min_pay and a.get("po_active") is not False),
                  key=lambda a: -a["payout"])
    wanted += [a["symbol"] for a in pool]
    print(f"Paires OTC à {min_pay:g} % ou plus chez Pocket Option : {len(pool)}")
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
        if min_pay is None:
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

print(f"Paires surveillées ({len(s['trading']['watchlist'])}) :", ", ".join(s["trading"]["watchlist"]))
if len(s["trading"]["watchlist"]) > 30:
    print("Attention : plus de 30 paires, chaque tour d'analyse et de validation sera nettement plus long.")
print("Mode :", s["trading"]["mode"], "· auto-trade :", "oui" if s["trading"]["auto_trade"] else "non")
