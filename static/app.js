// app.js - everything the browser does.
// ======================================
// 1. Ask the Python server for data  (fetch("/api/..."))
// 2. Fill in tables and draw charts  (Chart.js)
// No calculations happen here - all the maths is in the Python files.

// Ember palette (see charts.js). "BLUE" is kept as a name but is now the light stone colour.
const ORANGE = "#f97316", BLUE = "#e7e5e4", NAVY = "#a8a29e", GREY = "#57534e", GREEN = "#22c55e", AMBER = "#f59e0b";
const charts = {};            // remember charts so we can redraw them
let OVERVIEW = null;          // last /api/overview response
let LAST_MC = null;           // last Monte Carlo response

// ---------- tiny helpers ----------
const $ = (id) => document.getElementById(id);
const pct = (x, d = 1) => (x === null || x === undefined ? "–" : (x * 100).toFixed(d) + "%");
const num = (x, d = 2) => (x === null || x === undefined ? "–" : Number(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));
const signCls = (x) => (x > 0 ? "pos" : x < 0 ? "neg" : "");

// Draw (or redraw) a chart. Every LINE chart automatically gets the
// investing.com-style toolbar from charts.js (ranges, series chips, Line/Area).
function drawChart(id, config, toolbar = {}) {
  if (charts[id]) charts[id].destroy();
  config.options = Object.assign({ responsive: true, animation: false,
    plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } } } }, config.options || {});
  config.options.plugins = config.options.plugins || {};
  config.options.plugins.legend = config.options.plugins.legend || { labels: { boxWidth: 12, font: { size: 11 } } };
  charts[id] = new Chart($(id), config);

  if (config.type === "line" && toolbar !== false) {
    // Lines that aren't dashed or already filled can switch to "Area".
    config.data.datasets.forEach((d) => { if (d.areaable === undefined) d.areaable = !d.fill && !d.borderDash; });
    const labels = config.data.labels || [];
    const isDates = typeof labels[0] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(labels[0]);
    ChartKit.attach(id, charts[id], Object.assign({ xKind: isDates ? "date" : "none", ranges: DATE_RANGES }, toolbar));
  }
}

function table(id, columns, rows) {
  // columns: [{key, label, fmt?, num?}]
  const head = "<tr>" + columns.map((c) => `<th class="${c.num ? "num" : ""}" data-key="${c.key}">${c.label}</th>`).join("") + "</tr>";
  const body = rows.map((r) => "<tr>" + columns.map((c) => {
    const v = r[c.key];
    return `<td class="${c.num ? "num" : ""} ${c.cls ? c.cls(v, r) : ""}">${c.fmt ? c.fmt(v, r) : v ?? "–"}</td>`;
  }).join("") + "</tr>").join("");
  $(id).innerHTML = head + body;
}

async function api(path, body) {
  const opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || res.statusText);
  return data;
}

// ---------- tabs ----------
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.remove("active"));
  document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  $("tab-" + b.dataset.tab).classList.add("active");
  if (b.dataset.tab === "paper") loadPaper();
}));

