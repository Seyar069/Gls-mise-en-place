"""Client WebSocket Pocket Option (socket.io / Engine.IO v4 sur aiohttp).

Pourquoi aiohttp plutôt que python-socketio ? Pocket Option envoie ses données sous
forme d'événements binaires (451-[... _placeholder ...]) et attend des en-têtes
précis (Origin) : un client bas niveau donne un contrôle total sur ces détails, sur
le fallback multi-régions et sur la reconnexion.

Fonctions :
- authentification par SSID (lu depuis l'environnement, jamais journalisé),
- reconnexion automatique avec backoff exponentiel et rotation des régions,
- keep-alive (pong Engine.IO + "ps" applicatif),
- parsing des ticks, actifs/payouts, historiques, ordres et résultats.
"""
from __future__ import annotations

import asyncio
import os
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import aiohttp

from ..config import EnvSettings
from ..data.candles import CandleStore
from . import protocol as p

log = logging.getLogger("pocket")

EventCallback = Callable[[str, Any], Awaitable[None] | None]


class OrderRejected(RuntimeError):
    """Refus explicite de Pocket Option (failopenOrder) : aucun trade n'a été ouvert."""


class OrderNotSent(ConnectionError):
    """L'ordre n'a pas pu partir (non connecté / non authentifié) : aucun trade n'a été ouvert."""


@dataclass
class OrderResult:
    broker_id: str
    open_price: float | None
    raw: dict[str, Any]


