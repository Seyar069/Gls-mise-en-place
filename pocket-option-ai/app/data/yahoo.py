"""Données de marché réelles via Yahoo Finance (yfinance), avec cache et rate-limit.

- Historique 1 min limité (~7 jours) : on demande period="5d".
- Polling minimum 15 s par (symbole, intervalle) ; backoff exponentiel en cas d'erreur.
- Cache mémoire + SQLite pour limiter les requêtes et permettre le backtest hors ligne.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field

import pandas as pd

from ..db import Database

log = logging.getLogger("yahoo")

# intervalle de bougie (s) -> (intervalle yfinance, période demandée, rééchantillonnage)
INTERVALS = {
    60: ("1m", "5d", None),
    180: ("1m", "5d", "3min"),
    300: ("5m", "1mo", None),
    900: ("15m", "1mo", None),
    1800: ("30m", "1mo", None),
    3600: ("60m", "3mo", None),
}


@dataclass
class FetchState:
    df: pd.DataFrame = field(default_factory=pd.DataFrame)
    fetched_at: float = 0.0
    errors: int = 0
    next_allowed: float = 0.0
    last_error: str | None = None


def _epoch_s(idx: pd.DatetimeIndex):
    """Epoch en secondes, quelle que soit la résolution interne (ns, us… selon la version de pandas)."""
    return ((idx - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).astype("int64").values


def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """DataFrame yfinance -> colonnes time/open/high/low/close/volume (time = epoch s, début de bougie)."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    df = raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)
    idx = pd.to_datetime(df.index, utc=True)
    out = pd.DataFrame({
        "time": _epoch_s(idx),
        "open": df["open"].astype(float).values,
        "high": df["high"].astype(float).values,
        "low": df["low"].astype(float).values,
        "close": df["close"].astype(float).values,
        "volume": df.get("volume", pd.Series(0, index=df.index)).fillna(0).astype(float).values,
    })
    return out.dropna(subset=["close"]).drop_duplicates("time").sort_values("time").reset_index(drop=True)


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df.empty:
        return df
    d = df.set_index(pd.to_datetime(df["time"], unit="s", utc=True))
    r = d.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    ).dropna(subset=["close"])
    r.insert(0, "time", _epoch_s(r.index))
    return r.reset_index(drop=True)


CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


def parse_chart_json(data: dict) -> pd.DataFrame:
    """Réponse de l'API chart Yahoo -> DataFrame au format yfinance (Open/High/Low/Close/Volume)."""
    chart = (data or {}).get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(f"Yahoo : {chart['error'].get('description') or chart['error']}")
    result = (chart.get("result") or [None])[0]
    if not result or not result.get("timestamp"):
        return pd.DataFrame()
    q = result["indicators"]["quote"][0]
    idx = pd.to_datetime(result["timestamp"], unit="s", utc=True)
    return pd.DataFrame({"Open": q.get("open"), "High": q.get("high"), "Low": q.get("low"),
                         "Close": q.get("close"), "Volume": q.get("volume")}, index=idx)


class RateLimited(RuntimeError):
    """Yahoo a répondu 429 : on suspend TOUTES les requêtes Yahoo un moment."""


_UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/131.0 Mobile Safari/537.36")
_session: dict = {"client": None, "crumb": None}
_session_lock = threading.Lock()


def _yahoo_client():
    """Client HTTP avec cookie de session Yahoo + « crumb » (exigés pour éviter les 429)."""
    import httpx

    with _session_lock:
        if _session["client"] is None:
            c = httpx.Client(headers={"User-Agent": _UA, "Accept": "application/json,text/html,*/*",
                                      "Accept-Language": "en-US,en;q=0.9"},
                             timeout=15, follow_redirects=True)
            for url in ("https://fc.yahoo.com", "https://finance.yahoo.com/"):
                try:
                    c.get(url)  # dépose le cookie de session (la réponse elle-même importe peu)
                except httpx.HTTPError:
                    pass
            crumb = None
            try:
                r = c.get("https://query1.finance.yahoo.com/v1/test/getcrumb")
                if r.status_code == 200 and r.text and "<" not in r.text and len(r.text) < 64:
                    crumb = r.text.strip()
            except httpx.HTTPError:
                pass
            _session["client"], _session["crumb"] = c, crumb
        return _session["client"], _session["crumb"]


def _reset_session() -> None:
    with _session_lock:
        if _session["client"] is not None:
            _session["client"].close()
        _session["client"] = _session["crumb"] = None


