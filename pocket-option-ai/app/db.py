"""Persistance SQLite : réglages, signaux, trades, cache de bougies Yahoo."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    asset TEXT NOT NULL,
    kind TEXT NOT NULL,          -- otc | real
    source TEXT NOT NULL,        -- pocket_option | yahoo
    direction TEXT NOT NULL,     -- CALL | PUT | NO TRADE
    expiry_min INTEGER NOT NULL,
    timeframe_s INTEGER NOT NULL,
    score REAL NOT NULL,
    confidence REAL NOT NULL,
    payout REAL,
    price REAL,
    regime TEXT,
    aligned INTEGER,
    reasons TEXT,                -- JSON list
    details TEXT                 -- JSON dict
);
CREATE INDEX IF NOT EXISTS idx_signals_ts ON signals(ts);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id INTEGER,
    opened_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    closed_at REAL,
    asset TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    mode TEXT NOT NULL,          -- paper | demo | real
    direction TEXT NOT NULL,
    expiry_min INTEGER NOT NULL,
    amount REAL NOT NULL,
    payout REAL NOT NULL,
    confidence REAL,
    entry_price REAL,
    exit_price REAL,
    result TEXT,                 -- win | loss | draw | NULL (ouvert)
    pnl REAL,
    broker_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_trades_opened ON trades(opened_at);
CREATE TABLE IF NOT EXISTS candle_cache (
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    time INTEGER NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (symbol, interval, time)
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)

    # -- helpers -----------------------------------------------------------
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # -- settings ----------------------------------------------------------
    def get_setting(self, key: str) -> Any | None:
        rows = self.query("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else None

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    # -- signals -----------------------------------------------------------
    def insert_signal(self, s: dict[str, Any]) -> int:
        cur = self.execute(
            """INSERT INTO signals(ts,asset,kind,source,direction,expiry_min,timeframe_s,score,
               confidence,payout,price,regime,aligned,reasons,details)
               VALUES(:ts,:asset,:kind,:source,:direction,:expiry_min,:timeframe_s,:score,
               :confidence,:payout,:price,:regime,:aligned,:reasons,:details)""",
            {
                **s,
                "reasons": json.dumps(s.get("reasons", []), ensure_ascii=False),
                "details": json.dumps(s.get("details", {}), ensure_ascii=False, default=float),
            },
        )
        return int(cur.lastrowid)

    def recent_signals(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.query("SELECT * FROM signals ORDER BY ts DESC LIMIT ?", (limit,))
        for r in rows:
            r["reasons"] = json.loads(r["reasons"] or "[]")
            r["details"] = json.loads(r["details"] or "{}")
        return rows

    # -- trades ------------------------------------------------------------
    def insert_trade(self, t: dict[str, Any]) -> int:
        cols = ",".join(t.keys())
        ph = ",".join(f":{k}" for k in t)
        return int(self.execute(f"INSERT INTO trades({cols}) VALUES({ph})", t).lastrowid)

    def update_trade(self, trade_id: int, **fields: Any) -> None:
        sets = ",".join(f"{k}=:{k}" for k in fields)
        self.execute(f"UPDATE trades SET {sets} WHERE id=:id", {**fields, "id": trade_id})

    def delete_trade(self, trade_id: int) -> None:
        self.execute("DELETE FROM trades WHERE id=?", (trade_id,))

    def get_trade(self, trade_id: int) -> dict[str, Any] | None:
        rows = self.query("SELECT * FROM trades WHERE id=?", (trade_id,))
        return rows[0] if rows else None

    def trades(self, since: float = 0, mode: str | None = None, limit: int = 10000) -> list[dict[str, Any]]:
        sql = "SELECT * FROM trades WHERE opened_at >= ?"
        params: list[Any] = [since]
        if mode:
            sql += " AND mode = ?"
            params.append(mode)
        sql += " ORDER BY opened_at ASC LIMIT ?"
        params.append(limit)
        return self.query(sql, tuple(params))

    def open_trades(self) -> list[dict[str, Any]]:
        return self.query("SELECT * FROM trades WHERE result IS NULL ORDER BY expires_at ASC")

    # -- candle cache (Yahoo uniquement : jamais de données OTC ici) -------
    def cache_candles(self, symbol: str, interval: str, df: pd.DataFrame) -> None:
        if df.empty:
            return
        rows = [
            (symbol, interval, int(r.time), r.open, r.high, r.low, r.close, r.volume)
            for r in df.itertuples(index=False)
        ]
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO candle_cache VALUES(?,?,?,?,?,?,?,?)", rows
            )

    def cached_candles(self, symbol: str, interval: str, since: int = 0) -> pd.DataFrame:
        rows = self.query(
            "SELECT time,open,high,low,close,volume FROM candle_cache "
            "WHERE symbol=? AND interval=? AND time>=? ORDER BY time",
            (symbol, interval, since),
        )
        return pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])

    def prune_cache(self, older_than_days: int = 60) -> None:
        self.execute("DELETE FROM candle_cache WHERE time < ?", (int(time.time()) - older_than_days * 86400,))

    # -- web push ----------------------------------------------------------
    def save_push_subscription(self, sub: dict[str, Any]) -> None:
        self.execute(
            "INSERT OR REPLACE INTO push_subscriptions VALUES(?,?)", (sub["endpoint"], json.dumps(sub))
        )

    def push_subscriptions(self) -> list[dict[str, Any]]:
        return [json.loads(r["data"]) for r in self.query("SELECT data FROM push_subscriptions")]

    def delete_push_subscription(self, endpoint: str) -> None:
        self.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))