class PocketOptionClient:
    HEADERS = {
        "Origin": "https://pocketoption.com",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
    }

    def __init__(self, env: EnvSettings, store: CandleStore, on_event: EventCallback | None = None):
        self.env = env
        self.store = store
        self.on_event = on_event
        self.is_demo = env.is_demo
        self.assets: dict[str, dict[str, Any]] = {}
        self.balance: float | None = None
        self.connected = False
        self.authenticated = False
        self.region: str | None = None
        self.last_message_at: float = 0
        self.last_error: str | None = None
        self.time_offset: float = 0.0  # décalage horaire des timestamps Pocket Option (s)
        self._ticks_accepted = 0
        self._offset_candidate: float | None = None
        self._offset_votes = 0
        self.subscriptions: set[str] = set()
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._pending_binary: list[str] = []
        self._order_waiters: dict[int, asyncio.Future] = {}
        self._history_index: dict[int, tuple[str, int]] = {}
        self._history_waiters: dict[int, asyncio.Future] = {}
        self._history_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()
        self._reconnect = asyncio.Event()

    # ------------------------------------------------------------------ cycle
    def start(self) -> None:
        log.info("Identifiants : %s", self.env.ssid_info)
        log.info("Clé compte réel (PO_SSID_REAL) : %s",
                 self.env.real_ssid_info or "absente, la clé principale sera utilisée")
        if not self.env.has_credentials:
            self.last_error = ("PO_SSID / PO_UID absents ou illisibles dans le .env : connexion Pocket Option "
                               f"désactivée ({self.env.ssid_info})")
            log.warning(self.last_error)
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="pocket-option")

    async def stop(self) -> None:
        self._stop.set()
        if self._ws is not None:
            await self._ws.close()
        if self._task:
            self._task.cancel()

    async def set_demo(self, demo: bool) -> None:
        """Change de compte (démo/réel) : nouvelle authentification sur les bons serveurs."""
        if demo == self.is_demo:
            return
        self.is_demo = demo
        self.authenticated = False
        self.balance = None   # le solde de l'autre compte ne doit pas rester affiché
        log.info("Changement de compte : %s", "démo" if demo else "RÉEL")
        self._reconnect.set()
        if self._ws is not None:
            await self._ws.close()

    async def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            urls = list(self.env.urls_for(self.is_demo))
            for url in urls:
                if self._stop.is_set():
                    return
                self._reconnect.clear()
                try:
                    await self._session(url)
                    attempt = 0
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # erreurs réseau / handshake
                    self.last_error = f"{_host(url)} : {type(e).__name__} {e}"[:200]
                    log.warning("Connexion Pocket Option échouée (%s)", self.last_error)
                finally:
                    self.connected = self.authenticated = False
                    self._ws = None
                    await self._emit("status", self.status())
                if self._reconnect.is_set():
                    break  # changement démo/réel : repartir avec la nouvelle liste
                attempt += 1
                delay = min(60, 2 ** min(attempt, 6)) + random.random()
                await asyncio.sleep(delay)

    async def _session(self, url: str) -> None:
        timeout = aiohttp.ClientTimeout(total=None, connect=15, sock_read=90)
        async with aiohttp.ClientSession(timeout=timeout, headers=self._headers()) as session:
            async with session.ws_connect(url, heartbeat=None, max_msg_size=0, autoping=True) as ws:
                self._ws = ws
                self.region = _host(url)
                self._auth_sent_at = 0.0
                self.connected = True
                log.info("WebSocket ouvert : %s", self.region)
                keepalive = asyncio.create_task(self._keepalive())
                try:
                    async for msg in ws:
                        self.last_message_at = time.time()
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            await self._on_text(msg.data)
                        elif msg.type == aiohttp.WSMsgType.BINARY:
                            await self._on_binary(msg.data)
                        elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                            break
                finally:
                    keepalive.cancel()
                    log.info("WebSocket fermé (%s, code %s)%s", self.region, ws.close_code,
                             "" if self.authenticated else " sans authentification")
                    if not self.authenticated and self.env.credentials(self.is_demo)[2]:
                        self._auth_variant = 1 - getattr(self, "_auth_variant", 0)

    MOBILE_UA = ("Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like Gecko) "
                 "Chrome/131.0.0.0 Mobile Safari/537.36")

    def _headers(self) -> dict[str, str]:
        """Format navigateur (clé "sessionToken") : se présenter comme le site mobile d'où vient la clé."""
        h = dict(self.HEADERS)
        if getattr(self, "_auth_variant", 0) == 0 and self.env.credentials(self.is_demo)[2]:
            h["Origin"] = os.getenv("PO_ORIGIN") or "https://m.pocketoption.com"
            h["User-Agent"] = os.getenv("PO_USER_AGENT") or self.MOBILE_UA
        elif os.getenv("PO_USER_AGENT"):
            h["User-Agent"] = os.environ["PO_USER_AGENT"]
        return h

    async def _keepalive(self) -> None:
        while True:
            await asyncio.sleep(20)
            await self._send(p.encode_event("ps"))
            if (not self.authenticated and self._ws and getattr(self, "_auth_sent_at", 0)
                    and time.time() - self._auth_sent_at > 30):
                log.warning("Pas de réponse à l'authentification après 30 s : nouvel essai")
                await self._ws.close()
                return
            if self.last_message_at and time.time() - self.last_message_at > 75 and self._ws:
                log.warning("Aucune donnée depuis 75 s : reconnexion")
                await self._ws.close()
                return

    async def _send(self, raw: str) -> None:
        if self._ws is None or self._ws.closed:
            raise ConnectionError("WebSocket Pocket Option non connecté")
        async with self._send_lock:
            await self._ws.send_str(raw)

    # -------------------------------------------------------------- réception
    async def _on_text(self, raw: str) -> None:
        f = p.parse_text(raw)
        if f.type == "open":
            await self._send("40")
        elif f.type == "ping":
            await self._send("3")
        elif f.type == "connect":
            # namespace connecté -> authentification (SSID jamais loggé)
            # Deux formats possibles : celui copié du navigateur, puis l'ancien format
            # ("session" + isDemo + platform). On alterne tant qu'aucun n'est accepté.
            variant = getattr(self, "_auth_variant", 0)
            ssid, uid, template = self.env.credentials(self.is_demo)
            tpl = template if variant == 0 else None
            which = "réelle" if (not self.is_demo and self.env.real_ssid) else "principale"
            log.info("Authentification envoyée (clé %s, format %s)", which, "navigateur" if tpl else "classique")
            self._auth_sent_at = time.time()
            await self._send(p.auth_message(ssid, uid, self.is_demo, tpl))
        elif f.type == "event":
            await self._dispatch(f.event or "", f.data)
        elif f.type == "binary_event":
            self._pending_binary.append(f.event or "")
        elif f.type == "error":
            self.last_error = f"Erreur socket.io : {f.data}"
            log.warning(self.last_error)

    async def _on_binary(self, payload: bytes) -> None:
        event = self._pending_binary.pop(0) if self._pending_binary else "unknown"
        await self._dispatch(event, p.parse_binary(payload))

    async def _dispatch(self, event: str, data: Any) -> None:
        if not self.authenticated and event != "successauth":
            # diagnostic : noms des événements reçus avant l'authentification (jamais leur contenu)
            self._preauth_seen = getattr(self, "_preauth_seen", 0) + 1
            if self._preauth_seen <= 15:
                log.info("Événement reçu avant authentification : %s", event or "?")
        if "rder" in event or "deal" in event.lower():
            # diagnostic des ordres : nom de l'événement et champs reçus (pas de secret dans un ordre)
            if isinstance(data, dict):
                keys = sorted(data)
            elif isinstance(data, list) and data and isinstance(data[0], dict):
                keys = f"list[{len(data)}] {sorted(data[0])} ex: {str(data[0])[:300]}"
            else:
                keys = type(data).__name__ + (f"[{len(data)}]" if isinstance(data, list) else "")
            log.info("Événement ordre : %s %s", event, keys)
        if event == "successauth":
            self.authenticated = True
            self.last_error = None
            log.info("Authentifié sur Pocket Option (%s)", "démo" if self.is_demo else "RÉEL")
            await self._emit("status", self.status())
            # en tâche de fond : on ne bloque pas la lecture des messages (les ticks doivent arriver)
            asyncio.create_task(self._subscribe_all(list(self.subscriptions)))
        elif event in ("NotAuthorized", "notAuthorized", "failauth"):
            self.last_error = "SSID refusé ou expiré : reconnectez-vous sur pocketoption.com et mettez à jour PO_SSID"
            self.authenticated = False
            await self._emit("status", self.status())
            if self._ws:
                await self._ws.close()
        elif event == "updateStream":
            for asset, ts, price in p.parse_ticks(data):
                fixed = self._fix_tick_time(ts)
                if fixed is not None:
                    self.store.apply_tick(asset, fixed, price)
        elif event == "updateAssets":
            for a in p.parse_assets(data):
                self.assets[a["symbol"]] = a
            await self._emit("assets", None)
        elif event in ("updateHistoryNewFast", "updateHistoryNew", "loadHistoryPeriod", "loadHistoryPeriodFast"):
            self._on_history(data, event)
        elif event in ("successupdateBalance", "updateBalance"):
            if isinstance(data, dict) and "balance" in data:
                self.balance = float(data["balance"])
                await self._emit("balance", self.balance)
        elif event == "successopenOrder":
            self._resolve_order(data, None)
        elif event == "failopenOrder":
            self._resolve_order(data, data if isinstance(data, (dict, str)) else "refusé")
        elif event in ("successcloseOrder", "closeOrder", "updateClosedDeals"):
            await self._emit("order_closed", data)

    def _new_history_index(self, end: int) -> int:
        """Identifiant de requête unique : avant, deux requêtes dans la même seconde pouvaient
        recevoir le même identifiant, et l'historique d'une paire était rangé sous une autre."""
        index = end * 100 + random.randint(0, 99)
        while index in self._history_index:
            index += 1
        return index

    def _history_is_consistent(self, asset: str, period: int, h: dict[str, Any]) -> str | None:
        """Raison de rejeter un lot d'historique (mauvaise paire ou mauvaise période), sinon None."""
        times = sorted(c["time"] for c in h["candles"])
        if len(times) >= 5:
            steps = [b - a for a, b in zip(times, times[1:]) if b > a]
            if steps:
                step = sorted(steps)[len(steps) // 2]
                if abs(step - period) > 1:
                    return f"bougies espacées de {step:.0f}s au lieu de {period}s"
        points = [(c["time"], c["close"]) for c in h["candles"]] + list(h["ticks"])
        if not points:
            return None
        # référence : la bougie déjà connue la plus proche dans le temps (pour une page d'historique
        # ancien, c'est la plus vieille bougie déjà reçue) ; à défaut, le dernier tick. Comparer une
        # page d'il y a 3 jours au cours actuel rejetait de vrais historiques (l'OTC dérive de 5-8 %).
        df = self.store.candles(asset, period)
        ref_t, ref_px = None, None
        if len(df):
            lo, hi = min(t for t, _ in points), max(t for t, _ in points)
            known = df[(df["time"] < lo - period) | (df["time"] > hi + period)]
            if len(known):
                i = (known["time"] - (lo + hi) / 2).abs().idxmin()
                ref_t, ref_px = float(known.at[i, "time"]), float(known.at[i, "close"])
        if ref_px is None:
            last = self.store.last_tick.get(asset)
            if last:
                ref_t, ref_px = last
        if ref_px and ref_px > 0:
            near = min(points, key=lambda tp: abs(tp[0] - ref_t))[1]
            if abs(near / ref_px - 1) > 0.03:
                return f"cours {near:g} incompatible avec le cours voisin {ref_px:g}"
        return None

    def _on_history(self, data: Any, event: str = "") -> None:
        h = p.parse_history(data)
        asset, period = h["asset"], h["period"]
        requested_end = None
        if h["index"] is not None and h["index"] in self._history_index:
            if isinstance(h["index"], int) and h["index"] // 100 > 1_000_000_000:
                requested_end = h["index"] // 100  # l'identifiant contient l'heure demandée
            mapped = self._history_index.pop(h["index"])
            fut = self._history_waiters.pop(h["index"], None)
            if asset and asset != mapped[0]:
                log.warning("Historique ignoré : réponse pour %s reçue sur la requête de %s", asset, mapped[0])
                if fut and not fut.done():
                    fut.set_result(0)
                return
            asset, period = mapped
            if fut and not fut.done():
                fut.set_result(len(h["candles"]) + len(h["ticks"]))
        if not asset or not period:
            return
        period = int(period)
        bad = self._history_is_consistent(asset, period, h)
        if bad:
            log.warning("Historique %s %ss ignoré : %s", asset, period, bad)
            return
        times = [c["time"] for c in h["candles"]] + [t for t, _ in h["ticks"]]
        raw_last = max(times) if times else None
        if requested_end is None and raw_last and not self._ticks_accepted and event.startswith("updateHistoryNew"):
            # l'historique envoyé avec le graphique finit « maintenant » dans l'horloge du serveur :
            # il donne le décalage avant le premier tick (observé le 11/12 : fin brute = maintenant + 7200 s)
            drift = raw_last - time.time()
            cand = float(round(drift / 900) * 900)
            if abs(drift - cand) < 120 and cand != self.time_offset:
                log.info("Décalage horaire déduit de l'historique du graphique : %+.0fs", cand)
                self.time_offset = cand
        if requested_end is not None and self.time_offset:
            # réponse à loadHistoryPeriod : TOUTES les pages sont dans l'horloge décalée du serveur
            # (observé le 11/12 : deux pages consécutives à 150 min d'écart, la 1re « dans le futur »,
            # la 2e non ; juger chaque page à part recalait l'une et pas l'autre -> 2 h de décalage)
            shift = float(self.time_offset)
            if times and max(times) - shift > time.time() + 5:
                shift = None
        else:
            shift = self._history_shift(times, requested_end)
        if shift is None:
            log.warning("Historique %s %ss ignoré : horodatage impossible à recaler", asset, period)
            return
        if shift:
            h["candles"] = [{**c, "time": c["time"] - shift} for c in h["candles"]]
            h["ticks"] = [(t - shift, px) for t, px in h["ticks"]]
        times = [c["time"] for c in h["candles"]] + [t for t, _ in h["ticks"]]
        if times:
            hm = lambda t: time.strftime("%H:%M:%S", time.localtime(t))  # noqa: E731
            last_px = (h["ticks"][-1][1] if h["ticks"] else h["candles"][-1]["close"]) if times else None
            live = (self.store.last_tick.get(asset) or (None, None))[1]
            log.info("Historique %s %ss : %d points, du %s au %s (décalage retiré %+.0fs) "
                     "[%s, brut fin %s, demandé %s, maintenant %s, dernier cours %s, cours direct %s]",
                     asset, period, len(times), time.strftime("%d/%m %H:%M", time.localtime(min(times))),
                     time.strftime("%d/%m %H:%M", time.localtime(max(times))), shift, event or "?",
                     hm(raw_last), hm(requested_end) if requested_end else "-", hm(time.time()),
                     last_px, live)
        if h["candles"]:
            self.store.set_history(asset, period, h["candles"])
        if h["ticks"]:
            self.store.history_from_ticks(asset, period, h["ticks"])
        if period != 60 and h["ticks"]:
            self.store.history_from_ticks(asset, 60, h["ticks"])

    def _fix_tick_time(self, ts: float) -> float | None:
        """Les ticks sont temps réel : un écart de plus de 10 min avec l'horloge = fuseau horaire.
        Pocket Option décale ses timestamps selon le fuseau du profil ; on le retire (pas de 15 min).
        Le décalage ne change qu'après 5 ticks d'affilée qui le confirment : un tick isolé dans une
        autre horloge est écarté au lieu d'être rangé dans la mauvaise minute (mélange de flux)."""
        drift = ts - time.time()
        if abs(drift - self.time_offset) < 300:
            self._offset_candidate, self._offset_votes = None, 0
            self._ticks_accepted += 1
            return ts - self.time_offset
        candidate = round(drift / 900) * 900 if abs(drift) > 600 else 0.0
        if candidate == self._offset_candidate:
            self._offset_votes += 1
        else:
            self._offset_candidate, self._offset_votes = candidate, 1
        if self._ticks_accepted and self._offset_votes < 5:
            return None
        log.info("Décalage horaire Pocket Option : %+.0f s (corrigé)", candidate)
        self.time_offset = candidate
        self._offset_candidate, self._offset_votes = None, 0
        self._ticks_accepted += 1
        return ts - self.time_offset

    def _history_shift(self, times: list[float], requested_end: float | None = None) -> float | None:
        """Décalage à retirer d'un lot d'historique (ou None si aucun ne le place correctement).
        Pocket Option envoie certains historiques dans l'horloge décalée (comme les ticks) et
        d'autres à l'heure exacte. Un lot recalé ne peut pas finir après l'heure demandée : sinon
        des cours anciens seraient rangés dans les minutes en cours (bougies ouvertes à un niveau
        et fermées à un autre). Parmi les décalages possibles, on garde celui qui fait finir le lot
        au plus près de l'heure demandée."""
        if not times:
            return 0.0
        end = requested_end or time.time()
        last = max(times)
        candidates = {0.0, float(self.time_offset)}
        if last - end > 600:  # lot « dans le futur » : forcément décalé
            candidates.add(float(round((last - end) / 900) * 900))
        valid = [s for s in candidates if last - s <= end + 5]
        if not valid:
            return None
        return min(valid, key=lambda s: (end - (last - s), abs(s)))

    def _resolve_order(self, data: Any, error: Any) -> None:
        if isinstance(data, list):
            # nuit du 11-12/12 : confirmation reçue sous forme de liste ; on prend l'élément
            # qui porte l'identifiant d'une requête en attente, sinon le premier objet
            items = [d for d in data if isinstance(d, dict)]
            data = next((d for d in items if d.get("requestId") in self._order_waiters), items[0] if items else data)
        req_id = data.get("requestId") if isinstance(data, dict) else None
        fut = self._order_waiters.pop(req_id, None) if req_id is not None else None
        if fut is None and self._order_waiters:  # pas d'identifiant : on résout le plus ancien
            fut = self._order_waiters.pop(next(iter(self._order_waiters)))
        if fut and not fut.done():
            if error is not None:
                fut.set_exception(OrderRejected(f"Ordre refusé : {error}"))
            else:
                fut.set_result(data)

    async def _emit(self, name: str, data: Any) -> None:
        if self.on_event:
            res = self.on_event(name, data)
            if asyncio.iscoroutine(res):
                await res

    # ------------------------------------------------------------------ actions
    async def subscribe(self, asset: str, periods: list[int]) -> None:
        for per in periods:
            self.store.track(asset, per)
        self.subscriptions.add(asset)
        if self.authenticated:
            await self._subscribe_now(asset)

    async def _subscribe_all(self, assets: list[str]) -> None:
        for a in assets:
            await self._subscribe_now(a)

    async def _subscribe_now(self, asset: str) -> None:
        try:
            await self._send(p.encode_event("subfor", asset))
            await self._request_history(asset)
        except ConnectionError:
            pass

    async def _request_history(self, asset: str) -> None:
        # le décalage horaire se déduit des premiers ticks : on les attend un peu avant l'historique
        for _ in range(20):
            if self._ticks_accepted:
                break
            await asyncio.sleep(0.5)
        for per in sorted(self.store.periods(asset)):
            await self._send(p.encode_event("changeSymbol", {"asset": asset, "period": per}))
            # sans tick ni décalage connu, on attend l'historique du graphique qui donne le décalage
            for _ in range(10):
                if self._ticks_accepted or self.time_offset:
                    break
                await asyncio.sleep(0.3)
            await self.load_history(asset, per, count=300)

    async def load_history(self, asset: str, period: int, count: int = 300, end: int | None = None) -> None:
        # loadHistoryPeriod répond à l'heure exacte : on demande en heure réelle
        end = end or int(time.time())
        index = self._new_history_index(end)
        self._history_index[index] = (asset, period)
        await self._send(p.encode_event("loadHistoryPeriod", {
            "asset": asset, "index": index, "time": end, "offset": period * count, "period": period,
        }))

    async def load_history_pages(self, asset: str, period: int, pages: int = 10, per_page: int = 150,
                                 timeout: float = 8.0) -> int:
        """Historique long : Pocket Option renvoie ~150 bougies par requête. On remonte page par page,
        une paire à la fois, en attendant chaque réponse (des requêtes en rafale sont ignorées)."""
        received = 0
        async with self._history_lock:
            end = int(time.time())
            for _ in range(pages):
                n = 0
                for _attempt in range(2):
                    index = self._new_history_index(end)
                    fut: asyncio.Future = asyncio.get_running_loop().create_future()
                    self._history_waiters[index] = fut
                    self._history_index[index] = (asset, period)
                    await self._send(p.encode_event("loadHistoryPeriod", {
                        "asset": asset, "index": index, "time": end, "offset": period * per_page,
                        "period": period,
                    }))
                    try:
                        n = await asyncio.wait_for(fut, timeout)
                        break
                    except asyncio.TimeoutError:
                        self._history_waiters.pop(index, None)
                        self._history_index.pop(index, None)
                if not n:
                    break  # plus de réponse ou plus de données : on s'arrête là
                received += n
                end -= per_page * period
                await asyncio.sleep(0.2)
        log.info("Historique long %s %ss : %d points reçus", asset, period, received)
        return received

    async def wait_authenticated(self, timeout: float = 25) -> bool:
        end = time.time() + timeout
        while not self.authenticated and time.time() < end:
            await asyncio.sleep(0.5)
        return self.authenticated

    async def open_order(self, asset: str, direction: str, amount: float, expiry_s: int,
                         timeout: float = 10) -> OrderResult:
        if not self.authenticated:
            await self.wait_authenticated()
        if not self.authenticated:
            raise OrderNotSent("Non authentifié sur Pocket Option")
        req_id = random.randint(10**8, 10**9)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._order_waiters[req_id] = fut
        try:
            await self._send(p.encode_event("openOrder", {
                "asset": asset, "amount": round(float(amount), 2), "action": direction.lower(),
                "isDemo": 1 if self.is_demo else 0, "requestId": req_id, "optionType": 100,
                "time": int(expiry_s),
            }))
        except ConnectionError as e:
            self._order_waiters.pop(req_id, None)
            raise OrderNotSent(str(e)) from e
        try:
            data = await asyncio.wait_for(fut, timeout)
        finally:
            self._order_waiters.pop(req_id, None)
        if not isinstance(data, dict):  # confirmation dans un autre format : l'ordre est bien parti
            log.warning("Confirmation d'ordre inattendue : %s", str(data)[:300])
            return OrderResult("", None, {})
        return OrderResult(str(data.get("id", "")), _f(data.get("openPrice")), data)

    # ------------------------------------------------------------------- état
    def status(self) -> dict[str, Any]:
        return {
            "configured": self.env.has_credentials, "connected": self.connected,
            "authenticated": self.authenticated, "region": self.region,
            "account": "demo" if self.is_demo else "real", "balance": self.balance,
            "last_message_at": self.last_message_at or None, "last_error": self.last_error,
            "simulator": False,
        }


def _host(url: str) -> str:
    return url.split("//", 1)[-1].split("/", 1)[0]


def _f(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_close_payload(data: Any) -> list[dict[str, Any]]:
    """successcloseOrder -> [{id, profit}] (format variable selon les versions)."""
    deals: list[Any] = []
    if isinstance(data, dict):
        deals = data.get("deals") or [data]
    elif isinstance(data, list):
        deals = data
    out = []
    for d in deals:
        if isinstance(d, dict) and "id" in d:
            out.append({"id": str(d["id"]), "profit": _f(d.get("profit")), "close_price": _f(d.get("closePrice")),
                        "open_price": _f(d.get("openPrice"))})
    return out


__all__ = ["PocketOptionClient", "OrderResult", "OrderRejected", "OrderNotSent", "parse_close_payload"]
