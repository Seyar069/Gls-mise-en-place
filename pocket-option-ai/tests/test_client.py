"""Client Pocket Option contre un faux serveur socket.io local."""
import asyncio
import json

from aiohttp import web

from app.config import EnvSettings
from app.data.candles import CandleStore
from app.pocket.client import PocketOptionClient


async def fake_server(received, kick_first=False):
    state = {"conns": 0}

    async def handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        state["conns"] += 1
        await ws.send_str('0{"sid":"s1","pingInterval":25000,"pingTimeout":20000}')
        async for msg in ws:
            received.append(msg.data)
            if msg.data == "40":
                await ws.send_str('40{"sid":"n1"}')
            elif msg.data.startswith('42["auth"'):
                if kick_first and state["conns"] == 1:
                    await ws.close()
                    break
                await ws.send_str('451-["successauth",{"_placeholder":true,"num":0}]')
                await ws.send_bytes(json.dumps({"id": "x"}).encode())
                await ws.send_str('451-["updateAssets",{"_placeholder":true,"num":0}]')
                await ws.send_bytes(json.dumps([[1, "EURUSD_otc", "EUR/USD OTC", "currency", 2, 92, 0, 0, 0, 1, 0, 0, [], 0, True]]).encode())
                await ws.send_str('451-["updateStream",{"_placeholder":true,"num":0}]')
                await ws.send_bytes(json.dumps([["EURUSD_otc", 1700000000.1, 1.0815]]).encode())
                await ws.send_str("2")
            elif msg.data.startswith('42["openOrder"'):
                req = json.loads(msg.data[2:])[1]
                await ws.send_str('451-["successopenOrder",{"_placeholder":true,"num":0}]')
                await ws.send_bytes(json.dumps({"id": "deal-1", "openPrice": 1.0815, "requestId": req["requestId"]}).encode())
        return ws

    app = web.Application()
    app.router.add_get("/socket.io/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"ws://127.0.0.1:{port}/socket.io/?EIO=4&transport=websocket", state


async def wait_for(cond, timeout=8):
    for _ in range(int(timeout * 20)):
        if cond():
            return True
        await asyncio.sleep(0.05)
    return False


async def test_handshake_auth_ticks_and_order():
    received = []
    runner, url, _ = await fake_server(received)
    env = EnvSettings(ssid="SECRET", uid=123, is_demo=True, ws_urls=[url])
    store = CandleStore()
    c = PocketOptionClient(env, store)
    c.start()
    try:
        assert await wait_for(lambda: c.authenticated and "EURUSD_otc" in c.assets and store.last_price("EURUSD_otc"))
        auth = next(m for m in received if m.startswith('42["auth"'))
        assert '"session":"SECRET"' in auth and '"isDemo":1' in auth and '"uid":123' in auth
        assert c.assets["EURUSD_otc"]["payout"] == 92
        assert store.last_price("EURUSD_otc")[1] == 1.0815
        assert await wait_for(lambda: "3" in received)  # pong
        res = await c.open_order("EURUSD_otc", "CALL", 1, 60)
        assert res.broker_id == "deal-1" and res.open_price == 1.0815
        order = next(m for m in received if m.startswith('42["openOrder"'))
        assert '"action":"call"' in order and '"isDemo":1' in order
    finally:
        await c.stop()
        await runner.cleanup()


async def test_reconnects_after_drop(monkeypatch):
    received = []
    runner, url, state = await fake_server(received, kick_first=True)
    import app.pocket.client as mod

    real_sleep = asyncio.sleep

    async def fast_sleep(_):
        await real_sleep(0.01)

    env = EnvSettings(ssid="S", uid=1, ws_urls=[url])
    c = PocketOptionClient(env, CandleStore())
    monkeypatch.setattr(mod.asyncio, "sleep", fast_sleep)
    c.start()
    try:
        assert await wait_for(lambda: c.authenticated)
        assert state["conns"] >= 2
    finally:
        await c.stop()
        await runner.cleanup()


def test_timezone_offset_corrected():
    import time as _t
    store = CandleStore()
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    now = _t.time()
    assert abs(c._fix_tick_time(now + 7200.4) - now) < 1 and c.time_offset == 7200
    assert c._history_shift([now - 30]) == 0            # lot déjà à l'heure exacte : intact
    assert c._history_shift([now + 7190]) == 7200       # lot décalé comme les ticks
    c3 = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    assert c3._history_shift([now + 7100]) == 7200      # avant tout tick : historique « futur »
    assert c3._history_shift([now - 86400 * 2]) == 0    # vrai historique ancien : intact
    c2 = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    assert abs(c2._fix_tick_time(now - 3 * 3600) - now) < 1  # fuseau à l'ouest


async def test_history_pages_go_back_in_time(monkeypatch):
    """Pages envoyées une par une, chacune après la réponse à la précédente ; la page sans réponse est
    redemandée une fois ; les bougies reçues remplissent le store."""
    import app.pocket.client as cm
    store = CandleStore(max_candles=6000)
    c = PocketOptionClient(EnvSettings(), store)
    sent = []
    dropped = {"done": False}

    async def send(msg):
        payload = json.loads(msg[2:])[1]
        sent.append(payload)
        if len(sent) == 2 and not dropped["done"]:  # Pocket Option ignore une requête
            dropped["done"] = True
            return
        end = payload["time"] // 60 * 60
        candles = [{"time": end - i * 60, "open": 1, "high": 1, "low": 1, "close": 1} for i in range(150)]
        asyncio.get_running_loop().call_soon(c._on_history, {"index": payload["index"], "candles": candles})

    real_sleep = asyncio.sleep

    async def fast_sleep(_):
        await real_sleep(0)

    c._send = send
    monkeypatch.setattr(cm.asyncio, "sleep", fast_sleep)
    got = await c.load_history_pages("EURUSD", 60, pages=3, timeout=0.2)
    assert got == 450 and len(sent) == 4          # 3 pages + 1 nouvel essai
    ends = [p["time"] for p in sent]
    assert ends[0] - ends[2] == 9000 and ends[2] - ends[3] == 9000 and ends[1] == ends[2]
    assert len(store.candles("EURUSD", 60)) == 450


def test_history_index_unique_and_crossed_history_rejected():
    import time as _t
    store = CandleStore()
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    end = int(_t.time())
    seen = set()
    for _ in range(300):  # beaucoup de requêtes dans la même seconde : identifiants tous différents
        i = c._new_history_index(end)
        assert i not in seen
        seen.add(i)
        c._history_index[i] = ("X", 60)
    # cours actuel AUDCAD ~1.06 : un lot d'EURCHF (~0.91) n'est pas rangé sous AUDCAD
    store.track("AUDCAD_otc", 60)
    store.apply_tick("AUDCAD_otc", end, 1.06)
    base = end // 60 * 60
    eurchf = [{"time": base - k * 60, "open": .91, "high": .91, "low": .91, "close": .91} for k in range(20)]
    c._history_index[1] = ("AUDCAD_otc", 60)
    c._on_history({"index": 1, "candles": eurchf})
    assert all(abs(x - 1.06) < 0.01 for x in store.candles("AUDCAD_otc", 60)["close"])
    # bougies 5 min reçues pour une série 1 min : rejetées
    five = [{"time": base - k * 300, "open": 1.06, "high": 1.06, "low": 1.06, "close": 1.06} for k in range(20)]
    c._history_index[2] = ("AUDCAD_otc", 60)
    c._on_history({"index": 2, "candles": five})
    assert len(store.candles("AUDCAD_otc", 60)) == 1
    # réponse qui annonce une autre paire que la requête : ignorée
    c._history_index[3] = ("AUDCAD_otc", 60)
    ok = [{"time": base - k * 60, "open": 1.06, "high": 1.06, "low": 1.06, "close": 1.06} for k in range(20)]
    c._on_history({"index": 3, "asset": "EURCHF_otc", "candles": ok})
    assert len(store.candles("AUDCAD_otc", 60)) == 1
    c._history_index[4] = ("AUDCAD_otc", 60)
    c._on_history({"index": 4, "candles": ok})
    assert len(store.candles("AUDCAD_otc", 60)) == 20  # dont la bougie en cours


def test_history_never_rewrites_live_candles():
    """Défaut du 11/12 : bougies 1 min ouvertes à un ancien cours (~1.2975) et fermées au cours réel
    (~1.307), volume triplé. Des ticks d'historique étaient rangés dans les minutes en cours et
    ré-additionnés à chaque rechargement d'historique."""
    import time as _t
    store = CandleStore()
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    store.track("GBPUSD_otc", 60)
    now = _t.time()
    # horloge Pocket Option décalée d'une heure vers l'ouest
    for k in range(5):
        fixed = c._fix_tick_time(now - 3600 + k * 0.1)
        store.apply_tick("GBPUSD_otc", fixed, 1.307)
    assert c.time_offset == -3600
    minute = int(now) // 60 * 60
    before = store.candles("GBPUSD_otc", 60).set_index("time").loc[minute].tolist()
    # lot d'historique demandé, dans l'horloge du serveur, terminé il y a 30 min, cours 1.2975 :
    # recalé avec le décalage des ticks, il ne doit PAS tomber dans les minutes en cours
    old = [(now - 3600 - 1800 - k, 1.2975) for k in range(300)]
    idx = c._new_history_index(int(now))
    c._history_index[idx] = ("GBPUSD_otc", 3600)
    for _ in range(3):  # rechargé plusieurs fois (validations en arrière-plan)
        c._on_history({"index": idx, "history": [[t, px] for t, px in old]})
        c._history_index[idx] = ("GBPUSD_otc", 3600)
    after = store.candles("GBPUSD_otc", 60).set_index("time").loc[minute].tolist()
    assert after == before  # bougie en direct intacte : ni ancien cours, ni volume gonflé
    df = store.candles("GBPUSD_otc", 60)
    assert (df[df["time"] > now - 1700]["open"] == 1.307).all()
    # même lot reçu deux fois : les bougies d'historique ne doublent pas de volume
    hist = df[df["time"] <= now - 1800]
    assert len(hist) and hist["volume"].max() <= 60


def test_isolated_tick_in_other_clock_is_dropped():
    import time as _t
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), CandleStore())
    now = _t.time()
    assert c._fix_tick_time(now) is not None and c.time_offset == 0
    assert c._fix_tick_time(now + 3600) is None       # tick isolé dans une autre horloge : écarté
    assert c._fix_tick_time(now + 0.5) is not None    # le flux normal continue
    for _ in range(4):
        assert c._fix_tick_time(now + 3600) is None
    assert abs(c._fix_tick_time(now + 3600) - now) < 1 and c.time_offset == 3600  # confirmé


