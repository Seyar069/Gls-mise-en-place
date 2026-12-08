import numpy as np
import pandas as pd
import pytest


def make_candles(n=400, drift=0.0, vol=0.0005, start=1.10, tf=60, seed=1, volume=False, t0=1_700_000_000):
    rng = np.random.default_rng(seed)
    rets = drift + rng.normal(0, vol, n)
    close = start * np.exp(np.cumsum(rets))
    open_ = np.concatenate([[start], close[:-1]])
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 3, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 3, n)))
    vol_col = rng.integers(50, 500, n).astype(float) if volume else np.zeros(n)
    return pd.DataFrame({"time": t0 + np.arange(n) * tf, "open": open_, "high": high, "low": low,
                         "close": close, "volume": vol_col})


@pytest.fixture
def candles():
    return make_candles