// ======================================================================
// OVERVIEW + TRIGGERS + BASKET  (one request fills all three tabs)
// ======================================================================
async function loadOverview(refresh = false) {
  $("sourceBadge").textContent = "loading…";
  const d = await api("/api/overview" + (refresh ? "?refresh=1" : ""));
  OVERVIEW = d;

  // Two data sources, two labels: stocks (Alpaca) and Polymarket.
  const stocks = d.source === "live" ? "Stocks: LIVE" : "Stocks: DEMO";
  const poly = d.pm_source === "live" ? "Polymarket: LIVE" : "Polymarket: DEMO";
  $("sourceBadge").textContent = `${stocks} · ${poly}`;
  $("sourceBadge").className = "badge " + (d.source === "live" && d.pm_source === "live" ? "live" : "demo");
  $("asOf").textContent = "prices as of " + d.as_of;
  $("warnings").innerHTML = d.warnings.map((w) => `<div class="warn">⚠ ${w}</div>`).join("");

  // KPI tiles: one per open market + the event counter
  const open = d.markets.filter((m) => !m.closed);
  $("kpis").innerHTML = open.map((m) => `
    <div class="kpi"><div class="label">${m.question}</div>
      <div class="value">${pct(m.yes_price)}</div>
      <div class="note">Polymarket YES · deadline ${m.deadline}</div>
      <div class="note" id="kpi-model-${m.question.replace(/\W/g, "")}">Model: run the Monte Carlo</div></div>`).join("") + `
    <div class="kpi"><div class="label">Stock events active (last 90 days)</div>
      <div class="value">${d.price_events_in_window} / 3</div>
      <div class="note">Need 3 of 6 events in one window for YES</div></div>`;

  // Six-event checklist
  $("eventList").innerHTML = Object.entries(d.event_labels).map(([k, label]) => {
    const isPrice = k in d.price_events_recent;
    const on = isPrice && d.price_events_recent[k];
    const tag = isPrice ? (on ? '<span class="pill on">happened in last 90d</span>' : '<span class="pill off">not yet</span>')
                        : '<span class="pill yes">your input (Monte Carlo)</span>';
    return `<div class="event"><span><b class="mono">${k.split("_")[0]}</b> ${label}</span>${tag}</div>`;
  }).join("");

  // Market table
  table("marketTable", [
    { key: "question", label: "Market" }, { key: "deadline", label: "Deadline" },
    { key: "yes_price", label: "YES price", num: true, fmt: (v) => pct(v) },
    { key: "closed", label: "Status", fmt: (v) => (v ? "resolved / closed" : "open") },
    { key: "volume", label: "Volume ($)", num: true, fmt: (v) => num(v, 0) },
  ], d.markets);

  // Polymarket YES price vs AI basket chart
  const main = d.markets.find((m) => m.question === d.main_market);
  const pmMap = Object.fromEntries((main.history?.dates || []).map((dt, i) => [dt, main.history.prices[i]]));
  drawChart("ovChart", {
    type: "line",
    data: { labels: d.basket.dates, datasets: [
      { label: main.question + " (YES)", data: d.basket.dates.map((dt) => pmMap[dt] ?? null), borderColor: ORANGE,
        yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2 },
      { label: "AI basket (30 stocks)", data: d.basket.values, borderColor: BLUE, yAxisID: "y1", pointRadius: 0, borderWidth: 2 },
    ] },
    options: { scales: {
      x: { ticks: { maxTicksLimit: 8 } },
      y: { min: 0, max: 1, ticks: { callback: (v) => v * 100 + "%" }, title: { display: true, text: "YES price" } },
      y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "Basket index" } } } },
  });

  // Trigger monitor
  const t = d.triggers;
  drawChart("trigChart", {
    type: "bar",
    data: { labels: t.map((r) => r.ticker), datasets: [
      { label: "Current drawdown", data: t.map((r) => r.drawdown), backgroundColor: t.map((r) => (r.triggered ? ORANGE : BLUE)) },
      { label: "Trigger threshold", data: t.map((r) => r.threshold), type: "line", borderColor: NAVY, borderDash: [6, 4], pointRadius: 4, showLine: false, pointStyle: "line" },
    ] },
    options: { scales: { y: { min: 0, max: 1, ticks: { callback: (v) => v * 100 + "%" } } } },
  });
  table("trigTable", [
    { key: "label", label: "Event" }, { key: "ticker", label: "Ticker", fmt: (v) => `<a class="tick" href="/stock/${v}">${v}</a>` },
    { key: "last", label: "Last close", num: true, fmt: (v) => num(v) },
    { key: "ath", label: "All-time high", num: true, fmt: (v) => num(v) }, { key: "ath_date", label: "ATH date" },
    { key: "drawdown", label: "Drawdown", num: true, fmt: (v) => pct(v) },
    { key: "trigger_price", label: "Trigger price", num: true, fmt: (v) => num(v) },
    { key: "further_drop_needed", label: "Further drop needed", num: true, fmt: (v) => pct(v) },
    { key: "triggered", label: "Triggered?", fmt: (v) => (v ? '<span class="pill on">YES</span>' : '<span class="pill off">no</span>') },
  ], t);

  renderBasket(d.watchlist, "drawdown", -1);

  // header drop-down: jump to any stock page
  $("stockJump").innerHTML = '<option value="">Open stock page…</option>' +
    d.watchlist.map((w) => `<option value="${w.ticker}">${w.ticker} · ${w.name}</option>`).join("");
  $("stockJump").onchange = (e) => e.target.value && (location.href = "/stock/" + e.target.value);
}

