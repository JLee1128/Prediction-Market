// live.js - REAL-TIME Polymarket tracking (the "Live" tab).
// ==========================================================
// Two data sources working together:
//
//  1) WEBSOCKET (instant): the browser connects straight to Polymarket's
//     public market stream and gets a message every time the order book or
//     a trade changes. No key needed.
//       wss://ws-subscriptions-clob.polymarket.com/ws/market
//
//  2) POLLING (backup + extra detail): every few seconds we ask our own
//     server (/api/live), which reads Polymarket's order book. This gives
//     depth numbers, the model's live edge, and keeps working if the
//     WebSocket is blocked (some school / office networks block them).
//
// Tracking starts as soon as the page loads, even if you're on another tab.

const LIVE = {
  quotes: {},        // token -> latest {question, best_bid, best_ask, mid, spread, ...}
  series: {},        // token -> [{t (seconds), p}]  for the chart
  start: {},         // token -> mid when this session started (for "change")
  lastAlert: {},     // token -> time of last move alert (so we don't spam)
  lastSide: {},      // token -> last trade signal (to alert when it flips)
  ws: null, wsOk: false, wsRetry: 1000,
  pollTimer: null, paused: false, chartDirty: false, source: null,
};
const LIVE_COLORS = ["#f97316", "#e7e5e4", "#f59e0b", "#dc2626"];   // ember palette
const live$ = (id) => document.getElementById(id);
const fmtPct = (x, d = 1) => (x === null || x === undefined ? "–" : (x * 100).toFixed(d) + "%");
const fmtC = (x) => (x === null || x === undefined ? "–" : (x * 100).toFixed(1) + "¢");
const nowS = () => Date.now() / 1000;

// ---------------------------------------------------------------------------
// start-up: load 24h history, start polling, open the WebSocket
// ---------------------------------------------------------------------------
async function liveStart() {
  try {
    const hist = await fetch("/api/live/history").then((r) => r.json());
    for (const [tok, pts] of Object.entries(hist)) LIVE.series[tok] = pts.map((x) => ({ t: x.t, p: x.p }));
  } catch (e) { /* history is a nice-to-have */ }
  await livePoll();             // first snapshot tells us the tokens + WebSocket url
  liveSchedulePoll();
  setInterval(liveDrawChart, 1000);
}

function liveSchedulePoll() {
  clearTimeout(LIVE.pollTimer);
  // Poll faster when the WebSocket is down (it's then our only source).
  let secs = Math.max(2, Number(live$("livePoll").value) || 5);
  if (LIVE.wsOk) secs = Math.max(secs, 15);
  LIVE.pollTimer = setTimeout(async () => { await livePoll(); liveSchedulePoll(); }, secs * 1000);
}

async function livePoll() {
  if (LIVE.paused) return;
  let snap;
  try {
    snap = await fetch("/api/live").then((r) => r.json());
  } catch (e) {
    liveSetStatus("off", "server not reachable"); return;
  }
  LIVE.source = snap.source;
  for (const m of snap.markets) {
    liveUpdate(m.token, { ...m, ts: snap.ts }, true);
    if (m.signal) liveCheckSignal(m.token, m);
  }
  (snap.errors || []).forEach((e) => liveAlert("⚠ " + e));
  live$("liveUpdated").textContent = "Last poll " + new Date(snap.ts * 1000).toLocaleTimeString() +
    (snap.model_run_at ? ` · model from ${snap.model_run_at}` : " · run the Monte Carlo to see live edge");

  if (snap.source === "demo") liveSetStatus("demo", "DEMO · simulated prices");
  else if (!LIVE.ws && snap.ws_url) liveConnect(snap.ws_url, snap.markets.map((m) => m.token));
  else if (!LIVE.wsOk) liveSetStatus("poll", "Polling order book");
}

