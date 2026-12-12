import pytest
import numpy as np

from app.analysis import indicators as ind
from app.analysis.engine import compute_frame, evaluate, score_row
from app.config import AnalysisProfile


def test_rsi_bounds(candles):
    df = candles()
    r = ind.rsi(df["close"]).dropna()
    assert ((r >= 0) & (r <= 100)).all()
    up = df.copy()
    up["close"] = np.linspace(1, 2, len(up))
    assert ind.rsi(up["close"]).iloc[-1] == 100


def test_volume_detection(candles):
    assert not ind.volume_usable(candles(volume=False)["volume"])
    assert ind.volume_usable(candles(volume=True)["volume"])


def test_rvol_disabled_and_weight_redistributed(candles):
    prof = AnalysisProfile()
    fr = compute_frame(candles(volume=False), prof)
    score, votes, eff, disabled = score_row(fr.iloc[-1], prof)
    assert "rvol" in disabled and "rvol" not in eff
    assert abs(sum(eff.values()) - 100) < 1e-6
    fr2 = compute_frame(candles(volume=True), prof)
    _, _, eff2, dis2 = score_row(fr2.iloc[-1], prof)
    assert "rvol" in eff2 and not dis2


def test_direction_follows_trend(candles):
    prof = AnalysisProfile(mtf_confirm=False, min_aligned=1, min_atr_pct=0)
    up = evaluate(candles(drift=0.0015, vol=0.0004), prof)
    down = evaluate(candles(drift=-0.0015, vol=0.0004), prof)
    assert up.score > 50 > down.score


def test_flat_market_is_no_trade(candles):
    prof = AnalysisProfile(min_atr_pct=0.5)
    s = evaluate(candles(drift=0.0015, vol=0.0004), prof)
    assert s.direction == "NO TRADE"


def test_insufficient_data(candles):
    assert evaluate(candles(n=20), AnalysisProfile()).direction == "NO TRADE"


def test_mtf_blocks_opposite(candles):
    prof = AnalysisProfile(min_aligned=1, min_atr_pct=0, call_threshold=55, min_confidence=55)
    base = candles(drift=0.0015, vol=0.0004)
    higher_down = candles(n=100, drift=-0.003, vol=0.0004, tf=300)
    s = evaluate(base, prof, higher=higher_down)
    assert s.direction == "NO TRADE" and any("opposée" in r for r in s.reasons)


def test_new_indicators_vote(candles):
    from app.analysis.engine import compute_frame
    from app.config import AnalysisProfile
    up = candles(n=300, drift=0.0008, seed=4)
    fr = compute_frame(up, AnalysisProfile())
    last = fr.iloc[-1]
    assert last["supertrend"] == 1 and last["v_supertrend"] > 0     # tendance haussière suivie
    assert last["stoch_k"] > 50 and last["v_stoch"] < 0              # suracheté -> retour à la moyenne
    assert last["cci"] > 0 and last["v_cci"] < 0
    for col in ("v_stoch", "v_cci", "v_supertrend"):
        assert fr[col].between(-1, 1).all()


def test_old_saved_weights_get_new_indicators():
    from app.config import AnalysisProfile
    p = AnalysisProfile(weights={"rsi": 20, "macd": 20, "ema": 20, "bollinger": 15, "atr": 10, "rvol": 15, "ml": 0})
    assert p.weights["stoch"] == 10 and p.weights["cci"] == 10 and p.weights["supertrend"] == 15
    p2 = AnalysisProfile(weights={"rsi": 20, "supertrend": 0})
    assert p2.weights["supertrend"] == 0  # choix explicite conservé


@pytest.mark.parametrize("prof_kw", [
    {}, {"rsi_overbought": 70, "rsi_oversold": 30},
    {"call_threshold": 58, "put_threshold": 42, "min_confidence": 58, "min_aligned": 2},
    {"mtf_confirm": False, "regime_filter": False, "call_threshold": 60, "put_threshold": 40,
     "min_confidence": 60, "min_aligned": 3},
])
def test_vectorized_backtest_matches_bar_by_bar_evaluate(candles, prof_kw):
    """Le backtest calcule tous les signaux d'un coup : il doit décider exactement comme evaluate()
    appelé bougie par bougie (ancienne méthode, ~30 fois plus lente)."""
    from app.analysis.engine import MIN_BARS, compute_frame, evaluate
    from app.backtest import signal_arrays
    from app.config import AnalysisProfile
    from app.data.yahoo import resample
    prof = AnalysisProfile(**prof_kw)
    df = candles(n=600).reset_index(drop=True)
    fr = compute_frame(df, prof)
    higher = resample(df, "5min")
    direction, conf = signal_arrays(df, fr, prof, 60, higher, 300)
    for i in range(MIN_BARS, len(df)):
        h = higher[higher["time"] + 300 <= int(df["time"].iloc[i]) + 60]
        sig = evaluate(df.iloc[: i + 1], prof, higher=h, frame=fr.iloc[: i + 1])
        expected = {"CALL": 1, "PUT": -1}.get(sig.direction, 0)
        assert direction[i] == expected, (i, sig.direction, sig.reasons)
        if expected:
            assert conf[i] == sig.confidence


def test_signal_cache_reuses_until_new_closed_candle(candles, monkeypatch):
    """Même bougies clôturées + mêmes réglages : pas de recalcul ; nouvelle bougie ou réglage modifié : recalcul."""
    from types import SimpleNamespace
    import app.core as core_mod
    from app.config import AnalysisProfile
    calls = []
    real = core_mod.evaluate
    monkeypatch.setattr(core_mod, "evaluate", lambda *a, **k: calls.append(1) or real(*a, **k))
    app = SimpleNamespace()
    ev = lambda *a: core_mod.TradingApp._evaluate_cached(app, *a)  # noqa: E731
    df = candles(n=300).reset_index(drop=True)
    snap = SimpleNamespace(df=df.iloc[:250], higher=None)
    prof = AnalysisProfile()
    s1 = ev("EURUSD_otc", 1, snap, prof, None)
    s1.block("modifié par l'appelant")                     # ne doit pas polluer le cache
    s2 = ev("EURUSD_otc", 1, snap, prof, None)
    assert len(calls) == 1 and "modifié par l'appelant" not in s2.reasons
    ev("EURUSD_otc", 1, SimpleNamespace(df=df.iloc[:251], higher=None), prof, None)   # bougie suivante
    ev("EURUSD_otc", 1, SimpleNamespace(df=df.iloc[:251], higher=None), AnalysisProfile(min_aligned=2), None)
    ev("EURUSD_otc", 3, SimpleNamespace(df=df.iloc[:251], higher=None), AnalysisProfile(min_aligned=2), None)
    assert len(calls) == 4
