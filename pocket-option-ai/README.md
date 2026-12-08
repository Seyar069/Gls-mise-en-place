# Pocket Option AI Assistant

Assistant de trading pour Pocket Option : analyse technique multi-indicateurs, indice de
confiance configurable, signaux **CALL / PUT / NO TRADE** (expirations 1, 3, 5, 15 min),
notifications multi-canaux, gestion des risques, paper trading, backtest et modèle ML léger.

> ⚠️ **Avertissement.** L'API Pocket Option n'est **pas officielle** : elle peut changer ou
> être bloquée à tout moment, et son usage automatisé peut contrevenir aux conditions du broker.
> Les options binaires ont une espérance négative tant qu'aucun avantage réel n'est démontré
> (avec un payout de 85 %, il faut plus de 54 % de trades gagnants juste pour être à l'équilibre).
> Aucun indicateur ni modèle ne garantit un gain. Utilisez **le compte démo et le paper trading**,
> validez par backtest, et ne risquez que de l'argent que vous pouvez perdre.

## Démarrage rapide

```bash
cd pocket-option-ai
python -m venv .venv && source .venv/bin/activate      # Python 3.11+
pip install -r requirements.txt
cp .env.example .env                                     # puis éditez .env
python -m app.main                                       # http://127.0.0.1:8000
```

Pour tester sans compte : `PO_SIMULATOR=true python -m app.main` (flux OTC synthétique local ;
les résultats obtenus sur ce flux n'ont **aucune** valeur prédictive).

Tests : `pytest` (27 tests, dont un faux serveur socket.io pour le client WebSocket).

### Récupérer le SSID

1. Connectez-vous sur pocketoption.com (compte **démo**), ouvrez les outils de développement → Réseau → WS.
2. Sélectionnez la connexion `…po.market/socket.io…` et cherchez le message envoyé `42["auth",{…}]`.
3. Copiez le message entier dans `PO_SSID` (l'UID et `isDemo` sont alors extraits), ou seulement
   la valeur `session` dans `PO_SSID` et l'UID dans `PO_UID`.

Le SSID n'est jamais écrit en base, jamais renvoyé par l'API et jamais journalisé. Pour éviter le
clair dans `.env`, utilisez `PO_SSID_FILE` (Docker secret, fichier monté depuis un coffre-fort…).
Il expire quand vous vous déconnectez du site : l'interface l'indique (« SSID refusé ou expiré »).

## Fonctionnement

```
                ┌──────────── Pocket Option (WebSocket socket.io) ─────────────┐
                │ ticks, actifs + payouts, historique, ordres, résultats       │
                └──────────────┬───────────────────────────────────────────────┘
 Yahoo Finance (yfinance)      │
   bougies réelles ──┐         ▼
                     ├──► data_router : "*_otc" → Pocket Option ; sinon → Yahoo
                     │         │   (+ horaires de marché, fraîcheur, écart Yahoo/PO)
                     │         ▼
                     │   moteur d'analyse : RSI, MACD, EMA 9/21, Bollinger, ATR, RVOL (+ ML)
                     │         │   régime ADX, confirmation multi-timeframe
                     │         ▼
                     │   signal + indice de confiance ──► notifications
                     │         │
                     │         ▼
                     └── gestion des risques ──► exécution paper / démo / réel ──► journal SQLite
```

| Module | Rôle |
|---|---|
| `app/pocket/protocol.py` | Décodage Engine.IO v4 / socket.io, y compris les événements binaires `451-[…]` |
| `app/pocket/client.py` | Connexion, auth SSID, reconnexion avec backoff, fallback multi-régions, keep-alive, ordres |
| `app/pocket/simulator.py` | Flux OTC synthétique pour tester sans compte |
| `app/data/router.py` | Choix de la source, contrôles de cohérence et de fraîcheur |
| `app/data/yahoo.py` | yfinance avec cache mémoire + SQLite, polling ≥ 15 s, backoff sur erreur / rate-limit |
| `app/data/market_hours.py` | Horaires forex, matières premières, indices US/EU, crypto 24/7 |
| `app/analysis/engine.py` | Indicateurs → votes pondérés → score 0–100 → direction |
| `app/analysis/ml.py` | Modèle scikit-learn, **un par type de données** (OTC / réel) |
| `app/risk.py` | Limites quotidiennes, pause après pertes, mise, mode safe, statistiques |
| `app/trading.py` | Paper trading, ordres démo / réel (verrouillés) |
| `app/backtest.py` | Rejeu de la stratégie sur l'historique |
| `app/notify/` | Navigateur (+ Web Push), Telegram, e-mail SMTP / SendGrid, Discord, SMS Twilio |
| `app/main.py` | API REST FastAPI + WebSocket temps réel + interface |
| `static/` | Interface web (JS sans build, graphiques TradingView Lightweight Charts embarqués) |

### Indice de confiance

Chaque indicateur vote dans [-1, 1] (positif = haussier) :

- **RSI** : retour à la moyenne en zone de surachat / survente, léger momentum au centre ;
- **MACD** : croisement récent = vote fort, sinon histogramme normalisé, divergences ;
- **EMA 9/21** : écart normalisé par l'ATR, croisement, position du prix ;
- **Bollinger** : %B (retour à la moyenne) ;
- **ATR** : filtre de volatilité (marché plat → NO TRADE) et momentum normalisé ;
- **RVOL** : confirmation par le volume. **Désactivé automatiquement** si le volume est absent ou
  peu fiable (cas fréquent du forex Yahoo) ; son poids est redistribué. Pour l'OTC, le « volume » est
  le nombre de ticks par bougie ;
- **ML** (optionnel) : 2p − 1, où p est la probabilité de hausse prédite par le modèle.

Score = 50 + 50 × moyenne pondérée. Avec le **filtre de régime**, les poids sont ajustés selon l'ADX
(tendance : EMA/MACD renforcés ; range : RSI/Bollinger renforcés). Un signal n'est émis que si :
score au-delà du seuil, confiance ≥ minimum, assez d'indicateurs alignés, ATR suffisant, tendance
supérieure non opposée (multi-timeframe), données fraîches et cohérentes, payout ≥ minimum.

L'analyse porte uniquement sur des **bougies clôturées** (pas de signal qui « repeint »), et un
seul signal est émis par bougie, actif et expiration.

| Expiration | Bougies analysées | Confirmation |
|---|---|---|
| 1 min | 1 min | 5 min |
| 3 min | 1 min | 5 min |
| 5 min | 5 min | 15 min |
| 15 min | 15 min | 1 h |

(modifiable dans `trading.timeframes`)

### Paires non-OTC (Yahoo Finance)

- La table de correspondance (`EURUSD → EURUSD=X`, `XAUUSD → GC=F`, `BTCUSD → BTC-USD`,
  `SP500 → ^GSPC`…) est éditable dans les réglages.
- Hors séance (week-end forex, nuit pour les indices…) : aucun signal.
- Si la dernière donnée Yahoo est trop ancienne, ou si son prix s'écarte trop du prix Pocket Option
  pour le même actif, le signal passe en **NO TRADE** avec un avertissement.
- **Repli Pocket Option** (réglage activé par défaut) : si Yahoo est indisponible (bloqué sur certains
  réseaux mobiles, rate-limit…), l'actif réel est analysé avec les prix Pocket Option. La source affichée
  devient « Pocket Option (repli) » et le contrôle de cohérence Yahoo/PO est alors impossible.
- Hors repli, le prix Pocket Option d'un actif réel sert **uniquement** à ce contrôle : il n'entre jamais dans
  le calcul des indicateurs ni dans l'entraînement. Le module ML refuse tout jeu de données mélangeant
  les deux sources.

### Gestion des risques

Limite de perte quotidienne (% du capital du début de journée), nombre max de trades par jour, mise
fixe ou en % du solde (plafonnée à la perte encore autorisée), pause après N pertes consécutives,
payout minimum, données fraîches et cohérentes, un seul trade ouvert par actif, et **mode safe** :
au-delà d'un drawdown donné, le trading réel est coupé et l'application repasse en paper trading.

### Trading réel

Désactivé par défaut. Il faut à la fois :
1. `PO_ALLOW_REAL_TRADING=true` dans `.env` ;
2. taper « JE CONFIRME LE TRADING REEL » dans l'interface (valable pour la session serveur en cours ;
   au redémarrage, l'application repasse toujours en paper trading).

### Notifications

Chaque notification contient : actif, type (OTC / réel), source des données, direction,
expiration, confiance, payout et horodatage. Les canaux s'activent dans les réglages, les
identifiants se mettent dans `.env`. Le « mode silencieux » coupe les notifications sous un seuil
de confiance ; les alertes de résultat et de payout sont optionnelles. Le Web Push (onglet fermé)
nécessite `pip install pywebpush` et une paire de clés VAPID.

## API

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/status` | Connexion, mode, état du risque, canaux, modèles |
| GET | `/api/assets?filter=all\|otc\|real` | Actifs, payout, badge, source, horaires |
| GET | `/api/analysis/{asset}?expiry=1` | Analyse détaillée |
| GET | `/api/candles/{asset}?tf=60` | Bougies + EMA / Bollinger + marqueurs de signaux |
| GET | `/api/signals`, `/api/trades` | Historiques |
| GET | `/api/export/trades.csv`, `/api/export/signals.csv` | Exports CSV |
| GET | `/api/performance?mode=paper` | Win rate, profit factor, drawdown, courbe d'équité (global / OTC / réel) |
| GET/PUT | `/api/settings` | Réglages |
| POST | `/api/trade` | Trade manuel (passe par la gestion des risques) |
| POST | `/api/backtest`, `/api/ml/train` | Backtest, entraînement |
| POST | `/api/notify/test` | Test d'un canal |
| WS | `/ws` | Flux temps réel (statut, analyses, signaux, trades, notifications) |

Si `APP_API_TOKEN` est défini, toutes les routes exigent l'en-tête `X-API-Token`. Le serveur écoute
par défaut sur `127.0.0.1` : ne l'exposez pas sur Internet sans jeton et sans HTTPS.

## Limites connues

- Le protocole Pocket Option a été implémenté d'après les bibliothèques open source
  (BinaryOptionsToolsV2, pocketoptionapi…) et testé contre un faux serveur, **pas contre les
  serveurs réels**. Les noms d'événements et formats peuvent différer selon les versions : le parsing
  est défensif, mais vérifiez en démo (logs `pocket`) avant toute chose.
- Le format exact du champ `profit` des résultats de trade varie ; en cas de doute, le résultat est
  déduit des prix d'entrée et de sortie.
- Les jours fériés ne sont pas gérés dans les horaires de marché ; la fraîcheur des données Yahoo sert
  de second garde-fou.
- Yahoo Finance n'est pas un flux temps réel garanti : retards, trous et limites de requêtes sont
  possibles.
- Données OTC pour le backtest : l'historique est chargé depuis la connexion Pocket Option
  (`loadHistoryPeriod`). Le paquet `otcharts` peut servir de source alternative.
