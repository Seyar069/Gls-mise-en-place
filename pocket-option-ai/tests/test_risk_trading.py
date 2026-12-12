import time

import pytest

from app.config import RiskSettings
from app.db import Database
from app.risk import RiskManager
from app.trading import Executor, REAL_CONFIRMATION_PHRASE
from app.data.candles import CandleStore


def trade(db, result, pnl, mode="paper", asset="EURUSD_otc", ago=60):
    now = time.time()
    db.insert_trade({"opened_at": now - ago, "expires_at": now - ago + 60, "closed_at": now - ago + 60,
                     "asset": asset, "kind": "otc", "source": "pocket_option", "mode": mode,
                     "direction": "CALL", "expiry_min": 1, "amount": 10, "payout": 90,
                     "entry_price": 1, "exit_price": 1.1, "result": result, "pnl": pnl})


def check(rm, cfg, **kw):
    args = dict(mode="paper", asset="GBPUSD_otc", payout=90, confidence=80, min_confidence=70,
                broker_balance=None, cfg=cfg)
    args.update(kw)
    return rm.check(**args)


def test_allows_clean_trade():
    db = Database(":memory:")
    d = check(RiskManager(db, "UTC"), RiskSettings())
    assert d.allowed and d.stake == 1


def test_payout_and_confidence_filters():
    rm, cfg = RiskManager(Database(":memory:"), "UTC"), RiskSettings(min_payout=85)
    assert not check(rm, cfg, payout=80).allowed
    assert not check(rm, cfg, confidence=60).allowed
    assert not check(rm, cfg, data_blocked="Donnée Yahoo trop ancienne").allowed


def test_daily_loss_limit():
    db = Database(":memory:")
    for _ in range(2):
        trade(db, "win", 0, ago=500)
    trade(db, "loss", -30, ago=400)
    trade(db, "win", 9, ago=300)
    trade(db, "loss", -30, ago=200)
    d = check(RiskManager(db, "UTC"), RiskSettings(daily_loss_limit_pct=5, max_consecutive_losses=10))
    assert not d.allowed and any("perte quotidienne" in r for r in d.reasons)


def test_consecutive_losses_pause():
    db = Database(":memory:")
    for i in range(3):
        trade(db, "loss", -1, ago=300 - i * 60)
    d = check(RiskManager(db, "UTC"), RiskSettings(max_consecutive_losses=3, pause_minutes=60))
    assert not d.allowed and any("Pause" in r for r in d.reasons)


def test_consecutive_losses_across_midnight():
    # 3 pertes hier soir + 2 ce matin = 5 d'affilée : la pause doit s'appliquer (usage non-stop)
    db = Database(":memory:")
    for i in range(5):
        trade(db, "loss", -1, ago=(5 - i) * 3 * 3600)
    rm = RiskManager(db, "UTC")
    cfg = RiskSettings(max_consecutive_losses=5, pause_minutes=600, daily_loss_limit_pct=100)
    assert rm.status("paper", None, cfg)["consecutive_losses"] == 5
    trade(db, "win", 0.9, ago=60)
    assert rm.status("paper", None, cfg)["consecutive_losses"] == 0


def test_max_trades():
    db = Database(":memory:")
    for i in range(3):
        trade(db, "win", 0.9, ago=100 + i)
    assert not check(RiskManager(db, "UTC"), RiskSettings(max_trades_per_day=3)).allowed


def test_percent_stake():
    d = check(RiskManager(Database(":memory:"), "UTC"), RiskSettings(stake_mode="percent", stake_percent=2))
    assert d.stake == 20  # 2 % de 1000


class Env:
    allow_real = False


def test_real_trading_locked():
    ex = Executor(Database(":memory:"), None, CandleStore(), Env())
    with pytest.raises(PermissionError):
        ex.confirm_real(REAL_CONFIRMATION_PHRASE)
    Env.allow_real = True
    with pytest.raises(PermissionError):
        ex.confirm_real("oui")
    ex.confirm_real(REAL_CONFIRMATION_PHRASE.lower())
    assert ex.real_allowed()
    Env.allow_real = False


async def test_paper_trade_lifecycle():
    db, store = Database(":memory:"), CandleStore()
    store.apply_tick("EURUSD_otc", time.time(), 1.1000)
    ex = Executor(db, None, store, Env())
    sig = {"asset": "EURUSD_otc", "kind": "otc", "source": "pocket_option", "direction": "CALL",
           "expiry_min": 1, "payout": 90, "confidence": 80}
    t = await ex.open(mode="paper", signal=sig, signal_id=None, amount=10, price_fallback=None)
    db.update_trade(t["id"], expires_at=time.time() - 5)
    store.apply_tick("EURUSD_otc", time.time(), 1.1010)
    closed = ex.resolve_expired(lambda a: None)
    assert closed[0]["result"] == "win" and closed[0]["pnl"] == 9.0


@pytest.mark.parametrize("profit,result,pnl,payout", [
    (0.92, "win", 0.92, 92.0),    # gain net
    (1.85, "win", 0.85, 85.0),    # retour brut (mise + gain)
    (1.0, "draw", 0.0, 80),       # mise remboursée
    (0.0, "loss", -1.0, 80),
    (-1.0, "loss", -1.0, 80),
])
def test_broker_close_uses_pocket_option_profit(profit, result, pnl, payout):
    db = Database(":memory:")
    now = time.time()
    tid = db.insert_trade({"opened_at": now - 70, "expires_at": now - 10, "asset": "GBPUSD_otc",
                           "kind": "otc", "source": "pocket_option", "mode": "demo", "direction": "CALL",
                           "expiry_min": 1, "amount": 1, "payout": 80, "entry_price": 1.25,
                           "broker_id": "abc"})
    ex = Executor(db, None, CandleStore(), None)
    closed = ex.on_broker_close({"deals": [{"id": "abc", "profit": profit, "closePrice": 1.2501,
                                            "openPrice": 1.2502}]})
    assert len(closed) == 1
    t = db.get_trade(tid)
    assert (t["result"], t["pnl"], t["payout"]) == (result, pnl, payout)
    assert t["entry_price"] == 1.2502