def download_chart_api(symbol: str, interval: str, period: str) -> pd.DataFrame:
    """Repli sans yfinance : appel direct de l'API chart de Yahoo (cookie + crumb, query1 puis query2)."""
    client, crumb = _yahoo_client()
    params = {"interval": interval, "range": period, "includePrePost": "false"}
    if crumb:
        params["crumb"] = crumb
    last = None
    for host in ("query1", "query2"):
        r = client.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}", params=params)
        if r.status_code == 429:
            last = r
            continue
        if r.status_code in (401, 403):
            _reset_session()  # cookie/crumb périmé : on en reprendra un neuf
        r.raise_for_status()
        return parse_chart_json(r.json())
    _reset_session()
    raise RateLimited(f"Yahoo refuse les requêtes (429) — {last.request.url.host if last else ''}")


class YahooFeed:
    def __init__(self, db: Database | None = None, min_poll_s: int = 15):
        self.db = db
        self.min_poll_s = max(15, min_poll_s)
        self._state: dict[tuple[str, int], FetchState] = {}
        self.cooldown_until = 0.0  # pause globale après un 429
        self._rate_hits = 0
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}

    def _download(self, symbol: str, interval: str, period: str) -> pd.DataFrame:
        try:
            import yfinance as yf  # import paresseux (lent)
        except ImportError:  # ex. Termux/Android où yfinance ne s'installe pas
            return download_chart_api(symbol, interval, period)
        return yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False,
                                         prepost=False, raise_errors=True)

    async def candles(self, symbol: str, timeframe_s: int, poll_s: int | None = None) -> tuple[pd.DataFrame, FetchState]:
        """Renvoie les bougies (en cache si récentes) et l'état de la récupération."""
        if timeframe_s not in INTERVALS:
            raise ValueError(f"Intervalle non supporté par Yahoo : {timeframe_s}s")
        key = (symbol, timeframe_s)
        st = self._state.setdefault(key, FetchState())
        lock = self._locks.setdefault(key, asyncio.Lock())
        poll = max(self.min_poll_s, poll_s or self.min_poll_s)
        async with lock:
            now = time.time()
            if now - st.fetched_at < poll or now < st.next_allowed:
                return st.df, st
            if now < self.cooldown_until:
                st.last_error = f"Yahoo en pause (rate-limit) encore {self.cooldown_until - now:.0f}s"
                return st.df, st
            interval, period, rule = INTERVALS[timeframe_s]
            try:
                raw = await asyncio.to_thread(self._download, symbol, interval, period)
                df = normalize(raw)
                if df.empty:
                    raise RuntimeError("réponse vide (symbole invalide, marché fermé ou rate-limit)")
                if self.db is not None:
                    await asyncio.to_thread(self.db.cache_candles, symbol, interval, df)
                if rule:
                    df = resample(df, rule)
                st.df, st.fetched_at, st.errors, st.last_error = df, now, 0, None
                self._rate_hits = 0
            except RateLimited as e:
                self._rate_hits += 1
                pause = min(1800, 60 * 2 ** min(self._rate_hits - 1, 5))
                self.cooldown_until = now + pause
                st.last_error = str(e)
                log.warning("%s : toutes les requêtes Yahoo sont suspendues %ss", e, pause)
                self._fallback_cache(st, symbol, interval, rule, now)
            except Exception as e:  # réseau, rate-limit (429), symbole inconnu…
                st.errors += 1
                st.last_error = str(e)[:200]
                backoff = min(900, self.min_poll_s * 2 ** min(st.errors, 6))
                st.next_allowed = now + backoff
                log.warning("Yahoo %s %s : %s (nouvel essai dans %ss)", symbol, interval, e, backoff)
                self._fallback_cache(st, symbol, interval, rule, now)
            return st.df, st

    def _fallback_cache(self, st: FetchState, symbol: str, interval: str, rule: str | None, now: float) -> None:
        if st.df.empty and self.db is not None:  # repli sur le cache SQLite
            cached = self.db.cached_candles(symbol, interval, int(now) - 8 * 86400)
            st.df = resample(cached, rule) if rule else cached

    @staticmethod
    def data_age_s(df: pd.DataFrame, timeframe_s: int) -> float | None:
        """Âge de la dernière donnée = maintenant - fin de la dernière bougie connue."""
        if df is None or df.empty:
            return None
        last_start = int(df["time"].iloc[-1])
        # la dernière bougie Yahoo est souvent la bougie en cours : sa "fraîcheur" = son début
        return max(0.0, time.time() - last_start - min(timeframe_s, 60))

    async def history(self, symbol: str, timeframe_s: int) -> pd.DataFrame:
        """Historique complet pour backtest/entraînement (ignore la limite de polling si vide)."""
        df, _ = await self.candles(symbol, timeframe_s)
        return df
