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