// Sortable 30-stock table
function renderBasket(rows, key, dir) {
  rows = [...rows].sort((a, b) => ((a[key] ?? -9) > (b[key] ?? -9) ? dir : -dir));
  table("basketTable", [
    { key: "ticker", label: "Ticker", fmt: (v) => `<a class="tick" href="/stock/${v}">${v}</a>` },
    { key: "name", label: "Company", fmt: (v, r) => `<a href="/stock/${r.ticker}" style="color:inherit">${v}</a>` },
    { key: "spark", label: "60 days", fmt: (v) => sparkline(v) },
    { key: "last", label: "Last", num: true, fmt: (v) => num(v) },
    { key: "chg_1d", label: "Chg. %", num: true, fmt: (v) => (v > 0 ? "+" : "") + pct(v, 2), cls: signCls },
    { key: "ret_1m", label: "1-month", num: true, fmt: (v) => pct(v), cls: signCls },
    { key: "ret_ytd", label: "YTD", num: true, fmt: (v) => pct(v), cls: signCls },
    { key: "drawdown", label: "From ATH", num: true, fmt: (v) => "-" + pct(v) },
    { key: "vol_3m", label: "3m volatility", num: true, fmt: (v) => pct(v, 0) },
    { key: "rsi", label: "RSI (14)", num: true, fmt: (v, r) => `${v.toFixed(1)} <span class="small ${r.rsi_label === "Overbought" ? "sig-sell" : r.rsi_label === "Oversold" ? "sig-buy" : "muted"}">${r.rsi_label}</span>` },
    { key: "technical", label: "Technical", fmt: (v) => `<span class="${v.includes("Buy") ? "sig-buy" : v.includes("Sell") ? "sig-sell" : "sig-neutral"}"><b>${v}</b></span>` },
    { key: "corr_pm", label: "Corr. w/ Polymarket", num: true, fmt: (v) => (v === null ? "–" : v.toFixed(2)), cls: signCls },
  ], rows);
  document.querySelectorAll("#basketTable th").forEach((th) => th.addEventListener("click", () =>
    renderBasket(OVERVIEW.watchlist, th.dataset.key, key === th.dataset.key ? -dir : -1)));
}

// ======================================================================
// MONTE CARLO
// ======================================================================
function formParams() {
  const f = new FormData($("mcForm"));
  const p = Object.fromEntries(f.entries());
  p.remove_drift = $("mcForm").remove_drift.checked;
  return p;
}

$("mcForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("mcForm").querySelector("button[type=submit]"); btn.disabled = true;
  $("mcStatus").textContent = "Simulating…";
  const t0 = performance.now();
  try {
    const r = await api("/api/montecarlo", formParams());
    LAST_MC = r;
    $("mcStatus").textContent = `Done: ${num(r.n_paths, 0)} paths × ${r.horizon_days} days in ${((performance.now() - t0) / 1000).toFixed(1)}s`;
    renderMC(r);
  } catch (err) { $("mcStatus").textContent = "Error: " + err.message; }
  btn.disabled = false;
});

