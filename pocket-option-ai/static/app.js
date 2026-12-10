/* Pocket Option AI Assistant — interface (vanilla JS, aucune étape de build). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = {
  token: localStorage.getItem("apiToken") || "",
  settings: null, status: null, assets: [], filter: "all", search: "",
  selected: localStorage.getItem("selAsset") || "EURUSD_otc", expiry: 1,
  analysis: {}, profile: "otc", perfMode: "paper",
};
const SRC = { pocket_option: "Pocket Option", yahoo: "Yahoo Finance" };
const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleTimeString() : "—";
const fmtDate = (ts) => ts ? new Date(ts * 1000).toLocaleString() : "—";
const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x)) ? "—" : Number(x).toFixed(d);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (state.token) headers["X-API-Token"] = state.token;
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401) {
    const t = prompt("Jeton API (APP_API_TOKEN) :");
    if (t) { state.token = t; localStorage.setItem("apiToken", t); return api(path, opts); }
  }
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body?.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : r.statusText);
  return body;
}

function toast(title, body = "", cls = "") {
  const el = document.createElement("div");
  el.className = `toast ${cls}`;
  el.innerHTML = `<b>${esc(title)}</b>${esc(body)}`;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), 9000);
}

// ------------------------------------------------------------------ onglets
$$(".tabs button").forEach((b) => b.onclick = () => {
  $$(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "journal") loadJournal();
  if (b.dataset.tab === "perf") loadPerf();
  if (b.dataset.tab === "lab") renderModels();
  if (b.dataset.tab === "settings") renderSettings();
});
function seg(sel, attr, cb) {
  $$(`${sel} button`).forEach((b) => b.onclick = () => {
    $$(`${sel} button`).forEach((x) => x.classList.toggle("active", x === b));
    cb(b.dataset[attr]);
  });
}

// ------------------------------------------------------------------ temps réel
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws${state.token ? "?token=" + encodeURIComponent(state.token) : ""}`);
  ws.onmessage = (ev) => handleMsg(JSON.parse(ev.data));
  ws.onclose = () => { $("#po-status").textContent = "Serveur déconnecté"; $("#po-status").className = "pill bad"; setTimeout(connectWS, 3000); };
  const ping = setInterval(() => ws.readyState === 1 ? ws.send("ping") : clearInterval(ping), 25000);
}

function handleMsg(m) {
  switch (m.type) {
    case "status": renderStatus(m.data); break;
    case "analysis":
      m.data.forEach((a) => state.analysis[`${a.asset}|${a.expiry_min}`] = a);
      $("#scan-time").textContent = "scan " + new Date().toLocaleTimeString();
      renderOpps(); renderAnalysis(); break;
    case "signal": addLiveSignal(m.data); break;
    case "notification": showNotification(m); break;
    case "trade_opened": toast(`Trade ouvert (${m.data.mode})`, `${m.data.asset} ${m.data.direction} ${m.data.expiry_min} min — mise ${m.data.amount}`); break;
    case "trade_closed": break; // la notification « result » s'en charge
    case "risk_block": toast(`Trade bloqué : ${m.data.asset}`, m.data.reasons.join("\n"), "err"); break;
  }
}

function showNotification(m) {
  const dir = m.data?.direction || "";
  toast(m.title, m.body, dir);
  if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
    new Notification(m.title, { body: m.body, tag: m.title });
  }
}

// ------------------------------------------------------------------ statut
function renderStatus(s) {
  state.status = s;
  const po = s.pocket_option;
  const el = $("#po-status");
  if (po.simulator) { el.textContent = "Simulateur OTC local"; el.className = "pill warn"; }
  else if (!po.configured) { el.textContent = "SSID non configuré"; el.className = "pill bad"; el.title = po.last_error || ""; }
  else if (po.authenticated) { el.textContent = `Connecté · ${po.region}`; el.className = "pill ok"; el.title = ""; }
  else { el.textContent = po.connected ? "Authentification…" : "Reconnexion…"; el.className = "pill bad"; el.title = po.last_error || ""; }
  $("#acct").textContent = `Compte ${po.account === "real" ? "RÉEL" : "démo"}`;
  $("#acct").className = "pill " + (po.account === "real" ? "bad" : "ok");
  const r = s.risk;
  $("#balance").textContent = `Solde ${s.mode} : ${fmt(r.balance)}`;
  let rtxt = `${r.trades_today}/${r.max_trades} trades · PnL ${fmt(r.pnl_today)}`;
  let rcls = "pill";
  if (r.paused_until) { rtxt += ` · PAUSE jusqu'à ${fmtTime(r.paused_until)}`; rcls += " bad"; }
  if (r.loss_limit_reached) { rtxt += " · LIMITE DE PERTE"; rcls += " bad"; }
  if (r.safe_mode_triggered) { rtxt += " · MODE SAFE"; rcls += " bad"; }
  $("#risk-pill").textContent = rtxt; $("#risk-pill").className = rcls;
  if (document.activeElement !== $("#mode")) $("#mode").value = s.mode;
  $("#auto-trade").checked = s.auto_trade;
}

// ------------------------------------------------------------------ actifs
async function loadAssets() {
  try { state.assets = await api(`/api/assets?filter=${state.filter}`); renderAssets(); } catch (e) { console.error(e); }
}
function renderAssets() {
  const minPay = state.settings?.risk.min_payout ?? 80;
  const q = state.search.toLowerCase();
  $("#asset-list").innerHTML = state.assets.filter((a) => !q || a.symbol.toLowerCase().includes(q) || a.name.toLowerCase().includes(q)).map((a) => `
    <div class="item ${a.symbol === state.selected ? "sel" : ""}" data-s="${esc(a.symbol)}">
      <div class="row1">
        <span><span class="star ${a.watched ? "on" : ""}" data-w="${esc(a.symbol)}" title="Surveiller">★</span> <b>${esc(a.symbol)}</b></span>
        <span class="badge ${a.is_otc ? "otc" : "real"}">${esc(a.badge)}</span>
      </div>
      <div class="row2">
        <span class="${a.payout == null ? "" : a.payout >= minPay ? "payout-ok" : "payout-low"}">Payout ${a.payout == null ? "—" : a.payout + "%"}</span>
        <span title="${esc(a.market_note)}">${a.market_open ? "● ouvert" : "○ fermé"}</span>
      </div>
      <div class="row2"><span>${SRC[a.source]}</span><span>${a.price ? fmt(a.price, 5) : ""} ${a.last_tick ? fmtTime(a.last_tick) : ""}</span></div>
    </div>`).join("") || `<p class="muted">Aucun actif (connexion Pocket Option requise pour la liste complète).</p>`;
  $$("#asset-list .item").forEach((el) => el.onclick = (e) => {
    if (e.target.dataset.w) return toggleWatch(e.target.dataset.w);
    selectAsset(el.dataset.s);
  });
}
async function toggleWatch(sym) {
  const s = structuredClone(state.settings);
  const wl = s.trading.watchlist;
  s.trading.watchlist = wl.includes(sym) ? wl.filter((x) => x !== sym) : [...wl, sym];
  await saveSettings(s); loadAssets();
}
function selectAsset(sym) {
  state.selected = sym; localStorage.setItem("selAsset", sym);
  renderAssets(); loadChart(); refreshAnalysis();
}

// ------------------------------------------------------------------ graphique
// Lightweight Charts affiche l'heure UTC par défaut : on force l'heure locale du téléphone.
const pad2 = (n) => String(n).padStart(2, "0");
const localTime = (t) => { const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
const LOCAL_TIME = {
  localization: { timeFormatter: (t) => { const d = new Date(t * 1000); return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)} ${localTime(t)}`; } },
  tickMarkFormatter: (t, type) => { const d = new Date(t * 1000); return type < 3 ? `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}` : localTime(t); },
};
let chart, candleSeries, lines = {};
function initChart() {
  if (!window.LightweightCharts) { $("#chart").innerHTML = '<p class="muted">Lightweight Charts indisponible (CDN bloqué ?)</p>'; return; }
  chart = LightweightCharts.createChart($("#chart"), {
    layout: { background: { color: "#121826" }, textColor: "#8a94a8" },
    grid: { vertLines: { color: "#1b2336" }, horzLines: { color: "#1b2336" } },
    localization: LOCAL_TIME.localization,
    timeScale: { timeVisible: true, secondsVisible: false, tickMarkFormatter: LOCAL_TIME.tickMarkFormatter }, rightPriceScale: { borderColor: "#243049" },
    autoSize: true,
  });
  candleSeries = chart.addCandlestickSeries({ upColor: "#16a34a", downColor: "#dc2626", wickUpColor: "#16a34a", wickDownColor: "#dc2626", borderVisible: false, priceFormat: { type: "price", precision: 5, minMove: 0.00001 } });
  const mk = (color, style = 0) => chart.addLineSeries({ color, lineWidth: 1, lineStyle: style, priceLineVisible: false, lastValueVisible: false });
  lines = { ema9: mk("#f59e0b"), ema21: mk("#3b82f6"), bb_upper: mk("#6b7280", 2), bb_lower: mk("#6b7280", 2) };
}
async function loadChart() {
  const tf = state.settings?.trading.timeframes[String(state.expiry)]?.[0] || 60;
  $("#chart-title").textContent = `${state.selected} · bougies ${tf / 60} min`;
  if (!chart) return;
  try {
    const d = await api(`/api/candles/${encodeURIComponent(state.selected)}?tf=${tf}`);
    candleSeries.setData(d.candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
    for (const k in lines) lines[k].setData(d.overlays[k] || []);
    const times = new Set(d.candles.map((c) => c.time));
    candleSeries.setMarkers(d.markers.filter((m) => times.has(m.time)).sort((a, b) => a.time - b.time).map((m) => ({
      time: m.time, position: m.direction === "CALL" ? "belowBar" : "aboveBar",
      color: m.direction === "CALL" ? "#16a34a" : "#dc2626", shape: m.direction === "CALL" ? "arrowUp" : "arrowDown",
      text: `${m.direction} ${fmt(m.confidence, 0)}`,
    })));
    if (d.error) toast("Graphique", d.error, "err");
  } catch (e) { console.warn(e); }
}

// ------------------------------------------------------------------ analyse
async function refreshAnalysis() {
  try {
    const a = await api(`/api/analysis/${encodeURIComponent(state.selected)}?expiry=${state.expiry}`);
    state.analysis[`${a.asset}|${a.expiry_min}`] = a; renderAnalysis();
  } catch (e) { $("#analysis").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}
function renderAnalysis() {
  const a = state.analysis[`${state.selected}|${state.expiry}`];
  if (!a) { $("#analysis").innerHTML = '<p class="muted">En attente…</p>'; return; }
  const s = a.signal, d = a.data;
  const prof = state.settings?.profiles[a.kind];
  const dirCls = s.direction === "CALL" ? "CALL" : s.direction === "PUT" ? "PUT" : "NT";
  $("#chart-meta").innerHTML = `
    <span class="badge ${a.kind}">${a.kind === "otc" ? "OTC" : "Réel"}</span>
    <span>Source : <b>${SRC[a.source]}</b>${d.fallback ? " <span class=\"warn\">(repli, Yahoo indisponible)</span>" : d.yahoo_symbol ? " (" + esc(d.yahoo_symbol) + ")" : ""}</span>
    <span>Dernière mise à jour : ${fmtTime(d.last_update)}${d.age_s != null ? ` (âge ${fmt(d.age_s, 0)} s)` : ""}</span>
    <span>Payout : ${a.payout == null ? "—" : a.payout + "%"}</span>
    ${d.deviation_pct != null ? `<span>Écart Yahoo/PO : ${fmt(d.deviation_pct, 4)}%</span>` : ""}
    ${d.market_note ? `<span>${esc(d.market_note)}</span>` : ""}
    ${(d.warnings || []).map((w) => `<span class="warn">⚠ ${esc(w)}</span>`).join("")}`;
  const votes = Object.entries(s.votes).map(([k, v]) => {
    const w = s.effective_weights[k];
    const left = v >= 0 ? 50 : 50 + v * 50, width = Math.abs(v) * 50;
    return `<span>${k.toUpperCase()}</span>
      <div class="vbar"><span style="left:${left}%;width:${width}%;background:${v >= 0 ? "var(--call)" : "var(--put)"}"></span></div>
      <span>${fmt(v, 2)}</span><span class="muted">${w == null ? "off" : fmt(w, 0) + "%"}</span>`;
  }).join("");
  const v = s.values;
  $("#analysis").innerHTML = `
    <div class="card-head"><span class="big-dir"><span class="badge ${dirCls}" style="font-size:18px">${s.direction}</span></span>
      <span>Score <b>${fmt(s.score, 1)}</b> · Confiance <b>${fmt(s.confidence, 1)}%</b> · ${s.aligned}/${s.required_aligned || "—"} alignés · régime <b>${s.regime}</b>${s.mtf_trend ? " · tendance sup. " + s.mtf_trend : ""}</span></div>
    <div class="gauge"><div class="th" style="left:${prof?.put_threshold ?? 30}%"></div><div class="th" style="left:${prof?.call_threshold ?? 70}%"></div><div class="needle" style="left:${s.score}%"></div></div>
    <div class="votes">${votes}</div>
    <ul class="reasons">${s.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
    <div class="kv">
      <div>RSI ${fmt(v.rsi, 1)}</div><div>MACD hist ${fmt(v.macd_hist, 6)}</div><div>EMA9 ${fmt(v.ema9, 5)}</div><div>EMA21 ${fmt(v.ema21, 5)}</div>
      <div>%B ${fmt(v.bb_pct_b, 2)}</div><div>ATR ${fmt(v.atr_pct, 4)}%</div><div>RVOL ${v.rvol == null ? "off" : fmt(v.rvol, 2)}</div><div>ADX ${fmt(v.adx, 1)}</div><div>Stoch ${fmt(v.stoch_k, 1)}</div><div>CCI ${fmt(v.cci, 0)}</div><div>SuperTrend ${v.supertrend == null ? "—" : v.supertrend > 0 ? "▲" : "▼"}</div>
    </div>`;
}
function renderOpps() {
  const all = Object.values(state.analysis).sort((a, b) => {
    const ta = a.signal.direction !== "NO TRADE", tb = b.signal.direction !== "NO TRADE";
    return tb - ta || b.signal.confidence - a.signal.confidence;
  });
  $("#opps").innerHTML = all.map((a) => {
    const s = a.signal, cls = s.direction === "CALL" ? "CALL" : s.direction === "PUT" ? "PUT" : "NT";
    return `<div class="item" data-s="${esc(a.asset)}" data-e="${a.expiry_min}">
      <div class="row1"><b>${esc(a.asset)}</b><span class="badge ${cls}">${s.direction}</span></div>
      <div class="row2"><span>${a.expiry_min} min · ${fmt(s.confidence, 1)}%</span><span>${a.payout == null ? "" : a.payout + "%"} · <span class="badge ${a.kind}">${a.kind === "otc" ? "OTC" : "Réel"}</span></span></div>
    </div>`;
  }).join("") || '<p class="muted">Aucune analyse (ajoutez des actifs à la surveillance ★).</p>';
  $$("#opps .item").forEach((el) => el.onclick = () => {
    state.expiry = Number(el.dataset.e);
    $$("#expiry-sel button").forEach((b) => b.classList.toggle("active", b.dataset.e === el.dataset.e));
    selectAsset(el.dataset.s);
  });
}
function addLiveSignal(s) {
  const el = document.createElement("div");
  el.className = "item";
  el.innerHTML = `<div class="row1"><b>${esc(s.asset)}</b><span class="badge ${s.direction}">${s.direction}</span></div>
    <div class="row2"><span>${s.expiry_min} min · ${fmt(s.confidence, 1)}% · ${SRC[s.source]}</span><span>${fmtTime(s.ts)}</span></div>`;
  $("#live-signals").prepend(el);
  while ($("#live-signals").children.length > 30) $("#live-signals").lastChild.remove();
}
async function manualTrade(direction) {
  if (!confirm(`Ouvrir un trade ${direction} sur ${state.selected} (${state.expiry} min) en mode ${state.status?.mode} ?`)) return;
  try {
    const r = await api("/api/trade", { method: "POST", body: JSON.stringify({ asset: state.selected, expiry: state.expiry, direction }) });
    if (!r.ok) toast("Trade refusé", r.reasons.join("\n"), "err");
  } catch (e) { toast("Erreur", e.message, "err"); }
}
$("#btn-call").onclick = () => manualTrade("CALL");
$("#btn-put").onclick = () => manualTrade("PUT");

// ------------------------------------------------------------------ journal
async function loadJournal() {
  const [trades, sigs] = await Promise.all([api("/api/trades"), api("/api/signals?limit=300")]);
  $("#trades-table").innerHTML = `<tr><th>Ouvert</th><th>Mode</th><th>Actif</th><th>Type</th><th>Source</th><th>Dir.</th><th>Exp.</th><th>Mise</th><th>Payout</th><th>Conf.</th><th>Entrée</th><th>Sortie</th><th>Résultat</th><th>PnL</th></tr>` +
    trades.map((t) => `<tr><td>${fmtDate(t.opened_at)}</td><td>${t.mode}</td><td>${esc(t.asset)}</td><td>${t.kind}</td><td>${SRC[t.source] || t.source}</td><td>${t.direction}</td><td>${t.expiry_min}m</td><td>${fmt(t.amount)}</td><td>${fmt(t.payout, 0)}%</td><td>${fmt(t.confidence, 1)}</td><td>${fmt(t.entry_price, 5)}</td><td>${fmt(t.exit_price, 5)}</td><td class="${t.result || ""}">${t.result || "en cours"}</td><td class="${t.result || ""}">${t.pnl == null ? "" : fmt(t.pnl)}</td></tr>`).join("");
  $("#signals-table").innerHTML = `<tr><th>Heure</th><th>Actif</th><th>Type</th><th>Source</th><th>Dir.</th><th>Exp.</th><th>Score</th><th>Conf.</th><th>Payout</th><th>Régime</th><th>Alignés</th><th>Raisons</th></tr>` +
    sigs.map((s) => `<tr><td>${fmtDate(s.ts)}</td><td>${esc(s.asset)}</td><td>${s.kind}</td><td>${SRC[s.source]}</td><td>${s.direction}</td><td>${s.expiry_min}m</td><td>${fmt(s.score, 1)}</td><td>${fmt(s.confidence, 1)}</td><td>${s.payout == null ? "—" : s.payout + "%"}</td><td>${s.regime}</td><td>${s.aligned}</td><td>${esc(s.reasons.join(" · "))}</td></tr>`).join("");
}

// ------------------------------------------------------------------ performance
let eqChart, eqSeries = {};
async function loadPerf() {
  const p = await api(`/api/performance?mode=${state.perfMode}`);
  const card = (title, s) => `<div class="stat"><h4>${title}</h4><div class="num">${s.win_rate == null ? "—" : s.win_rate + "%"}</div>
    <table><tr><td>Trades</td><td>${s.trades} (${s.wins}G / ${s.losses}P / ${s.draws}N)</td></tr>
    <tr><td>Profit factor</td><td>${s.profit_factor ?? "—"}</td></tr><tr><td>PnL net</td><td>${fmt(s.net_pnl)}</td></tr>
    <tr><td>Drawdown max</td><td>${fmt(s.max_drawdown)} (${fmt(s.max_drawdown_pct)}%)</td></tr></table></div>`;
  $("#perf-cards").innerHTML = card("Global", p.all) + card("OTC (Pocket Option)", p.otc) + card("Réel (Yahoo)", p.real);
  if (!window.LightweightCharts) return;
  if (!eqChart) {
    eqChart = LightweightCharts.createChart($("#equity"), { layout: { background: { color: "#121826" }, textColor: "#8a94a8" }, grid: { vertLines: { color: "#1b2336" }, horzLines: { color: "#1b2336" } }, localization: LOCAL_TIME.localization, timeScale: { timeVisible: true, tickMarkFormatter: LOCAL_TIME.tickMarkFormatter }, autoSize: true });
    eqSeries.all = eqChart.addLineSeries({ color: "#e5e9f2", lineWidth: 2 });
    eqSeries.otc = eqChart.addLineSeries({ color: "#a855f7", lineWidth: 1 });
    eqSeries.real = eqChart.addLineSeries({ color: "#0ea5e9", lineWidth: 1 });
  }
  const dedupe = (c) => { const m = new Map(); c.forEach((x) => m.set(x.time, x.equity)); return [...m].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value })); };
  for (const k of ["all", "otc", "real"]) eqSeries[k].setData(dedupe(p[k].equity_curve));
  eqChart.timeScale().fitContent();
}

// ------------------------------------------------------------------ lab
$("#bt-run").onclick = async () => {
  $("#bt-result").innerHTML = '<p class="muted">Calcul…</p>';
  try {
    const payout = $("#bt-payout").value ? Number($("#bt-payout").value) : null;
    const r = await api("/api/backtest", { method: "POST", body: JSON.stringify({ asset: $("#bt-asset").value.trim(), expiry: Number($("#bt-expiry").value), payout }) });
    const s = r.stats;
    $("#bt-result").innerHTML = `<div class="kv">
      <div>Source : ${SRC[r.source]}</div><div>Bougies : ${r.bars}</div><div>Trades : ${s.trades}</div>
      <div>Win rate : <b>${s.win_rate ?? "—"}%</b></div><div>Seuil de rentabilité : ${r.breakeven_win_rate}%</div>
      <div>Profit factor : ${s.profit_factor ?? "—"}</div><div>PnL (mise 1) : ${fmt(s.net_pnl)}</div>
      <div>Drawdown max : ${fmt(s.max_drawdown)}</div><div>Fréquence signaux : ${r.signals_rate}%</div></div>
      <p class="muted">Un win rate inférieur au seuil de rentabilité = stratégie perdante à ce payout. Résultats passés ≠ résultats futurs.</p>`;
  } catch (e) { $("#bt-result").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
};
$("#ml-train").onclick = async () => {
  $("#ml-result").innerHTML = '<p class="muted">Entraînement…</p>';
  try {
    const r = await api("/api/ml/train", { method: "POST", body: JSON.stringify({ kind: $("#ml-kind").value, expiry: Number($("#ml-expiry").value) }) });
    $("#ml-result").innerHTML = `<p>Modèle ${r.kind} (${r.source}) entraîné sur ${r.rows} lignes — précision test <b>${(r.test_accuracy * 100).toFixed(1)}%</b> vs base ${(r.baseline * 100).toFixed(1)}%.</p>`;
    const st = await api("/api/status"); state.status = st; renderModels();
  } catch (e) { $("#ml-result").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
};
function renderModels() {
  const m = state.status?.ml_models || {};
  $("#ml-models").innerHTML = Object.entries(m).map(([k, v]) => `<div class="kv"><div>${k}</div><div>source ${v.source}</div><div>${v.rows} lignes</div><div>précision ${(v.test_accuracy * 100).toFixed(1)}%</div><div>${fmtDate(v.trained_at)}</div></div>`).join("") || '<p class="muted">Aucun modèle.</p>';
}

// ------------------------------------------------------------------ réglages
const W_LABELS = { rsi: "RSI (14)", macd: "MACD (12,26,9)", ema: "EMA 9/21", bollinger: "Bollinger (20,2)", atr: "ATR (14)", rvol: "Volume relatif", stoch: "Stochastique (14,3)", cci: "CCI (20)", supertrend: "SuperTrend (10,3)", ml: "Modèle ML" };
function range(path, label, min, max, step, val, hint = "") {
  return `<div class="field" title="${esc(hint)}"><span>${label}</span><input type="range" data-path="${path}" min="${min}" max="${max}" step="${step}" value="${val}"><input type="number" data-path="${path}" min="${min}" max="${max}" step="${step}" value="${val}"></div>`;
}
function check(path, label, val) { return `<div class="field check"><span>${label}</span><input type="checkbox" data-path="${path}" ${val ? "checked" : ""}></div>`; }
function num(path, label, val, step = 1) { return `<div class="field"><span>${label}</span><span></span><input type="number" data-path="${path}" step="${step}" value="${val}"></div>`; }
function selectF(path, label, val, opts) { return `<div class="field"><span>${label}</span><span></span><select data-path="${path}">${opts.map(([v, l]) => `<option value="${v}" ${v === val ? "selected" : ""}>${l}</option>`).join("")}</select></div>`; }

function renderSettings() {
  const s = state.settings; if (!s) return;
  const p = s.profiles[state.profile], pp = `profiles.${state.profile}`;
  const wsum = Object.values(p.weights).reduce((a, b) => a + b, 0) || 1;
  $("#profile-form").innerHTML =
    range(`${pp}.call_threshold`, "Seuil haut (CALL)", 50, 95, 1, p.call_threshold) +
    range(`${pp}.put_threshold`, "Seuil bas (PUT)", 5, 50, 1, p.put_threshold) +
    range(`${pp}.min_confidence`, "Confiance minimum", 50, 95, 1, p.min_confidence) +
    range(`${pp}.min_aligned`, "Indicateurs alignés min (sur 6)", 1, 6, 1, p.min_aligned) +
    range(`${pp}.lookback`, "Période d'analyse (bougies)", 50, 500, 10, p.lookback) +
    `<h4>Pondération des indicateurs <span class="muted">(normalisée, RVOL redistribué s'il est absent)</span></h4>` +
    Object.keys(W_LABELS).map((k) => range(`${pp}.weights.${k}`, `${W_LABELS[k]} — ${fmt((p.weights[k] || 0) / wsum * 100, 0)}%`, 0, 50, 1, p.weights[k] || 0)).join("") +
    `<h4>Filtres</h4>` +
    check(`${pp}.regime_filter`, "Filtre de régime (tendance / range via ADX)", p.regime_filter) +
    range(`${pp}.adx_trend_level`, "ADX seuil de tendance", 10, 50, 1, p.adx_trend_level) +
    check(`${pp}.mtf_confirm`, "Confirmation multi-timeframe", p.mtf_confirm) +
    range(`${pp}.min_atr_pct`, "ATR minimum (% du prix)", 0, 0.1, 0.0005, p.min_atr_pct) +
    range(`${pp}.rsi_overbought`, "RSI surachat", 55, 90, 1, p.rsi_overbought) +
    range(`${pp}.rsi_oversold`, "RSI survente", 10, 45, 1, p.rsi_oversold);
  const r = s.risk;
  $("#risk-form").innerHTML =
    range("risk.daily_loss_limit_pct", "Perte quotidienne max (% capital, 100 = sans limite)", 0.5, 100, 0.5, r.daily_loss_limit_pct) +
    range("risk.max_trades_per_day", "Trades max / jour", 1, 500, 1, r.max_trades_per_day) +
    selectF("risk.stake_mode", "Type de mise", r.stake_mode, [["fixed", "Fixe"], ["percent", "% du solde"]]) +
    num("risk.stake_fixed", "Mise fixe", r.stake_fixed, 0.5) +
    range("risk.stake_percent", "Mise en % du solde", 0.1, 10, 0.1, r.stake_percent) +
    range("risk.max_consecutive_losses", "Pertes consécutives avant pause", 1, 10, 1, r.max_consecutive_losses) +
    range("risk.pause_minutes", "Durée de la pause (min)", 5, 480, 5, r.pause_minutes) +
    range("risk.min_payout", "Payout minimum (%)", 50, 95, 1, r.min_payout) +
    range("risk.max_data_age_s", "Âge max des données (s)", 30, 900, 10, r.max_data_age_s) +
    range("risk.max_price_deviation_pct", "Écart max Yahoo / PO (%)", 0.01, 1, 0.01, r.max_price_deviation_pct) +
    range("risk.safe_mode_drawdown_pct", "Mode safe : drawdown max (%, 100 = désactivé)", 1, 100, 1, r.safe_mode_drawdown_pct) +
    check("risk.validation_enabled", "Validation par backtest avant chaque trade auto", r.validation_enabled) +
    range("risk.validation_min_trades", "Validation : trades simulés minimum", 5, 200, 1, r.validation_min_trades) +
    range("risk.validation_margin_pct", "Validation : marge au-dessus du seuil de rentabilité (points)", 0, 15, 0.5, r.validation_margin_pct) +
    range("risk.validation_live_trades", "Validation : vrais trades récents examinés", 3, 50, 1, r.validation_live_trades) +
    check("risk.validation_allow_inverse", "Stratégie adaptative : inverser les signaux sur les paires où l'inverse gagne", r.validation_allow_inverse) +
    num("risk.paper_start_balance", "Capital initial paper trading", r.paper_start_balance, 100);
  const n = s.notifications, conf = state.status?.notifications || {};
  const ch = (k, l) => `<div class="field check"><span>${l} ${k !== "browser" && !conf[k] ? '<span class="muted">(non configuré dans .env)</span>' : ""}</span>
      <span><input type="checkbox" data-path="notifications.${k}" ${n[k] ? "checked" : ""}> <button class="ghost" data-test="${k}">Tester</button></span></div>`;
  $("#notif-form").innerHTML = ch("browser", "Navigateur") + ch("telegram", "Telegram") + ch("email", "E-mail") + ch("discord", "Discord") + ch("sms", "SMS (Twilio)") +
    range("notifications.min_confidence", "Mode silencieux sous (confiance)", 0, 95, 1, n.min_confidence) +
    check("notifications.trade_alerts", "Alerte à chaque trade ouvert (démo / réel)", n.trade_alerts) +
    check("notifications.signal_alerts", "Alerte à chaque signal (même refusé ensuite)", n.signal_alerts) +
    check("notifications.result_alerts", "Alertes de résultat (gain / perte)", n.result_alerts) +
    check("notifications.payout_alerts", "Alertes de payout", n.payout_alerts) +
    range("notifications.payout_alert_threshold", "Seuil d'alerte payout (%)", 60, 100, 1, n.payout_alert_threshold);
  const t = s.trading;
  $("#trading-form").innerHTML =
    `<div class="field exp"><span>Expirations analysées</span><span>${[1, 3, 5, 15].map((e) => `<label><input type="checkbox" data-exp="${e}" ${t.expiries.includes(e) ? "checked" : ""}> ${e} min</label>`).join(" ")}</span></div>` +
    range("trading.scan_interval_s", "Intervalle d'analyse (s)", 5, 120, 5, t.scan_interval_s) +
    range("trading.yahoo_poll_s", "Polling Yahoo (s, min 15)", 15, 300, 5, t.yahoo_poll_s) +
    check("trading.real_fallback_pocket_option", "Paires réelles : utiliser les prix Pocket Option si Yahoo est indisponible", t.real_fallback_pocket_option) +
    `<h4>Actifs surveillés (un par ligne)</h4><textarea id="watchlist" rows="5">${esc(t.watchlist.join("\n"))}</textarea>`;
  $("#symbol-map").value = Object.entries(s.symbol_map).map(([k, v]) => `${k} = ${v}`).join("\n");

  $$("#tab-settings [data-path]").forEach((el) => el.oninput = () => {
    const val = el.type === "checkbox" ? el.checked : el.tagName === "SELECT" ? el.value : Number(el.value);
    setPath(state.settings, el.dataset.path, val);
    $$(`#tab-settings [data-path="${el.dataset.path}"]`).forEach((o) => { if (o !== el && o.type !== "checkbox") o.value = val; });
  });
  $$("#tab-settings [data-path*='weights']").forEach((el) => el.onchange = () => renderSettings());
  $$("#tab-settings [data-test]").forEach((b) => b.onclick = async () => {
    try { const r = await api("/api/notify/test", { method: "POST", body: JSON.stringify({ channel: b.dataset.test }) }); toast(`Test ${b.dataset.test}`, r[b.dataset.test]); }
    catch (e) { toast("Erreur", e.message, "err"); }
  });
}
function setPath(obj, path, val) {
  const ks = path.split("."); let o = obj;
  ks.slice(0, -1).forEach((k) => o = o[k] ??= {}); o[ks.at(-1)] = val;
}
seg("#profile-sel", "p", (p) => { state.profile = p; renderSettings(); });
function collectSettings() {
  const s = structuredClone(state.settings);
  s.trading.expiries = $$("[data-exp]").filter((x) => x.checked).map((x) => Number(x.dataset.exp));
  const wl = $("#watchlist"); if (wl) s.trading.watchlist = wl.value.split(/\s+/).map((x) => x.trim()).filter(Boolean);
  const map = {};
  $("#symbol-map").value.split("\n").forEach((l) => { const [k, v] = l.split("=").map((x) => x?.trim()); if (k && v !== undefined) map[k] = l.slice(l.indexOf("=") + 1).trim(); });
  if (Object.keys(map).length) s.symbol_map = map;
  return s;
}
async function saveSettings(s) {
  try {
    state.settings = await api("/api/settings", { method: "PUT", body: JSON.stringify(s) });
    $("#save-msg").textContent = "Enregistré ✓"; setTimeout(() => $("#save-msg").textContent = "", 2500);
    return true;
  } catch (e) { toast("Réglages refusés", e.message, "err"); return false; }
}
$("#save-settings").onclick = async () => { if (await saveSettings(collectSettings())) { renderSettings(); loadAssets(); } };
$("#reset-settings").onclick = async () => {
  if (!confirm("Restaurer toutes les valeurs par défaut ?")) return;
  state.settings = await api("/api/settings/reset", { method: "POST" }); renderSettings();
};

// ------------------------------------------------------------------ mode / auto-trade
$("#mode").onchange = async (e) => {
  const mode = e.target.value;
  if (mode === "real" && !state.status?.real_confirmed) {
    e.target.value = state.status?.mode || "paper";
    $("#real-error").textContent = state.status?.real_allowed_env ? "" : "PO_ALLOW_REAL_TRADING=false dans le .env : le réel est verrouillé.";
    $("#real-input").value = ""; $("#real-dialog").showModal(); return;
  }
  const s = structuredClone(state.settings); s.trading.mode = mode;
  if (!(await saveSettings(s))) e.target.value = state.status?.mode || "paper";
};
$("#real-cancel").onclick = () => $("#real-dialog").close();
$("#real-ok").onclick = async () => {
  try {
    await api("/api/real/confirm", { method: "POST", body: JSON.stringify({ phrase: $("#real-input").value }) });
    const s = structuredClone(state.settings); s.trading.mode = "real";
    if (await saveSettings(s)) { $("#real-dialog").close(); toast("Mode RÉEL activé", "Les trades engagent de l'argent réel.", "err"); }
  } catch (err) { $("#real-error").textContent = err.message; }
};
$("#auto-trade").onchange = async (e) => {
  if (e.target.checked && !confirm(`Activer l'auto-trade en mode ${state.settings.trading.mode} ? Chaque signal validé par la gestion des risques ouvrira un trade.`)) { e.target.checked = false; return; }
  const s = structuredClone(state.settings); s.trading.auto_trade = e.target.checked; await saveSettings(s);
};

// ------------------------------------------------------------------ notifications navigateur
$("#enable-notif").onclick = async () => {
  if (!("Notification" in window)) return toast("Notifications", "Non supportées par ce navigateur", "err");
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return toast("Notifications", "Permission refusée", "err");
  try {
    const reg = await navigator.serviceWorker.register("/sw.js");
    const { public_key } = await api("/api/push/vapid");
    if (public_key && "PushManager" in window) {
      const key = Uint8Array.from(atob(public_key.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(public_key.length / 4) * 4, "=")), (c) => c.charCodeAt(0));
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      await api("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
      toast("Notifications", "Web Push activé (fonctionne onglet fermé)");
    } else toast("Notifications", "Activées (onglet ouvert). Configurez VAPID pour le Web Push.");
  } catch (e) { toast("Notifications", "Activées localement : " + e.message); }
};

// ------------------------------------------------------------------ init
seg("#asset-filter", "f", (f) => { state.filter = f; loadAssets(); });
seg("#expiry-sel", "e", (e) => { state.expiry = Number(e); loadChart(); refreshAnalysis(); });
seg("#perf-mode", "m", (m) => { state.perfMode = m; loadPerf(); });
$("#asset-search").oninput = (e) => { state.search = e.target.value; renderAssets(); };

(async function init() {
  initChart();
  try {
    state.settings = await api("/api/settings");
    state.status = await api("/api/status"); renderStatus(state.status);
  } catch (e) { toast("Erreur", e.message, "err"); }
  connectWS();
  await loadAssets(); loadChart(); refreshAnalysis();
  setInterval(loadAssets, 15000);
  setInterval(loadChart, 20000);
})();
