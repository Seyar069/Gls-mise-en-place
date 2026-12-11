"""API FastAPI + WebSocket temps réel + interface web (static/)."""
from __future__ import annotations

import csv
import io
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Settings
from .core import TradingApp, clean
from .notify import format_signal
from .trading import REAL_CONFIRMATION_PHRASE

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # erreurs gérées par app.data.yahoo
logging.getLogger("httpx").setLevel(logging.WARNING)  # pas une ligne par requête HTTP
STATIC = Path(__file__).resolve().parent.parent / "static"

app_state: TradingApp | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global app_state
    app_state = TradingApp()
    await app_state.start()
    yield
    await app_state.stop()


app = FastAPI(title="Pocket Option AI Assistant", lifespan=lifespan)


def core() -> TradingApp:
    assert app_state is not None
    return app_state


def check_token(request: Request) -> None:
    token = core().env.api_token
    if token and not secrets.compare_digest(request.headers.get("X-API-Token", ""), token):
        raise HTTPException(401, "Jeton API invalide")


api = Depends(check_token)


# ------------------------------------------------------------------ état
@app.get("/api/status", dependencies=[api])
async def status() -> dict[str, Any]:
    return clean(core().status())


@app.get("/api/assets", dependencies=[api])
async def assets(filter: Literal["all", "otc", "real"] = "all") -> list[dict[str, Any]]:
    return clean(core().assets(filter))


@app.get("/api/analysis", dependencies=[api])
async def analysis_all() -> list[dict[str, Any]]:
    return list(core().latest.values())


@app.get("/api/analysis/{asset}", dependencies=[api])
async def analysis_one(asset: str, expiry: int = Query(1)) -> dict[str, Any]:
    if expiry not in (1, 3, 5, 15):
        raise HTTPException(400, "Expiration : 1, 3, 5 ou 15")
    return clean(await core().analyze(asset, expiry))


@app.get("/api/candles/{asset}", dependencies=[api])
async def candles(asset: str, tf: int = Query(60)) -> dict[str, Any]:
    try:
        return await core().chart(asset, tf)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/signals", dependencies=[api])
async def signals(limit: int = 100) -> list[dict[str, Any]]:
    return clean(core().db.recent_signals(limit))


