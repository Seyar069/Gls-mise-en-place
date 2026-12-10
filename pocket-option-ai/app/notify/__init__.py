"""Notifications multi-canaux : navigateur, Telegram, e-mail (SMTP/SendGrid), Discord, SMS (Twilio).

Les identifiants sont lus dans l'environnement ; l'UI ne fait qu'activer/désactiver les canaux.
Telegram utilise directement l'API Bot HTTP (même service que python-telegram-bot,
sans dépendance supplémentaire).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Awaitable, Callable

import httpx

from ..config import NotificationSettings

log = logging.getLogger("notify")

KIND_LABEL = {"otc": "OTC", "real": "Réel"}
SOURCE_LABEL = {"pocket_option": "Pocket Option", "yahoo": "Yahoo Finance"}
ARROW = {"CALL": "🟢 CALL ▲", "PUT": "🔴 PUT ▼"}


def format_signal(s: dict[str, Any]) -> tuple[str, str]:
    ts = datetime.fromtimestamp(s["ts"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    title = f"{ARROW.get(s['direction'], s['direction'])} {s['asset']} — {s['expiry_min']} min"
    payout = f"{s['payout']:.0f}%" if s.get("payout") is not None else "n/d"
    body = (
        f"Actif : {s['asset']}\n"
        f"Type : {KIND_LABEL.get(s['kind'], s['kind'])}\n"
        f"Source des données : {SOURCE_LABEL.get(s['source'], s['source'])}\n"
        f"Direction : {s['direction']}\n"
        f"Expiration : {s['expiry_min']} min\n"
        f"Confiance : {s['confidence']:.1f} %\n"
        f"Payout : {payout}\n"
        f"Horodatage : {ts}"
    )
    return title, body


def _px(x: Any) -> str:
    return "n/d" if x is None else f"{x:.6g}"


def format_result(t: dict[str, Any]) -> tuple[str, str]:
    emoji = {"win": "✅", "loss": "❌", "draw": "➖"}.get(t["result"], "")
    title = f"{emoji} {t['result'].upper()} {t['asset']} {t['direction']} ({t['mode']})"
    body = (f"Actif : {t['asset']} ({KIND_LABEL.get(t['kind'], t['kind'])})\nDirection : {t['direction']}\n"
            f"Mise : {t['amount']}\nRésultat : {t['result']}\nPnL : {t['pnl']:+.2f}\n"
            f"Entrée : {_px(t.get('entry_price'))} → Sortie : {_px(t.get('exit_price'))}")
    return title, body


def format_trade_opened(t: dict[str, Any]) -> tuple[str, str]:
    arrow = "▲" if t["direction"] == "CALL" else "▼"
    title = f"🟢 Trade {t['mode']} ouvert : {t['asset']} {t['direction']} {arrow}"
    body = (f"Actif : {t['asset']} ({KIND_LABEL.get(t['kind'], t['kind'])})\nDirection : {t['direction']}\n"
            f"Expiration : {t['expiry_min']} min\nMise : {t['amount']}\nPayout : {t.get('payout') or '?'}%\n"
            f"Confiance : {t.get('confidence') or '?'}\nEntrée : {_px(t.get('entry_price'))}")
    return title, body


class Notifier:
    def __init__(self, browser_broadcast: Callable[[dict[str, Any]], Awaitable[None]], db=None):
        self.browser_broadcast = browser_broadcast
        self.db = db
        self.env = os.environ

    def configured(self) -> dict[str, bool]:
        e = self.env.get
        return {
            "browser": True,
            "webpush": bool(e("VAPID_PRIVATE_KEY") and e("VAPID_PUBLIC_KEY")),
            "telegram": bool(e("TELEGRAM_BOT_TOKEN") and e("TELEGRAM_CHAT_ID")),
            "email": bool((e("SMTP_HOST") or e("SENDGRID_API_KEY")) and e("SMTP_TO")),
            "discord": bool(e("DISCORD_WEBHOOK_URL")),
            "sms": bool(e("TWILIO_ACCOUNT_SID") and e("TWILIO_AUTH_TOKEN") and e("TWILIO_FROM") and e("TWILIO_TO")),
        }

    async def send(self, title: str, body: str, cfg: NotificationSettings, category: str,
                   payload: dict[str, Any] | None = None, only: list[str] | None = None) -> dict[str, str]:
        enabled = {
            "browser": cfg.browser, "telegram": cfg.telegram, "email": cfg.email,
            "discord": cfg.discord, "sms": cfg.sms,
        }
        channels = only or [c for c, on in enabled.items() if on]
        conf = self.configured()
        tasks, names = [], []
        for c in channels:
            if c != "browser" and not conf.get(c):
                continue
            names.append(c)
            tasks.append(getattr(self, f"_{c}")(title, body, category, payload or {}))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out = {}
        for n, r in zip(names, results):
            out[n] = "ok" if not isinstance(r, Exception) else f"erreur : {r}"
            if isinstance(r, Exception):
                log.warning("Notification %s échouée : %s", n, r)
        for c in channels:
            out.setdefault(c, "non configuré (.env)")
        return out

    # ---- canaux ---------------------------------------------------------
    async def _browser(self, title: str, body: str, category: str, payload: dict[str, Any]) -> None:
        await self.browser_broadcast({"type": "notification", "category": category, "title": title,
                                      "body": body, "data": payload})
        if self.configured()["webpush"] and self.db is not None:
            await asyncio.to_thread(self._webpush, title, body)

    def _webpush(self, title: str, body: str) -> None:
        try:
            from pywebpush import WebPushException, webpush
        except ImportError:
            return
        for sub in self.db.push_subscriptions():
            try:
                webpush(sub, json.dumps({"title": title, "body": body}),
                        vapid_private_key=self.env["VAPID_PRIVATE_KEY"],
                        vapid_claims={"sub": self.env.get("VAPID_SUBJECT", "mailto:admin@example.com")})
            except WebPushException as e:
                if getattr(e, "response", None) is not None and e.response.status_code in (404, 410):
                    self.db.delete_push_subscription(sub["endpoint"])

    async def _telegram(self, title: str, body: str, category: str, payload: dict[str, Any]) -> None:
        url = f"https://api.telegram.org/bot{self.env['TELEGRAM_BOT_TOKEN']}/sendMessage"
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(url, json={"chat_id": self.env["TELEGRAM_CHAT_ID"], "text": f"{title}\n\n{body}"})
            r.raise_for_status()

    async def _discord(self, title: str, body: str, category: str, payload: dict[str, Any]) -> None:
        color = 0x22C55E if "CALL" in title or "WIN" in title else 0xEF4444 if ("PUT" in title or "LOSS" in title) else 0x3B82F6
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(self.env["DISCORD_WEBHOOK_URL"], json={
                "embeds": [{"title": title, "description": body, "color": color}]})
            r.raise_for_status()

    async def _email(self, title: str, body: str, category: str, payload: dict[str, Any]) -> None:
        to = [a.strip() for a in self.env["SMTP_TO"].split(",") if a.strip()]
        sender = self.env.get("SMTP_FROM") or self.env.get("SMTP_USER") or "bot@localhost"
        if self.env.get("SENDGRID_API_KEY") and not self.env.get("SMTP_HOST"):
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post("https://api.sendgrid.com/v3/mail/send", headers={
                    "Authorization": f"Bearer {self.env['SENDGRID_API_KEY']}"}, json={
                    "personalizations": [{"to": [{"email": a} for a in to]}], "from": {"email": sender},
                    "subject": title, "content": [{"type": "text/plain", "value": body}]})
                r.raise_for_status()
            return

        def _smtp() -> None:
            msg = EmailMessage()
            msg["Subject"], msg["From"], msg["To"] = title, sender, ", ".join(to)
            msg.set_content(body)
            port = int(self.env.get("SMTP_PORT", "587"))
            cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
            with cls(self.env["SMTP_HOST"], port, timeout=15) as s:
                if port != 465 and self.env.get("SMTP_STARTTLS", "true").lower() == "true":
                    s.starttls()
                if self.env.get("SMTP_USER"):
                    s.login(self.env["SMTP_USER"], self.env.get("SMTP_PASSWORD", ""))
                s.send_message(msg)

        await asyncio.to_thread(_smtp)

    async def _sms(self, title: str, body: str, category: str, payload: dict[str, Any]) -> None:
        sid = self.env["TWILIO_ACCOUNT_SID"]
        async with httpx.AsyncClient(timeout=10, auth=(sid, self.env["TWILIO_AUTH_TOKEN"])) as c:
            r = await c.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data={
                "From": self.env["TWILIO_FROM"], "To": self.env["TWILIO_TO"], "Body": f"{title}\n{body}"[:1500]})
            r.raise_for_status()
