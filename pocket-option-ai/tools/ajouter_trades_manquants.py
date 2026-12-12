"""Ajoute dans le journal les 2 trades réels du 12/12 exécutés par Pocket Option mais non
enregistrés par l'application (bug « 'list' object has no attribute 'get' », corrigé en 45a568d).

Heures = heure locale du téléphone (celle des journaux). Sans effet si déjà présents.
Usage : python tools/ajouter_trades_manquants.py
"""
import os
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def db_path() -> Path:
    p = os.getenv("APP_DB_PATH")
    env = ROOT / ".env"
    if not p and env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("APP_DB_PATH="):
                p = line.split("=", 1)[1].strip().strip('"\'')
    p = Path(p or "data/trading.db")
    return p if p.is_absolute() else ROOT / p


# (ouverture locale, actif, sens, durée min, mise, payout %, résultat, PnL)
MISSING = [
    ("2026-12-12 01:14:23", "AUDNZD_otc", "PUT", 3, 1.0, 92.0, "loss", -1.0),
    ("2026-12-12 01:15:15", "AUDNZD_otc", "PUT", 3, 1.0, 92.0, "loss", -1.0),
]

con = sqlite3.connect(db_path(), timeout=30)
added = 0
for when, asset, direction, exp, amount, payout, result, pnl in MISSING:
    opened = time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S"))
    dup = con.execute("SELECT id FROM trades WHERE mode='real' AND asset=? AND abs(opened_at-?)<20",
                      (asset, opened)).fetchone()
    if dup:
        print(f"{when} {asset} : déjà présent (trade #{dup[0]}), ignoré")
        continue
    con.execute(
        "INSERT INTO trades(opened_at, expires_at, closed_at, asset, kind, source, mode, direction,"
        " expiry_min, amount, payout, result, pnl) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (opened, opened + exp * 60, opened + exp * 60, asset, "otc", "pocket_option", "real",
         direction, exp, amount, payout, result, pnl))
    added += 1
    print(f"{when} {asset} {direction} {exp} min {amount:.2f} € : ajouté ({result} {pnl:+.2f})")
con.commit()
print(f"{added} trade(s) ajouté(s). Rechargez la page Chrome pour voir le journal à jour.")