@app.get("/api/trades", dependencies=[api])
async def trades(mode: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    rows = core().db.trades(mode=mode)
    return clean(rows[-limit:][::-1])


def _csv(rows: list[dict[str, Any]], name: str) -> StreamingResponse:
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={name}"})


@app.get("/api/export/trades.csv", dependencies=[api])
async def export_trades() -> StreamingResponse:
    return _csv(core().db.trades(), "trades.csv")


@app.get("/api/export/signals.csv", dependencies=[api])
async def export_signals() -> StreamingResponse:
    rows = core().db.query("SELECT id,ts,asset,kind,source,direction,expiry_min,timeframe_s,score,confidence,"
                           "payout,price,regime,aligned,reasons FROM signals ORDER BY ts")
    return _csv(rows, "signals.csv")


def _csv_text(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return buf.getvalue()


@app.get("/api/export/diagnostic.zip", dependencies=[api])
async def export_diagnostic() -> StreamingResponse:
    """Un seul fichier à partager pour une analyse hors ligne : trades, signaux, bougies en mémoire,
    réglages et validations. Ne contient aucun secret (pas de SSID, pas de token)."""
    import json
    import time
    import zipfile

    c = core()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("trades.csv", _csv_text(c.db.trades()))
        since = time.time() - 7 * 86400
        z.writestr("signals.csv", _csv_text(c.db.query(
            "SELECT id,ts,asset,kind,source,direction,expiry_min,timeframe_s,score,confidence,payout,price,"
            "regime,aligned,reasons FROM signals WHERE ts >= ? ORDER BY ts", (since,))))
        z.writestr("settings.json", json.dumps(c.settings.model_dump(), indent=1, default=str))
        z.writestr("validations.json", json.dumps(clean(c._validation), indent=1, default=str))
        z.writestr("payouts.json", json.dumps({a: v.get("payout") for a, v in c.client.assets.items()},
                                              default=str))
        for (asset, period) in list(c.store._data.keys()):
            df = c.store.candles(asset, period)
            if len(df):
                z.writestr(f"candles/{asset}_{period}s.csv", df.to_csv(index=False))
    name = f"diagnostic_{time.strftime('%Y%m%d_%H%M')}.zip"
    return StreamingResponse(iter([buf.getvalue()]), media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename={name}"})


@app.get("/api/performance", dependencies=[api])
async def perf(mode: str | None = None) -> dict[str, Any]:
    return clean(core().performance(mode))


# ------------------------------------------------------------------ réglages
@app.get("/api/settings", dependencies=[api])
async def get_settings() -> dict[str, Any]:
    return core().settings.model_dump()


@app.put("/api/settings", dependencies=[api])
async def put_settings(body: Settings) -> dict[str, Any]:
    try:
        core().save_settings(body)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return core().settings.model_dump()


@app.post("/api/settings/reset", dependencies=[api])
async def reset_settings() -> dict[str, Any]:
    core().save_settings(Settings())
    return core().settings.model_dump()


class RealConfirm(BaseModel):
    phrase: str


@app.post("/api/real/confirm", dependencies=[api])
async def confirm_real(body: RealConfirm) -> dict[str, Any]:
    try:
        core().executor.confirm_real(body.phrase)
        core().risk.reset_drawdown("real")
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return {"ok": True, "phrase": REAL_CONFIRMATION_PHRASE}


@app.post("/api/real/revoke", dependencies=[api])
async def revoke_real() -> dict[str, Any]:
    c = core()
    c.executor.real_confirmed = False
    if c.settings.trading.mode == "real":
        s = c.settings.model_copy(deep=True)
        s.trading.mode = "paper"
        c.save_settings(s)
    return {"ok": True}


# ------------------------------------------------------------------ actions
class ManualTrade(BaseModel):
    asset: str
    expiry: Literal[1, 3, 5, 15]
    direction: Literal["CALL", "PUT"] | None = None  # défaut : direction du dernier signal


@app.post("/api/trade", dependencies=[api])
async def manual_trade(body: ManualTrade) -> dict[str, Any]:
    c = core()
    res = await c.analyze(body.asset, body.expiry)
    sig = res["signal"]
    direction = body.direction or sig["direction"]
    if direction not in ("CALL", "PUT"):
        raise HTTPException(400, "Aucun signal CALL/PUT actuellement : précisez la direction")
    conf = sig["confidence"] if direction == sig["direction"] else 100 - sig["confidence"]
    record = {
        "id": None, "asset": body.asset, "kind": res["kind"], "source": res["source"], "direction": direction,
        "expiry_min": body.expiry, "confidence": conf, "payout": res["payout"], "price": sig["price"],
        "details": {"data": res["data"]},
    }
    return clean(await c.try_trade(record, source="manual"))


class NotifyTest(BaseModel):
    channel: Literal["browser", "telegram", "email", "discord", "sms"]


@app.post("/api/notify/test", dependencies=[api])
async def notify_test(body: NotifyTest) -> dict[str, str]:
    import time

    sample = {"ts": time.time(), "asset": "EURUSD_otc", "kind": "otc", "source": "pocket_option",
              "direction": "CALL", "expiry_min": 1, "confidence": 78.5, "payout": 92}
    title, text = format_signal(sample)
    return await core().notifier.send("[TEST] " + title, text, core().settings.notifications, "test",
                                      sample, only=[body.channel])


class BacktestReq(BaseModel):
    asset: str
    expiry: Literal[1, 3, 5, 15] = 1
    payout: float | None = None


@app.post("/api/backtest", dependencies=[api])
async def backtest(body: BacktestReq) -> dict[str, Any]:
    try:
        return await core().backtest(body.asset, body.expiry, body.payout)
    except ValueError as e:
        raise HTTPException(400, str(e))


class TrainReq(BaseModel):
    kind: Literal["otc", "real"]
    expiry: Literal[1, 3, 5, 15] = 1
    assets: list[str] | None = None


@app.post("/api/ml/train", dependencies=[api])
async def train(body: TrainReq) -> dict[str, Any]:
    try:
        return await core().train(body.kind, body.expiry, body.assets)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/push/vapid", dependencies=[api])
async def vapid() -> dict[str, Any]:
    return {"public_key": os.getenv("VAPID_PUBLIC_KEY", "")}


@app.post("/api/push/subscribe", dependencies=[api])
async def push_subscribe(sub: dict[str, Any]) -> dict[str, bool]:
    if "endpoint" not in sub:
        raise HTTPException(400, "Abonnement invalide")
    core().db.save_push_subscription(sub)
    return {"ok": True}


# ------------------------------------------------------------------ temps réel
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    token = core().env.api_token
    if token and not secrets.compare_digest(ws.query_params.get("token", ""), token):
        await ws.close(code=4401)
        return
    await ws.accept()
    hub = core().hub
    hub.clients.add(ws)
    try:
        await ws.send_json(clean({"type": "status", "data": core().status()}))
        await ws.send_json(clean({"type": "analysis", "data": list(core().latest.values())}))
        while True:
            await ws.receive_text()  # ping applicatif du client
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


def run() -> None:
    import uvicorn
    from .config import EnvSettings

    env = EnvSettings.load()
    uvicorn.run("app.main:app", host=env.host, port=env.port, reload=False)


if __name__ == "__main__":
    run()