// ---------------------------------------------------------------------------
// WebSocket: Polymarket pushes book / price / trade updates instantly
// ---------------------------------------------------------------------------
function liveConnect(url, tokens) {
  let ping;
  const ws = new WebSocket(url);
  LIVE.ws = ws;

  ws.onopen = () => {
    LIVE.wsOk = true; LIVE.wsRetry = 1000;
    // Tell Polymarket which outcome tokens (our YES tokens) we want to hear about.
    ws.send(JSON.stringify({ assets_ids: tokens, type: "market", custom_feature_enabled: true }));
    ping = setInterval(() => ws.readyState === 1 && ws.send("PING"), 10000); // keep-alive
    liveSetStatus("live", "● Streaming (WebSocket)");
    liveSchedulePoll();
  };

  ws.onmessage = (ev) => {
    if (ev.data === "PONG" || LIVE.paused) return;
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { return; }
    (Array.isArray(msg) ? msg : [msg]).forEach(liveHandleMessage);
  };

  ws.onclose = () => {
    clearInterval(ping);
    LIVE.wsOk = false; LIVE.ws = null;
    liveSetStatus("poll", "Polling order book (stream reconnecting…)");
    liveSchedulePoll();
    // Reconnect with a growing wait: 1s, 2s, 4s ... up to 30s.
    setTimeout(() => liveConnect(url, tokens), LIVE.wsRetry);
    LIVE.wsRetry = Math.min(LIVE.wsRetry * 2, 30000);
  };
  ws.onerror = () => ws.close();
}

function liveHandleMessage(m) {
  const tok = m.asset_id;
  switch (m.event_type) {
    case "book": {                       // full order book snapshot
      const bids = (m.bids || []).map((b) => +b.price), asks = (m.asks || []).map((a) => +a.price);
      liveUpdate(tok, { best_bid: bids.length ? Math.max(...bids) : null, best_ask: asks.length ? Math.min(...asks) : null });
      break;
    }
    case "best_bid_ask":                 // top of book changed
      liveUpdate(tok, { best_bid: +m.best_bid, best_ask: +m.best_ask });
      break;
    case "price_change":                 // one or more orders added / removed
      (m.price_changes || []).forEach((c) => {
        if (c.best_bid !== undefined || c.best_ask !== undefined)
          liveUpdate(c.asset_id, { best_bid: c.best_bid !== undefined ? +c.best_bid : undefined,
                                   best_ask: c.best_ask !== undefined ? +c.best_ask : undefined });
      });
      break;
    case "last_trade_price": {           // a trade just happened
      const q = LIVE.quotes[tok];
      if (!q) return;
      liveUpdate(tok, { last_trade: { price: +m.price, side: m.side } });
      liveFeed("liveTrades", `${m.side === "BUY" ? "🟢 BUY" : "🔴 SELL"} ${Number(m.size).toLocaleString()} @ ${fmtC(+m.price)} · ${q.question}`);
      break;
    }
  }
}

// ---------------------------------------------------------------------------
// shared update logic (WebSocket and polling both end up here)
// ---------------------------------------------------------------------------
function liveUpdate(tok, patch, fromPoll = false) {
  if (!tok) return;
  const old = LIVE.quotes[tok];
  if (!old && !fromPoll) return;        // ignore tokens we don't track
  const q = { ...(old || {}) };
  for (const [k, v] of Object.entries(patch)) if (v !== undefined && !(typeof v === "number" && isNaN(v))) q[k] = v;
  if (q.best_bid != null && q.best_ask != null) {
    q.mid = (q.best_bid + q.best_ask) / 2;
    q.spread = q.best_ask - q.best_bid;
  }
  q.updated = nowS();
  LIVE.quotes[tok] = q;
  if (q.mid == null) return;

  if (LIVE.start[tok] === undefined) LIVE.start[tok] = q.mid;
  const s = (LIVE.series[tok] = LIVE.series[tok] || []);
  const last = s[s.length - 1];
  if (!last || last.p !== q.mid || nowS() - last.t > 30) s.push({ t: nowS(), p: q.mid });
  if (s.length > 3000) s.splice(0, s.length - 3000);

  liveCheckMove(tok);
  liveRenderCard(tok, old ? old.mid : null);
  LIVE.chartDirty = true;
}