function renderMC(r) {
  // Trade-idea cards (one per open market)
  $("signals").innerHTML = r.signals.map((s, i) => `
    <div class="card signal">
      <div><div class="muted small">MARKET</div><b>${s.market}</b></div>
      <div><div class="muted small">MODEL</div><div class="big">${pct(s.model)}</div><div class="muted small">95%: ${pct(s.ci95[0])}–${pct(s.ci95[1])}</div></div>
      <div><div class="muted small">POLYMARKET</div><div class="big">${pct(s.market_price)}</div></div>
      <div><div class="muted small">EDGE (after costs)</div><div class="big ${signCls(s.edge)}">${(s.edge * 100).toFixed(1)}¢</div></div>
      <div><div class="muted small">SIGNAL</div><div class="big ${s.side === "BUY NO" ? "side-no" : "side-yes"}">${s.side}</div>
        <div class="muted small">${s.side === "HOLD" ? "edge below minimum" : pct(s.bankroll_fraction) + " of bankroll = $" + num(s.dollars)}</div></div>
      <div>${s.side === "HOLD" ? "" : `<button class="btn small" onclick="logTrade(${i})">Log paper trade</button>`}</div>
    </div>`).join("");

  // update overview KPI "Model:" lines
  r.signals.forEach((s) => { const el = $("kpi-model-" + s.market.replace(/\W/g, "")); if (el) el.textContent = `Model: ${pct(s.model)} · ${s.side}`; });

  // Event probabilities (longest-dated market)
  const markets = Object.keys(r.by_market);
  const colors = [BLUE, ORANGE, GREEN, GREY];
  const labels = r.event_names.map((n) => OVERVIEW.event_labels[n] || n);
  drawChart("evChart", {
    type: "bar",
    data: { labels, datasets: markets.map((m, i) => ({ label: m, data: r.event_names.map((n) => r.by_market[m].event_probs[n]), backgroundColor: colors[i % 4] })) },
    options: { indexAxis: "y", scales: { x: { min: 0, max: 1, ticks: { callback: (v) => v * 100 + "%" } }, y: { ticks: { font: { size: 10 } } } } },
  });
  drawChart("cntChart", {
    type: "bar",
    data: { labels: ["0", "1", "2", "3", "4", "5", "6"], datasets: [{ label: "share of paths (longest deadline)",
      data: r.max_events_hist.map((c) => c / r.n_paths), backgroundColor: r.max_events_hist.map((_, i) => (i >= 3 ? ORANGE : GREY)) }] },
    options: { scales: { y: { ticks: { callback: (v) => (v * 100).toFixed(0) + "%" } }, x: { title: { display: true, text: "events in one window (3+ = YES)" } } } },
  });
  fan("fanSoxx", r.fan.SOXX, "SOXX −40% trigger (at today's ATH)");
  fan("fanNvda", r.fan.NVDA, "NVDA −50% trigger (at today's ATH)");

  // Convergence of the nearest-deadline-with-most-days market
  const longM = markets[markets.length - 1];
  const conv = r.by_market[longM].convergence;
  drawChart("convChart", {
    type: "line",
    data: { labels: conv.map((c) => c.n), datasets: [
      { label: "95% upper", data: conv.map((c) => c.hi), borderColor: "transparent", backgroundColor: "rgba(245,158,11,.15)", fill: "+1", pointRadius: 0, group: "95% band", chipColor: "rgba(245,158,11,.5)" },
      { label: "95% lower", data: conv.map((c) => c.lo), borderColor: "transparent", pointRadius: 0, group: "95% band", areaable: false },
      { label: `P(YES) · ${longM}`, data: conv.map((c) => c.p), borderColor: BLUE, pointRadius: 0, borderWidth: 2 },
    ] },
    options: { scales: { x: { type: "logarithmic", title: { display: true, text: "number of simulated paths" } },
      y: { ticks: { callback: (v) => (v * 100).toFixed(0) + "%" } } } },
  });
}

function fan(id, f, trigLabel) {
  const ds = (k, label, fill, color) => ({ label, data: f[k], borderColor: color, backgroundColor: "rgba(249,115,22,.12)", fill, pointRadius: 0, borderWidth: k === "p50" ? 2 : 1,
    group: k === "p50" ? "Median" : (k === "p95" || k === "p5") ? "90% of paths" : "50% of paths", chipColor: k === "p50" ? ORANGE : "rgba(249,115,22,.45)", areaable: false });
  drawChart(id, {
    type: "line",
    data: { labels: f.day, datasets: [
      ds("p95", "95th pct", false, "rgba(249,115,22,.45)"), ds("p75", "75th", "-1", "rgba(249,115,22,.45)"),
      ds("p50", "median", false, ORANGE), ds("p25", "25th", false, "rgba(249,115,22,.45)"), ds("p5", "5th pct", "-1", "rgba(249,115,22,.45)"),
      { label: trigLabel, data: f.day.map(() => f.trigger_level), borderColor: NAVY, borderDash: [6, 4], pointRadius: 0 },
    ] },
    options: { plugins: { legend: { display: false } }, scales: { x: { title: { display: true, text: "trading days from today" } } } },
  });
}

