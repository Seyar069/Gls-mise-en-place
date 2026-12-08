import time
from datetime import datetime, timezone

import pandas as pd
import pytest

from app.data.candles import CandleStore
from app.data.market_hours import is_market_open
from app.data.router import DataRouter
from app.data.yahoo import FetchState, normalize, resample
from app.analysis.ml import make_dataset, MLModels
from app.backtest import run_backtest
from app.config import AnalysisProfile, DEFAULT_SYMBOL_MAP


def test_market_hours():
    sat = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    tue = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)
    assert is_market_open("EURUSD_otc", None, sat)[0]
    assert not is_market_open("EURUSD", "EURUSD=X", sat)[0]
    assert is_market_open("EURUSD", "EURUSD=X", tue)[0]
    assert is_market_open("BTCUSD", "BTC-USD", sat)[0]
    assert not is_market_open("SP500", "^GSPC", datetime(2026, 12, 8, 3, tzinfo=timezone.utc))[0]
    assert is_market_open("F40EUR", "^FCHI", datetime(2026, 12, 8, 10, tzinfo=timezone.utc))[0]


def test_candle_store_from_ticks():
    s = CandleStore()
    s.track("X_otc", 60)
    for i, px in enumerate([1.0, 1.2, 0.9, 1.1]):
        s.apply_tick("X_otc", 120 + i, px)
    s.apply_tick("X_otc", 185, 1.3)
    df = s.candles("X_otc", 60)
    assert list(df["open"]) == [1.0, 1.3] and df["high"].iloc[0] == 1.2 and df["low"].iloc[0] == 0.9
    assert df["close"].iloc[0] == 1.1 and df["volume"].iloc[0] == 4


def test_yahoo_normalize_and_resample():
    idx = pd.date_range("2026-12-08 10:00", periods=6, freq="1min", tz="UTC")
    raw = pd.DataFrame({"Open": range(6), "High": range(1, 7), "Low": range(6), "Close": range(1, 7),
                        "Volume": [0] * 6}, index=idx)
    df = normalize(raw)
    assert list(df.columns) == ["time", "open", "high", "low", "close", "volume"]
    r = resample(df, "3min")
    assert len(r) == 2 and r["open"].iloc[0] == 0 and r["close"].iloc[0] == 3 and r["high"].iloc[1] == 6


class FakeYahoo:
    def __init__(self, df):
        self.df = df

    async def candles(self, symbol, tf, poll=None):
        return self.df, FetchState(df=self.df, fetched_at=time.time())

    @staticmethod
    def data_age_s(df, tf):
        return time.time() - int(df["time"].iloc[-1]) - 60


async def test_router_consistency_check(candles, monkeypatch):
    monkeypatch.setattr("app.data.router.is_market_open", lambda a, s: (True, "ouvert"))
    now = int(time.time()) // 60 * 60
    df = candles(n=200, t0=now - 200 * 60)
    store = CandleStore()
    router = DataRouter(store, FakeYahoo(df))
    last = float(df["close"].iloc[-1])
    store.apply_tick("EURUSD", time.time(), last * 1.000_2)  # écart 0.02 %
    snap = await router.snapshot("EURUSD", 60, None, symbol_map=DEFAULT_SYMBOL_MAP, max_age_s=300, max_dev_pct=0.1)
    assert snap.source == "yahoo" and snap.blocked is None and snap.deviation_pct < 0.1
    store.apply_tick("EURUSD", time.time(), last * 1.01)  # écart 1 %
    snap = await router.snapshot("EURUSD", 60, None, symbol_map=DEFAULT_SYMBOL_MAP, max_age_s=300, max_dev_pct=0.1)
    assert snap.blocked and "Écart" in snap.blocked
    snap = await router.snapshot("EURUSD", 60, None, symbol_map=DEFAULT_SYMBOL_MAP, max_age_s=5, max_dev_pct=5)
    assert snap.blocked and "ancienne" in snap.blocked