// Live edge, recomputed in the browser on every tick (same maths as model/strategy.py)
function liveEdge(q) {
  if (q.model == null || q.best_bid == null || q.best_ask == null) return null;
  const sp = (typeof LAST_MC !== "undefined" && LAST_MC && LAST_MC.params) ? LAST_MC.params.strategy : { slippage: 0.01, fee_rate: 0, min_edge: 0.05 };
  const extra = sp.slippage + sp.fee_rate;
  const eYes = q.model - Math.min(0.999, q.best_ask + extra);
  const eNo = (1 - q.model) - Math.min(0.999, 1 - q.best_bid + extra);
  const side = eYes >= sp.min_edge ? "BUY YES" : eNo >= sp.min_edge ? "BUY NO" : "HOLD";
  return { side, edge: Math.max(eYes, eNo) };
}

// ---------------------------------------------------------------------------
// drawing
// ---------------------------------------------------------------------------
function liveRenderCard(tok, prevMid) {
  const toks = Object.keys(LIVE.quotes);
  let wrap = live$("liveGrid");
  if (!wrap) { live$("liveCards").innerHTML = '<div id="liveGrid" class="live-grid"></div>'; wrap = live$("liveGrid"); }
  let el = live$("lc-" + tok.slice(-12));
  if (!el) {
    el = document.createElement("div");
    el.id = "lc-" + tok.slice(-12); el.className = "card live-card";
    wrap.appendChild(el);
  }
  const q = LIVE.quotes[tok];
  const chg = q.mid - LIVE.start[tok];
  const e = liveEdge(q);
  const dir = prevMid == null || q.mid === prevMid ? "" : q.mid > prevMid ? "up" : "down";
  const color = LIVE_COLORS[toks.indexOf(tok) % LIVE_COLORS.length];
  el.style.borderTop = `4px solid ${color}`;
  el.innerHTML = `
    <div class="q">${q.question}</div>
    <div class="px ${dir}">${fmtPct(q.mid)} <span class="muted small">${chg >= 0 ? "▲" : "▼"} ${(Math.abs(chg) * 100).toFixed(1)} pts this session</span></div>
    <div class="stats">
      <div>Best bid<b>${fmtC(q.best_bid)}</b></div><div>Best ask<b>${fmtC(q.best_ask)}</b></div>
      <div>Spread<b>${fmtC(q.spread)}</b></div>
      <div>Last trade<b>${q.last_trade ? fmtC(q.last_trade.price) + " " + (q.last_trade.side || "") : "–"}</b></div>
      <div>Bid depth ±5¢<b>${q.bid_depth != null ? "$" + Math.round(q.bid_depth).toLocaleString() : "–"}</b></div>
      <div>Ask depth ±5¢<b>${q.ask_depth != null ? "$" + Math.round(q.ask_depth).toLocaleString() : "–"}</b></div>
      <div>Model<b>${fmtPct(q.model)}</b></div>
      <div>Updated<b>${new Date(q.updated * 1000).toLocaleTimeString()}</b></div>
    </div>
    <div class="sig">${e ? `<span>Live edge <b class="${e.edge > 0 ? "pos" : "neg"}">${(e.edge * 100).toFixed(1)}¢</b></span>
      <span class="pill ${e.side === "HOLD" ? "off" : "on"}">${e.side}</span>` : '<span class="muted small">Run the Monte Carlo to get a live edge</span>'}</div>`;
  if (dir) setTimeout(() => el.querySelector(".px")?.classList.remove(dir), 700);
}