def test_old_history_pages_accepted_despite_drift():
    """L'OTC dérive : EURCHF valait ~0.97 il y a 3 jours et 0.909 aujourd'hui. Chaque page ancienne
    est comparée à la bougie voisine déjà connue, pas au cours actuel."""
    import time as _t
    store = CandleStore(max_candles=6000)
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    store.track("EURCHF_otc", 60)
    end = int(_t.time()) // 60 * 60
    store.apply_tick("EURCHF_otc", end, 0.909)
    price = 0.909
    for page in range(8):  # chaque page remonte de 150 min, le cours d'alors était 1 % plus haut
        first = end - (page + 1) * 150 * 60
        lot = [{"time": first + k * 60, "open": price * (1 + 0.01 * (1 - k / 150)),
                "high": 1, "low": 0, "close": price * (1 + 0.01 * (1 - k / 150))} for k in range(150)]
        price *= 1.01
        c._history_index[10 + page] = ("EURCHF_otc", 60)
        c._on_history({"index": 10 + page, "candles": lot})
    df = store.candles("EURCHF_otc", 60)
    assert len(df) == 8 * 150 + 1 and df["close"].max() > 0.909 * 1.07
    # une page d'une autre paire, juste avant les données connues : toujours rejetée
    other = [{"time": end - 9 * 150 * 60 + k * 60, "open": 1.3, "high": 1.3, "low": 1.3, "close": 1.3}
             for k in range(150)]
    c._history_index[99] = ("EURCHF_otc", 60)
    c._on_history({"index": 99, "candles": other})
    assert len(store.candles("EURCHF_otc", 60)) == 8 * 150 + 1