async def test_unconfirmed_real_order_is_recorded_and_suspends_real():
    import asyncio as aio

    class Env:
        allow_real = True

    class Client:
        sent = 0
        async def set_demo(self, demo): pass
        async def open_order(self, *a, **k):
            Client.sent += 1
            raise aio.TimeoutError()

    db = Database(":memory:")
    ex = Executor(db, Client(), CandleStore(), Env())
    ex.confirm_real(REAL_CONFIRMATION_PHRASE)
    sig = {"asset": "AUDNZD_otc", "kind": "otc", "source": "pocket_option", "direction": "CALL",
           "expiry_min": 1, "confidence": 80, "payout": 92}
    with pytest.raises(RuntimeError, match="sans confirmation"):
        await ex.open(mode="real", signal=sig, signal_id=None, amount=1, price_fallback=1.0)
    assert len(db.trades()) == 1 and not ex.real_allowed()
    with pytest.raises(PermissionError):
        await ex.open(mode="real", signal=sig, signal_id=None, amount=1, price_fallback=1.0)
    assert Client.sent == 1


@pytest.mark.parametrize("exc, kept", [("cancel", 1), ("refused", 0), ("notsent", 0), ("other", 1)])
async def test_order_recorded_before_send(exc, kept):
    """Arrêt pendant l'envoi ou erreur imprévue après l'envoi : le trade reste inscrit (nuit du 11-12/12 :
    deux trades réels absents du journal) ; refus explicite ou ordre jamais parti : rien n'est inscrit."""
    import asyncio as aio
    from app.pocket.client import OrderNotSent, OrderRejected
    errors = {"cancel": aio.CancelledError(), "refused": OrderRejected("failopenOrder"),
              "notsent": OrderNotSent("non connecté"), "other": AttributeError("'list' object has no attribute 'get'")}

    class Env:
        allow_real = True

    class Client:
        async def set_demo(self, demo): pass
        async def open_order(self, *a, **k):
            assert len(db.trades()) == 1  # déjà inscrit au moment de l'envoi
            raise errors[exc]

    db = Database(":memory:")
    ex = Executor(db, Client(), CandleStore(), Env())
    ex.confirm_real(REAL_CONFIRMATION_PHRASE)
    sig = {"asset": "EURUSD", "kind": "real", "source": "pocket_option", "direction": "PUT",
           "expiry_min": 5, "confidence": 80, "payout": 86}
    with pytest.raises((aio.CancelledError, RuntimeError, ConnectionError)):
        await ex.open(mode="real", signal=sig, signal_id=None, amount=1, price_fallback=1.0)
    assert len(db.trades()) == kept


def test_safe_mode_measures_drawdown_since_real_confirmation():
    """Une ancienne baisse de 50 % ne bloque plus le réel pour toujours : le mode safe mesure la
    baisse depuis la dernière confirmation, à partir du plus haut atteint depuis."""
    db = Database(":memory:")
    rm, cfg = RiskManager(db, "UTC"), RiskSettings(safe_mode_drawdown_pct=30)
    for k in range(8):  # pertes passées : 16 € -> 8 €
        trade(db, "loss", -1, mode="real", ago=7200 - k * 60)
    assert rm.status("real", 8, cfg)["safe_mode_triggered"]
    rm.reset_drawdown("real")  # confirmation du trading réel (après un dépôt : solde 20 €)
    assert rm.status("real", 20, cfg)["drawdown_pct"] == 0
    time.sleep(0.01)
    trade(db, "win", 0.9, mode="real", ago=-1)
    trade(db, "loss", -1, mode="real", ago=-2)
    st = rm.status("real", 19.9, cfg)
    assert 0 < st["drawdown_pct"] < 10 and not st["safe_mode_triggered"]


def test_closed_deals_list_corrects_local_estimate():
    """Nuit du 11-12/12 : AUDNZD PUT de 00:25 compté gagné (estimation sur le prix local) alors que
    Pocket Option l'a donné perdu. La liste updateClosedDeals doit corriger le journal."""
    db = Database(":memory:")
    now = time.time()
    tid = db.insert_trade({"opened_at": now - 400, "expires_at": now - 220, "asset": "AUDNZD_otc",
                           "kind": "otc", "source": "pocket_option", "mode": "real", "direction": "PUT",
                           "expiry_min": 3, "amount": 1, "payout": 92, "entry_price": 1.23857,
                           "broker_id": "d1"})
    db.update_trade(tid, closed_at=now - 120, exit_price=1.23733, result="win", pnl=0.92)
    ex = Executor(db, None, CandleStore(), None)
    deals = [{"id": "d1", "profit": 0, "openPrice": 1.23857, "closePrice": 1.23901},
             {"id": "autre", "profit": 1.92}]
    closed = ex.on_broker_close(deals)
    t = db.get_trade(tid)
    assert (t["result"], t["pnl"]) == ("loss", -1.0) and closed[0]["corrected"]
    assert ex.on_broker_close(deals) == []          # déjà juste : rien à refaire