function liveDrawChart() {
  if (!LIVE.chartDirty || !document.getElementById("liveChart")) return;
  LIVE.chartDirty = false;
  const toks = Object.keys(LIVE.quotes);
  const ds = [];
  toks.forEach((tok, i) => {
    const color = LIVE_COLORS[i % LIVE_COLORS.length];
    const pts = (LIVE.series[tok] || []).map((x) => ({ x: x.t * 1000, y: x.p }));
    ds.push({ label: LIVE.quotes[tok].question, data: pts, borderColor: color, pointRadius: 0, borderWidth: 2, stepped: true });
    const m = LIVE.quotes[tok].model;
    if (m != null && pts.length) ds.push({ label: "Model · " + LIVE.quotes[tok].question, data: [{ x: pts[0].x, y: m }, { x: Date.now(), y: m }],
      borderColor: color, borderDash: [6, 5], pointRadius: 0, borderWidth: 1.5 });
  });
  const opts = { responsive: true, animation: false, parsing: false,
    plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } } },
    scales: { x: { type: "linear", ticks: { maxTicksLimit: 8, callback: (v) => new Date(v).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) } },
              y: { ticks: { callback: (v) => (v * 100).toFixed(0) + "%" } } } };
  // Draw once, then refresh in place. ChartKit adds the 1H / 6H / 24H / Max
  // range buttons and the click-to-hide chips (investing.com style).
  ds.forEach((d) => { d.areaable = !d.borderDash; if (d.borderDash) { d.group = "Model lines"; d.flat = true; } });
  if (!LIVE.chart) LIVE.chart = new Chart(live$("liveChart"), { type: "line", data: { datasets: ds }, options: opts });
  else LIVE.chart.data.datasets = ds;
  ChartKit.attach("liveChart", LIVE.chart, { xKind: "time", ranges: TIME_RANGES, defaultRange: "Max" });
  if (ChartKit.st.liveChart.range === "Max") {   // no empty space on the left
    const firstT = Math.min(...ds.filter((d) => d.data.length).map((d) => d.data[0].x));
    LIVE.chart.options.scales.x.min = firstT; LIVE.chart.update("none");
  }
}

// ---------------------------------------------------------------------------
// alerts
// ---------------------------------------------------------------------------
function liveCheckMove(tok) {
  const s = LIVE.series[tok], q = LIVE.quotes[tok];
  const threshold = (Number(live$("liveAlertPts").value) || 5) / 100;
  const ago = s.find((x) => x.t >= nowS() - 300);          // price ~5 minutes ago
  if (!ago || nowS() - (LIVE.lastAlert[tok] || 0) < 300) return;
  const move = q.mid - ago.p;
  if (Math.abs(move) >= threshold) {
    LIVE.lastAlert[tok] = nowS();
    liveAlert(`${move > 0 ? "⬆" : "⬇"} ${q.question} moved ${(move * 100).toFixed(1)} pts in 5 min (now ${fmtPct(q.mid)})`, true);
  }
}

function liveCheckSignal(tok, m) {
  const prev = LIVE.lastSide[tok];
  LIVE.lastSide[tok] = m.signal.side;
  if (prev && prev !== m.signal.side)
    liveAlert(`Signal changed: ${m.question} → ${m.signal.side} (edge ${(m.signal.edge * 100).toFixed(1)}¢)`, true);
}

function liveAlert(text, notify = false) {
  liveFeed("liveAlerts", text);
  if (notify && "Notification" in window && Notification.permission === "granted")
    new Notification("AI Bubble Monitor", { body: text });
}

function liveFeed(id, text) {
  const box = live$(id);
  if (box.querySelector("p.muted")) box.innerHTML = "";
  const row = document.createElement("div");
  row.innerHTML = `<span class="t">${new Date().toLocaleTimeString()}</span>${text}`;
  box.prepend(row);
  while (box.children.length > 200) box.lastChild.remove();
}

function liveSetStatus(kind, text) {
  const el = live$("liveStatus");
  el.textContent = text;
  el.className = "pill " + (kind === "live" ? "live" : kind === "demo" ? "on" : "off");
  live$("liveDot").className = "dot" + (kind === "live" || kind === "poll" || kind === "demo" ? " on" : "");
}

// ---------------------------------------------------------------------------
// buttons
// ---------------------------------------------------------------------------
live$("livePause").onclick = () => {
  LIVE.paused = !LIVE.paused;
  live$("livePause").textContent = LIVE.paused ? "Resume" : "Pause";
  if (!LIVE.paused) livePoll();
};
live$("livePoll").onchange = liveSchedulePoll;
live$("liveNotify").onclick = async () => {
  if (!("Notification" in window)) return alert("This browser doesn't support desktop notifications.");
  const p = await Notification.requestPermission();
  live$("liveNotify").textContent = p === "granted" ? "Desktop alerts on" : "Alerts blocked by browser";
};

// When a new Monte Carlo finishes, refresh straight away so the live edge updates.
document.getElementById("mcForm").addEventListener("submit", () => setTimeout(livePoll, 1500));

liveStart();