def test_consecutive_history_pages_share_server_clock():
    """Log du 11/12 22:41 : deux pages AUDCAD consécutives dans l'horloge serveur (+7200 s).
    La 1re finissait « dans le futur » et était recalée, la 2e non : elle tombait 2 h trop tard."""
    import time as _t
    store = CandleStore()
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    store.track("AUDCAD_otc", 60)
    now = _t.time()
    for k in range(5):
        c._fix_tick_time(now + 7200 + k * 0.1)
    assert c.time_offset == 7200
    end1 = int(now) // 60 * 60 - 3600          # page 1 : finit 1 h avant maintenant (heure réelle)
    end2 = end1 - 149 * 60                      # page 2 : 149 min plus tôt
    for end, px in ((end1, 0.9010), (end2, 0.9000)):
        idx = c._new_history_index(int(end) + 7200)  # demande = fin brute, comme dans le log
        c._history_index[idx] = ("AUDCAD_otc", 60)
        raw = [[end + 7200 - 60 * k, px] for k in range(150)]   # horloge serveur
        c._on_history({"index": idx, "history": raw})
    df = store.candles("AUDCAD_otc", 60).set_index("time")
    assert df.loc[end1, "close"] == 0.9010                 # page 1 à sa place
    assert df.loc[end2, "close"] == 0.9000                 # page 2 à sa place, pas 2 h plus tard
    assert df.loc[end2 + 7200, "close"] == 0.9010          # la page 1 n'a pas été écrasée


