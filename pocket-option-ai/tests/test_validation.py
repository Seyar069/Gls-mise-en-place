import time
from types import SimpleNamespace

import pandas as pd

import app.core as core_mod
from app.config import EnvSettings
from app.core import TradingApp
from app.db import Database


def make_app(monkeypatch, win_rate, trades=40):
    app = TradingApp(EnvSettings(), Database(":memory:"))
    app.settings.trading.mode = "real"

    async def snap(asset, expiry, lookback=None):
        return SimpleNamespace(df=pd.DataFrame({"time": range(900)}), source="pocket_option")

    app.snapshot = snap
    monkeypatch.setattr(core_mod, "run_backtest",
                        lambda *a, **k: {"bars": 900, "stats": {"trades": trades, "win_rate": win_rate}})
    return app


async def test_validation_blocks_losing_backtest(monkeypatch):
    app = make_app(monkeypatch, win_rate=50.0)  # seuil à 86 % de payout : 53,8 % + 3
    why = await app.validate("EURUSD_otc", 3, 86)
    assert why and "ne gagne que 50.0%" in why


async def test_validation_accepts_winning_backtest(monkeypatch):
    app = make_app(monkeypatch, win_rate=60.0)
    assert await app.validate("EURUSD_otc", 3, 86) is None


async def test_validation_needs_enough_simulated_trades(monkeypatch):
    app = make_app(monkeypatch, win_rate=70.0, trades=8)
    assert "insuffisant" in await app.validate("EURUSD_otc", 3, 86)


async def test_validation_blocks_losing_live_trades(monkeypatch):
    app = make_app(monkeypatch, win_rate=70.0)
    now = time.time()
    for i in range(10):
        app.db.insert_trade({"opened_at": now - 1000 + i, "expires_at": now, "closed_at": now,
                             "asset": "EURUSD_otc", "kind": "otc", "source": "pocket_option", "mode": "real",
                             "direction": "CALL", "expiry_min": 3, "amount": 1, "payout": 86,
                             "entry_price": 1, "exit_price": 1, "result": "win" if i < 3 else "loss",
                             "pnl": 0.86 if i < 3 else -1})
    assert "derniers trades real" in await app.validate("EURUSD_otc", 3, 86)


def test_trade_opened_message():
    from app.notify import format_trade_opened
    title, body = format_trade_opened({"mode": "real", "asset": "EURCHF_otc", "kind": "otc", "direction": "PUT",
                                       "expiry_min": 5, "amount": 1.0, "payout": 92, "confidence": 74.2,
                                       "entry_price": 0.93512})
    assert "Trade real ouvert : EURCHF_otc PUT" in title
    assert "Expiration : 5 min" in body and "Mise : 1.0" in body


def _bt_trades(results):
    return [{"result": r, "pnl": 0.9 if r == "win" else -1, "expires_at": i, "closed_at": i}
            for i, r in enumerate(results)]


def test_choose_variant_picks_inverse_when_signals_lose():
    from app.core import choose_variant
    trades = _bt_trades(["loss", "loss", "win"] * 40)  # 33 % en suivant -> 67 % en inversant
    ch = choose_variant(trades, allow_inverse=True)
    assert ch["variant"] == "inverse" and ch["win_rate"] > 60 and ch["test_wr"] > 60
    assert choose_variant(trades, allow_inverse=False)["variant"] == "follow"


async def test_auto_trade_inverts_signal_when_inverse_validated(monkeypatch):
    app = make_app(monkeypatch, win_rate=33.0, trades=120)
    monkeypatch.setattr(core_mod, "run_backtest", lambda *a, **k: {
        "bars": 900, "stats": {"trades": 120, "win_rate": 33.0}, "trades": _bt_trades(["loss", "loss", "win"] * 40)})
    assert await app.validate("EURUSD_otc", 3, 86) is None
    assert app.validated_variant("EURUSD_otc", 3) == "inverse"


async def test_inverse_rejected_when_recent_part_loses(monkeypatch):
    app = make_app(monkeypatch, win_rate=50.0, trades=100)
    # ancien : les signaux perdent (l'inverse gagne) ; récent : l'inverse perd -> refus
    res = ["loss"] * 70 + ["win"] * 30
    monkeypatch.setattr(core_mod, "run_backtest", lambda *a, **k: {
        "bars": 900, "stats": {"trades": 100, "win_rate": 30.0}, "trades": _bt_trades(res)})
    app.settings.risk.validation_margin_pct = 0
    why = await app.validate("EURUSD_otc", 3, 86)
    assert why and ("récente" in why or "ne gagne que" in why)


async def test_stale_validation_used_at_signal_time(monkeypatch):
    app = make_app(monkeypatch, win_rate=60.0)
    assert await app.validate("EURUSD_otc", 3, 86) is None
    app._validation["EURUSD_otc|3"]["ts"] -= 1200  # périmé (> 15 min) mais < 1 h
    calls = []
    monkeypatch.setattr(core_mod, "run_backtest", lambda *a, **k: calls.append(1) or
                        {"bars": 900, "stats": {"trades": 40, "win_rate": 60.0}})
    assert await app.validate("EURUSD_otc", 3, 86, max_age=app.VALIDATION_STALE_OK_S) is None
    assert not calls  # pas de backtest bloquant au moment du signal


def test_active_watchlist_skips_low_payout_and_closed_pairs():
    """Longue liste de paires : seules celles tradables maintenant sont analysées, meilleur payout d'abord."""
    from types import SimpleNamespace
    from app.core import TradingApp as Core
    from app.config import Settings
    st = Settings()
    st.trading.watchlist = ["AUDCAD_otc", "CHFJPY_otc", "USDCHF_otc", "EURHUF_otc", "NEW_otc"]
    st.risk.min_payout = 80
    assets = {"AUDCAD_otc": {"payout": 88}, "CHFJPY_otc": {"payout": 70},
              "USDCHF_otc": {"payout": 92}, "EURHUF_otc": {"payout": 92, "is_active": False}}
    stub = SimpleNamespace(settings=st, client=SimpleNamespace(assets=assets))
    stub.payout_of = lambda a: Core.payout_of(stub, a)
    stub._tradable_now = lambda a: Core._tradable_now(stub, a)
    assert Core._active_watchlist(stub) == ["USDCHF_otc", "AUDCAD_otc", "NEW_otc"]