async function logTrade(i) {
  const s = LAST_MC.signals[i];
  await api("/api/paper_trades", s);
  alertBox(`Logged paper trade: ${s.side} · ${s.market}`);
}
function alertBox(msg) { $("mcStatus").textContent = msg; }

// ======================================================================
// ACCURACY TESTING
// ======================================================================
async function runBacktest(kind) {
  const btns = [$("runCalib"), $("runStrat")]; btns.forEach((b) => (b.disabled = true));
  $("btStatus").textContent = "Running walk-forward backtest… (this can take 10-60 seconds)";
  const t0 = performance.now();
  try {
    const r = await api("/api/backtest", { ...formParams(), kind, bt_paths: $("btPaths").value });
    $("btStatus").textContent = `Done in ${((performance.now() - t0) / 1000).toFixed(1)}s`;
    kind === "calibration" ? renderCalib(r) : renderStrat(r);
  } catch (err) { $("btStatus").textContent = "Error: " + err.message; }
  btns.forEach((b) => (b.disabled = false));
}
$("runCalib").onclick = () => runBacktest("calibration");
$("runStrat").onclick = () => runBacktest("strategy");

const NICE = { E1_NVDA: "NVDA −50%", E2_SOXX: "SOXX −40%", E6_SUPPLIER: "Supplier −50%", ALL_3_PRICE_EVENTS: "All 3 in one 90-day window" };

function renderCalib(r) {
  $("calibOut").classList.remove("hidden");
  table("calibTable", [
    { key: "target", label: "Forecast target (next 6 months)", fmt: (v) => NICE[v] || v },
    { key: "n", label: "Test dates", num: true },
    { key: "base_rate", label: "Happened", num: true, fmt: (v) => pct(v) },
    { key: "avg_forecast", label: "Avg forecast", num: true, fmt: (v) => pct(v) },
    { key: "brier", label: "Brier (model)", num: true, fmt: (v) => v.toFixed(4) },
    { key: "brier_climatology", label: "Brier (base rate)", num: true, fmt: (v) => v.toFixed(4) },
    { key: "skill_score", label: "Skill score", num: true, fmt: (v) => (v === null ? "n/a" : v.toFixed(2)), cls: signCls },
  ], r.summary);

  drawChart("relChart", {
    type: "scatter",
    data: { datasets: [
      { label: "Perfect calibration", data: [{ x: 0, y: 0 }, { x: 1, y: 1 }], showLine: true, borderColor: GREY, borderDash: [5, 5], pointRadius: 0 },
      { label: "Model (bubble size = # forecasts)", data: r.calibration.map((c) => ({ x: c.avg_forecast, y: c.observed, n: c.n })),
        backgroundColor: ORANGE, pointRadius: r.calibration.map((c) => 3 + Math.sqrt(c.n)) },
    ] },
    options: { scales: { x: { min: 0, max: 1, title: { display: true, text: "forecast probability" } }, y: { min: 0, max: 1, title: { display: true, text: "observed frequency" } } } },
  });
  const s = r.series.ALL_3_PRICE_EVENTS;
  drawChart("calSeries", {
    type: "line",
    data: { labels: s.dates, datasets: [
      { label: "Model forecast", data: s.forecast, borderColor: BLUE, pointRadius: 0, borderWidth: 2 },
      { label: "Actually happened (1 = yes)", data: s.outcome, borderColor: ORANGE, stepped: true, pointRadius: 0, backgroundColor: "rgba(249,115,22,.1)", fill: true },
    ] },
    options: { scales: { y: { min: 0, max: 1 }, x: { ticks: { maxTicksLimit: 8 } } } },
  });
}