def test_offset_learned_from_chart_history_before_first_tick():
    """Log du 11/12 23:00:44 : aucun tick encore, l'historique du graphique finit à maintenant + 7200 s
    et la page demandée juste après (fin brute = heure demandée) doit être recalée de 7200 s, pas de 0."""
    import time as _t
    store = CandleStore()
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), store)
    store.track("NZDJPY_otc", 60)
    now = _t.time()
    push = [[now + 7200 - 60 * k, 81.6] for k in range(100)]
    c._on_history({"asset": "NZDJPY_otc", "period": 60, "history": push}, "updateHistoryNewFast")
    assert c.time_offset == 7200
    idx = c._new_history_index(int(now))
    c._history_index[idx] = ("NZDJPY_otc", 60)
    end = int(now) // 60 * 60
    c._on_history({"index": idx, "history": [[end - 60 * k, 81.0] for k in range(150)]}, "loadHistoryPeriodFast")
    df = store.candles("NZDJPY_otc", 60).set_index("time")
    assert df.loc[end - 7200, "close"] == 81.0       # page demandée rangée 2 h plus tôt
    assert df.loc[end, "close"] == 81.6              # les minutes actuelles gardent le cours actuel


async def test_order_confirmation_received_as_list():
    """Log du 12/12 01:14 : successopenOrder arrivé sous forme de liste -> « 'list' object has no
    attribute 'get' » et trade effacé alors que Pocket Option l'avait exécuté."""
    import asyncio
    c = PocketOptionClient(EnvSettings(ssid="S", uid=1), CandleStore())
    c.authenticated = True
    sent = []

    async def fake_send(raw):
        sent.append(raw)
    c._send = fake_send
    task = asyncio.create_task(c.open_order("AUDNZD_otc", "PUT", 1, 180, timeout=2))
    await asyncio.sleep(0.01)
    req_id = next(iter(c._order_waiters))
    c._resolve_order([{"id": "abc-123", "openPrice": 1.2412, "requestId": req_id}], None)
    res = await task
    assert res.broker_id == "abc-123" and res.open_price == 1.2412


def test_partial_live_candle_completed_by_history():
    """Redémarrage en cours de bougie : l'ouverture vient de l'historique, le direct est gardé."""
    import time as _t
    from app.data.candles import CandleStore
    st = CandleStore()
    st.track("X_otc", 3600)
    now = _t.time()
    t0 = int(now) // 3600 * 3600
    if now - t0 < 5:
        return  # cas limite : bougie à peine commencée
    st.apply_tick("X_otc", now, 1.2322)            # premier tick au milieu de la bougie
    st.apply_tick("X_otc", now + 0.5, 1.2330)
    # lot d'historique mal décalé (plage sans rapport) : ignoré
    st.set_history("X_otc", 3600, [{"time": t0, "open": 1.50, "high": 1.51, "low": 1.49, "close": 1.50}])
    assert st.candles("X_otc", 3600).iloc[-1].open == 1.2322
    # bon lot : ouverture/haut/bas complétés, clôture du direct conservée
    st.set_history("X_otc", 3600, [{"time": t0, "open": 1.2411, "high": 1.2420, "low": 1.2300, "close": 1.2321}])
    c = st.candles("X_otc", 3600).iloc[-1]
    assert (c.open, c.high, c.low, c.close) == (1.2411, 1.2420, 1.2300, 1.2330)
    # une seule fois : un lot suivant ne réécrit plus
    st.set_history("X_otc", 3600, [{"time": t0, "open": 1.0, "high": 1.3, "low": 1.0, "close": 1.2}])
    assert st.candles("X_otc", 3600).iloc[-1].open == 1.2411


def test_live_candle_started_on_time_is_never_rewritten():
    import time as _t
    from app.data.candles import CandleStore
    st = CandleStore()
    st.track("X_otc", 60)
    t0 = int(_t.time()) // 60 * 60
    st.apply_tick("X_otc", t0 + 0.2, 1.10)
    st.set_history("X_otc", 60, [{"time": t0, "open": 1.101, "high": 1.102, "low": 1.099, "close": 1.10}])
    assert st.candles("X_otc", 60).iloc[-1].open == 1.10
