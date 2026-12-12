"""Configuration : secrets depuis l'environnement, réglages modifiables depuis l'UI.

Les secrets (SSID, tokens) ne sont JAMAIS écrits en base ni renvoyés par l'API.
Les réglages fonctionnels (poids, seuils, risque…) sont stockés en SQLite (JSON).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

load_dotenv()

DEFAULT_WS_URLS_DEMO = [
    "wss://demo-api-eu.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://try-demo-eu.po.market/socket.io/?EIO=4&transport=websocket",
]
DEFAULT_WS_URLS_REAL = [
    "wss://api-eu.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://api-sc.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://api-hk.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://api-spb.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://api-fr.po.market/socket.io/?EIO=4&transport=websocket",
    "wss://api-us-north.po.market/socket.io/?EIO=4&transport=websocket",
]


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on", "oui"}


@dataclass
class EnvSettings:
    """Valeurs issues de l'environnement (.env). Lecture seule à l'exécution."""

    ssid: str = ""
    uid: int = 0
    is_demo: bool = True
    allow_real: bool = False
    ws_urls: list[str] = field(default_factory=list)
    simulator: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    api_token: str = ""
    db_path: str = "data/trading.db"
    timezone: str = "Europe/Paris"
    # Message d'authentification complet copié depuis le navigateur (champs gardés tels quels)
    auth_template: dict[str, Any] | None = None
    ssid_info: str = ""
    # Clé distincte pour le compte réel (copiée sur QT Real) ; sinon la clé principale est utilisée
    real_ssid: str = ""
    real_uid: int = 0
    real_auth_template: dict[str, Any] | None = None
    real_ssid_info: str = ""

    @classmethod
    def load(cls) -> "EnvSettings":
        raw_ssid = os.getenv("PO_SSID", "").strip()
        ssid_file = os.getenv("PO_SSID_FILE", "").strip()
        if not raw_ssid and ssid_file and Path(ssid_file).is_file():
            raw_ssid = Path(ssid_file).read_text(encoding="utf-8").strip()
        uid_env = os.getenv("PO_UID", "").strip()
        is_demo = _bool(os.getenv("PO_IS_DEMO"), True)
        session, uid, demo_from_msg = parse_ssid(raw_ssid)
        uid_val = int(uid_env) if uid_env.isdigit() else (uid or 0)
        if demo_from_msg is not None and os.getenv("PO_IS_DEMO") in (None, ""):
            is_demo = demo_from_msg
        urls = [u.strip() for u in os.getenv("PO_WS_URLS", "").split(",") if u.strip()]
        return cls(
            ssid=session,
            uid=uid_val,
            is_demo=is_demo,
            allow_real=_bool(os.getenv("PO_ALLOW_REAL_TRADING"), False),
            ws_urls=urls,
            simulator=_bool(os.getenv("PO_SIMULATOR"), False),
            host=os.getenv("APP_HOST", "127.0.0.1"),
            port=int(os.getenv("APP_PORT", "8000")),
            api_token=os.getenv("APP_API_TOKEN", ""),
            db_path=os.getenv("APP_DB_PATH", "data/trading.db"),
            timezone=os.getenv("APP_TIMEZONE", "Europe/Paris"),
            auth_template=parse_auth_payload(raw_ssid),
            ssid_info=describe_ssid(raw_ssid),
            **_real_credentials(os.getenv("PO_SSID_REAL", "").strip()),
        )

    def credentials(self, demo: bool) -> tuple[str, int, dict[str, Any] | None]:
        """(session, uid, message navigateur) pour le compte demandé."""
        if not demo and self.real_ssid:
            return self.real_ssid, self.real_uid or self.uid, self.real_auth_template
        return self.ssid, self.uid, self.auth_template

    def urls_for(self, demo: bool) -> list[str]:
        if self.ws_urls:
            return self.ws_urls
        return DEFAULT_WS_URLS_DEMO if demo else DEFAULT_WS_URLS_REAL

    @property
    def has_credentials(self) -> bool:
        return bool(self.ssid) and (self.uid > 0 or self.auth_template is not None)


SESSION_KEYS = ("session", "sessionToken")


def parse_auth_payload(raw: str) -> dict[str, Any] | None:
    """Le dictionnaire du message 42["auth",{...}] tel que copié, ou None.
    Tolère un texte coupé ou entouré de caractères parasites (copie sur téléphone)."""
    raw = (raw or "").strip().strip("'\"")
    start = raw.find('42["auth"')
    if start < 0:
        return None
    body = raw[start + 2:]
    end = body.rfind("]")
    if end > 0:
        try:
            data = json.loads(body[:end + 1])[1]
            if isinstance(data, dict):
                return data
        except (ValueError, IndexError, TypeError):
            pass
    # Repli : extraire les champs utiles un par un
    data: dict[str, Any] = {}
    for key in SESSION_KEYS:
        m = re.search(r'"%s"\s*:\s*"([^"]+)"' % key, body)
        if m:
            data[key] = m.group(1)
            break
    if not data:
        return None
    m = re.search(r'"uid"\s*:\s*"?(\d+)', body)
    if m:
        data["uid"] = int(m.group(1))
    m = re.search(r'"isDemo"\s*:\s*(\d)', body)
    data["isDemo"] = int(m.group(1)) if m else 1
    data.setdefault("platform", 2)
    return data


def _real_credentials(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    session, uid, _ = parse_ssid(raw)
    return {"real_ssid": session, "real_uid": uid or 0, "real_auth_template": parse_auth_payload(raw),
            "real_ssid_info": describe_ssid(raw)}


def describe_ssid(raw: str) -> str:
    """Diagnostic SANS afficher le secret : forme du PO_SSID lu."""
    if not raw:
        return "PO_SSID vide"
    data = parse_auth_payload(raw)
    if data is None:
        kind = "texte brut (session seule)" if '"' not in raw else "message illisible"
        return f"PO_SSID de {len(raw)} caractères, {kind}, sans uid"
    key = next((k for k in SESSION_KEYS if data.get(k)), None)
    tok = str(data.get(key, "")) if key else ""
    return (f"PO_SSID de {len(raw)} caractères ; champs : {', '.join(sorted(data))} ; "
            f"clé de session : {key or 'ABSENTE'} ({len(tok)} car.) ; uid : {'oui' if data.get('uid') else 'non'}")


def parse_ssid(raw: str) -> tuple[str, int | None, bool | None]:
    """Accepte soit la session seule, soit le message complet 42["auth",{...}]
    (clé "session" ou, dans les versions récentes, "sessionToken")."""
    if not raw:
        return "", None, None
    data = parse_auth_payload(raw)
    if data is not None:
        session = next((str(data[k]) for k in SESSION_KEYS if data.get(k)), "")
        uid = data.get("uid")
        uid = int(uid) if str(uid or "").strip().isdigit() else None   # l'uid arrive parfois en texte
        return session, uid, bool(data.get("isDemo", 1))
    return raw, None, None


# ---------------------------------------------------------------------------
# Réglages modifiables depuis l'interface (persistés en SQLite)
# ---------------------------------------------------------------------------

INDICATORS = ["rsi", "macd", "ema", "bollinger", "atr", "rvol"]


DEFAULT_NEW_WEIGHTS = {"stoch": 10.0, "cci": 10.0, "supertrend": 15.0}


class AnalysisProfile(BaseModel):
    """Profil d'analyse ; un pour l'OTC, un pour le marché réel (Yahoo)."""

    weights: dict[str, float] = Field(
        default_factory=lambda: {
            "rsi": 20, "macd": 20, "ema": 20, "bollinger": 15, "atr": 10, "rvol": 15, "ml": 0,
            "stoch": 10, "cci": 10, "supertrend": 15,
        }
    )
    call_threshold: float = Field(70, ge=50, le=100)
    put_threshold: float = Field(30, ge=0, le=50)
    min_confidence: float = Field(70, ge=50, le=100)
    min_aligned: int = Field(4, ge=1, le=7)
    lookback: int = Field(150, ge=50, le=1000)
    regime_filter: bool = True
    adx_trend_level: float = Field(25, ge=10, le=50)
    mtf_confirm: bool = True
    min_atr_pct: float = Field(0.003, ge=0, le=5, description="ATR minimum en % du prix")
    rsi_period: int = 14
    rsi_overbought: float = 70
    rsi_oversold: float = 30

    @field_validator("weights")
    @classmethod
    def _non_negative(cls, v: dict[str, float]) -> dict[str, float]:
        # réglages enregistrés avant l'ajout d'un indicateur : on complète avec son poids par défaut
        for k, x in DEFAULT_NEW_WEIGHTS.items():
            v.setdefault(k, x)
        return {k: max(0.0, float(x)) for k, x in v.items()}


class RiskSettings(BaseModel):
    daily_loss_limit_pct: float = Field(5, ge=0.1, le=100)
    max_trades_per_day: int = Field(10, ge=1, le=500)
    stake_mode: Literal["fixed", "percent"] = "fixed"
    stake_fixed: float = Field(1, ge=1)
    stake_percent: float = Field(1, ge=0.1, le=10)
    max_consecutive_losses: int = Field(3, ge=1, le=50)
    pause_minutes: int = Field(60, ge=1, le=1440)
    min_payout: float = Field(80, ge=0, le=100)
    max_data_age_s: int = Field(180, ge=10, le=3600)
    max_price_deviation_pct: float = Field(0.10, ge=0.001, le=10)
    safe_mode_drawdown_pct: float = Field(15, ge=1, le=100)
    paper_start_balance: float = Field(1000, ge=10)
    # Validation avant chaque trade automatique : la stratégie doit avoir gagné sur l'historique récent
    # de CETTE paire et de CETTE durée (backtest), et ne pas perdre sur les vrais trades récents.
    validation_enabled: bool = True
    validation_min_trades: int = Field(20, ge=5, le=500)
    validation_margin_pct: float = Field(3, ge=0, le=30, description="Points au-dessus du seuil de rentabilité")
    validation_live_trades: int = Field(10, ge=3, le=100)
    # Stratégie adaptative : si, sur une paire, les signaux inversés gagnent mieux (choix fait sur les
    # 70 % les plus anciens de l'historique, confirmé sur les 30 % les plus récents), on trade à l'inverse.
    validation_allow_inverse: bool = True


class NotificationSettings(BaseModel):
    browser: bool = True
    telegram: bool = False
    email: bool = False
    discord: bool = False
    sms: bool = False
    min_confidence: float = Field(70, ge=0, le=100, description="Mode silencieux en dessous")
    result_alerts: bool = True
    trade_alerts: bool = True    # trade ouvert (démo / réel)
    signal_alerts: bool = True   # chaque signal, même refusé ensuite
    payout_alerts: bool = False
    payout_alert_threshold: float = Field(90, ge=50, le=100)


class TradingSettings(BaseModel):
    mode: Literal["paper", "demo", "real"] = "paper"
    auto_trade: bool = False
    expiries: list[int] = Field(default_factory=lambda: [1, 5])
    watchlist: list[str] = Field(
        default_factory=lambda: ["EURUSD_otc", "GBPUSD_otc", "EURUSD", "GBPUSD", "BTCUSD"]
    )
    scan_interval_s: int = Field(15, ge=5, le=300)
    yahoo_poll_s: int = Field(30, ge=15, le=300)
    # paires réelles : si Yahoo est indisponible (ex. bloqué sur réseau mobile), analyser avec les prix PO
    real_fallback_pocket_option: bool = True
    # expiration (min) -> période des bougies (s) et période de confirmation (s)
    timeframes: dict[str, list[int]] = Field(
        default_factory=lambda: {"1": [60, 300], "3": [60, 300], "5": [300, 900], "15": [900, 3600]}
    )

    @field_validator("watchlist")
    @classmethod
    def _unique_watch(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for a in v:  # doublons retirés (nuit du 12/12 : EURNZD_otc présent deux fois), ordre conservé
            a = a.strip()
            if a and a not in out:
                out.append(a)
        return out

    @field_validator("expiries")
    @classmethod
    def _valid_exp(cls, v: list[int]) -> list[int]:
        bad = [x for x in v if x not in (1, 3, 5, 15)]
        if bad:
            raise ValueError(f"Expirations autorisées : 1, 3, 5, 15 (reçu {bad})")
        return sorted(set(v))


class Settings(BaseModel):
    profiles: dict[str, AnalysisProfile] = Field(
        default_factory=lambda: {"otc": AnalysisProfile(), "real": AnalysisProfile()}
    )
    risk: RiskSettings = Field(default_factory=RiskSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    trading: TradingSettings = Field(default_factory=TradingSettings)
    symbol_map: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_SYMBOL_MAP))

    def profile_for(self, kind: str) -> AnalysisProfile:
        return self.profiles.get(kind) or AnalysisProfile()


# Table de correspondance Pocket Option -> Yahoo Finance (modifiable dans l'UI)
DEFAULT_SYMBOL_MAP: dict[str, str] = {
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "JPY=X", "AUDUSD": "AUDUSD=X",
    "USDCAD": "CAD=X", "USDCHF": "CHF=X", "NZDUSD": "NZDUSD=X", "EURGBP": "EURGBP=X",
    "EURJPY": "EURJPY=X", "GBPJPY": "GBPJPY=X", "AUDCAD": "AUDCAD=X", "EURCHF": "EURCHF=X",
    "XAUUSD": "GC=F", "XAGUSD": "SI=F", "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD",
    "LTCUSD": "LTC-USD", "SP500": "^GSPC", "NASUSD": "^IXIC", "F40EUR": "^FCHI",
    "D30EUR": "^GDAXI", "#AAPL": "AAPL", "#MSFT": "MSFT", "#TSLA": "TSLA",
}