function renderStrat(r) {
  $("stratOut").classList.remove("hidden");
  const s = r.stats;
  $("stratKpis").innerHTML = [
    ["Total return", pct(s.total_return), `$${num(s.start_bankroll, 0)} → $${num(s.end_equity, 0)}`],
    ["Trades", s.n_trades, "weekly rebalanced"], ["Hit rate", pct(s.hit_rate), "trades with positive P&L"],
    ["Max drawdown", pct(s.max_drawdown), "peak-to-trough"], ["Avg edge", s.avg_edge === null ? "–" : (s.avg_edge * 100).toFixed(1) + "¢", "at entry, after costs"],
  ].map(([l, v, n]) => `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div><div class="note">${n}</div></div>`).join("");

  drawChart("eqChart", { type: "line",
    data: { labels: r.equity_curve.map((e) => e.date), datasets: [{ label: "Equity ($)", data: r.equity_curve.map((e) => e.equity), borderColor: GREEN, pointRadius: 0, borderWidth: 2 }] } });

  const colors = [BLUE, ORANGE, GREEN, NAVY];
  const allDates = [...new Set(Object.values(r.series).flatMap((x) => x.dates))].sort();
  const ds = [];
  Object.entries(r.series).forEach(([m, x], i) => {
    const mapM = Object.fromEntries(x.dates.map((d, j) => [d, x.model[j]]));
    const mapP = Object.fromEntries(x.dates.map((d, j) => [d, x.market[j]]));
    ds.push({ label: "Model · " + m, data: allDates.map((d) => mapM[d] ?? null), borderColor: colors[i % 4], pointRadius: 0, spanGaps: true });
    ds.push({ label: "Market · " + m, data: allDates.map((d) => mapP[d] ?? null), borderColor: colors[i % 4], borderDash: [5, 4], pointRadius: 0, spanGaps: true });
  });
  drawChart("mvmChart", { type: "line", data: { labels: allDates, datasets: ds },
    options: { scales: { y: { min: 0, max: 1, ticks: { callback: (v) => v * 100 + "%" } } }, plugins: { legend: { labels: { font: { size: 9 }, boxWidth: 10 } } } } });

  table("brierTable", [
    { key: "market", label: "Market" }, { key: "outcome", label: "Resolved" }, { key: "n", label: "Weeks", num: true },
    { key: "brier_model", label: "Brier · model", num: true, fmt: (v) => v.toFixed(4) },
    { key: "brier_market", label: "Brier · Polymarket", num: true, fmt: (v) => v.toFixed(4) },
  ], r.brier_resolved.length ? r.brier_resolved : [{ market: "No resolved markets with history yet", outcome: "", n: 0, brier_model: 0, brier_market: 0 }]);

  table("tradeTable", [
    { key: "date", label: "Date" }, { key: "market", label: "Market" }, { key: "side", label: "Side" },
    { key: "model", label: "Model", num: true, fmt: (v) => pct(v) }, { key: "price", label: "YES price", num: true, fmt: (v) => pct(v) },
    { key: "edge", label: "Edge", num: true, fmt: (v) => (v * 100).toFixed(1) + "¢" },
    { key: "stake", label: "Stake ($)", num: true, fmt: (v) => num(v) },
    { key: "pnl", label: "P&L ($)", num: true, fmt: (v) => num(v), cls: signCls },
  ], [...r.trades].reverse());
}

// ======================================================================
// PAPER TRADES
// ======================================================================
async function loadPaper() {
  const rows = await api("/api/paper_trades");
  if (!rows.length) { $("paperTable").innerHTML = "<tr><td>No paper trades yet - run the Monte Carlo and click “Log paper trade”.</td></tr>"; return; }
  table("paperTable", Object.keys(rows[0]).map((k) => ({ key: k, label: k })), rows.reverse());
}

// ---------- start ----------
$("refreshBtn").onclick = () => loadOverview(true).catch((e) => alert(e.message));
loadOverview().then(() => $("mcForm").requestSubmit()).catch((e) => {
  $("warnings").innerHTML = `<div class="warn">⚠ Could not load data: ${e.message}</div>`;
});