async def test_router_otc_uses_pocket_option():
    store = CandleStore()
    store.track("EURUSD_otc", 60)
    store.apply_tick("EURUSD_otc", time.time(), 1.1)
    snap = await DataRouter(store, None).snapshot("EURUSD_otc", 60, None, symbol_map={}, max_age_s=60, max_dev_pct=1)
    assert snap.source == "pocket_option" and snap.kind == "otc" and snap.blocked is None


def test_ml_refuses_mixing(candles, tmp_path):
    prof = AnalysisProfile()
    with pytest.raises(ValueError, match="Mélange interdit"):
        make_dataset([("pocket_option", candles()), ("yahoo", candles())], "otc", 1, prof)
    ds = make_dataset([("pocket_option", candles(n=1500, seed=3))], "otc", 1, prof)
    models = MLModels(str(tmp_path))
    meta = models.train(ds, 60, 1)
    assert meta["source"] == "pocket_option" and 0 <= meta["test_accuracy"] <= 1
    from app.analysis.ml import build_features
    v = models.vote("otc", 60, build_features(candles(), prof).iloc[-1])
    assert -1 <= v <= 1 and models.vote("real", 60, build_features(candles(), prof).iloc[-1]) is None


def test_backtest_runs(candles):
    res = run_backtest(candles(n=800, seed=7), AnalysisProfile(min_atr_pct=0), 60, 1, 85, higher_tf_s=300)
    assert res["bars"] == 800 and res["breakeven_win_rate"] == pytest.approx(54.05, 0.01)
    assert res["stats"]["trades"] >= 0


def test_chart_api_parsing():
    from app.data.yahoo import parse_chart_json
    data = {"chart": {"error": None, "result": [{"timestamp": [1765188000, 1765188060],
            "indicators": {"quote": [{"open": [1.1, 1.2], "high": [1.3, 1.25], "low": [1.0, 1.15],
                                      "close": [1.2, None], "volume": [0, 0]}]}}]}}
    df = normalize(parse_chart_json(data))
    assert list(df["time"]) == [1765188000] and df["close"].iloc[0] == 1.2  # bougie vide retirée
    with pytest.raises(RuntimeError):
        parse_chart_json({"chart": {"error": {"description": "No data found"}, "result": None}})


async def test_yahoo_global_pause_on_429():
    from app.data.yahoo import RateLimited, YahooFeed
    feed = YahooFeed(None)
    calls = []

    def boom(sym, interval, period):
        calls.append(sym)
        raise RateLimited("429")

    feed._download = boom
    await feed.candles("EURUSD=X", 60)
    _, st = await feed.candles("GBPUSD=X", 60)  # autre symbole : ne doit PAS interroger Yahoo
    assert calls == ["EURUSD=X"] and feed.cooldown_until > time.time() + 50 and "pause" in st.last_error


async def test_real_pair_falls_back_to_pocket_option(candles, monkeypatch):
    monkeypatch.setattr("app.data.router.is_market_open", lambda a, s: (True, "ouvert"))

    class DeadYahoo:
        async def candles(self, symbol, tf, poll=None):
            return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"]), \
                FetchState(last_error="Yahoo refuse les requêtes (429)")

    store = CandleStore()
    store.track("EURUSD", 60)
    now = time.time()
    for i in range(120):
        store.apply_tick("EURUSD", now - (120 - i) * 60, 1.1 + i * 1e-4)
    store.apply_tick("EURUSD", now, 1.112)
    router = DataRouter(store, DeadYahoo())
    args = dict(symbol_map=DEFAULT_SYMBOL_MAP, max_age_s=300, max_dev_pct=0.1)
    off = await router.snapshot("EURUSD", 60, None, **args)
    assert off.source == "yahoo" and off.blocked
    on = await router.snapshot("EURUSD", 60, None, fallback_po=True, **args)
    assert on.source == "pocket_option" and on.kind == "real" and on.fallback and on.blocked is None
    assert len(on.df) > 100 and any("Repli" in w for w in on.warnings)
