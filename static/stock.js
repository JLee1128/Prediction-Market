// stock.js - fills in one stock page (/stock/<TICKER>).
// =====================================================
// 1. Ask the server for this stock's prices + indicators (/api/stock/<TICKER>)
// 2. Draw the price chart, RSI and MACD (with investing.com-style toolbars)
// 3. Fill the quote header, stats, technical summary and the basket list

const TICKER = document.body.dataset.ticker;
const s$ = (id) => document.getElementById(id);
const P = (x, d = 2) => (x == null ? "–" : (x * 100).toFixed(d) + "%");
const N = (x, d = 2) => (x == null ? "–" : Number(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));
const signed = (x, d = 2) => (x == null ? "–" : `<span class="${x >= 0 ? "pos" : "neg"}">${x >= 0 ? "+" : ""}${(x * 100).toFixed(d)}%</span>`);
const actionCls = (a) => (a.includes("Buy") ? "sig-buy" : a.includes("Sell") ? "sig-sell" : "sig-neutral");

async function loadStock() {
  const res = await fetch("/api/stock/" + TICKER);
  const d = await res.json();
  if (!res.ok) { s$("error").innerHTML = `<div class="card neg">${d.error}</div>`; return; }

  const st = d.stats;
  // ---------- header ----------
  s$("name").textContent = d.name;
  s$("px").textContent = N(st.last);
  const abs = st.last - st.prev;
  s$("chg").innerHTML = `<span class="${abs >= 0 ? "pos" : "neg"}">${abs >= 0 ? "+" : ""}${N(abs)} (${abs >= 0 ? "+" : ""}${(st.chg_1d * 100).toFixed(2)}%)</span>`;
  s$("asOf").textContent = `Daily close · ${st.date} · Alpaca`;
  s$("sourceBadge").textContent = d.source === "live" ? "Stocks: LIVE" : "Stocks: DEMO";
  s$("sourceBadge").className = "badge " + (d.source === "live" ? "live" : "demo");
  document.title = `${d.ticker} ${N(st.last)} · AI Bubble Monitor`;

  // ---------- key stats grid ----------
  const stat = (k, v) => `<div><span>${k}</span><b>${v}</b></div>`;
  s$("stats").innerHTML = [
    stat("Prev. close", N(st.prev)), stat("1 week", signed(st.chg_1w)), stat("1 month", signed(st.chg_1m)), stat("3 months", signed(st.chg_3m)),
    stat("YTD", signed(st.chg_ytd)), stat("1 year", signed(st.chg_1y)), stat("52-wk range", `${N(st.low_52w)} – ${N(st.high_52w)}`),
    stat("All-time high", `${N(st.ath)} <span class="muted small">${st.ath_date}</span>`),
    stat("From ATH", `<span class="neg">-${P(st.drawdown, 1)}</span>`), stat("3m volatility", P(st.vol_3m, 0)),
    stat("RSI (14)", `${st.rsi.toFixed(1)} <span class="small muted">${st.rsi_label}</span>`),
    stat("Technical", `<span class="${actionCls(d.summary.overall)}">${d.summary.overall}</span>`),
  ].join("");

  // ---------- price chart ----------
  const ds = [
    { label: "Price", data: d.close, borderColor: EMBER.orange, borderWidth: 2, pointRadius: 0, areaable: true },
    { label: "SMA 20", data: d.sma20, borderColor: EMBER.light, borderWidth: 1, pointRadius: 0 },
    { label: "SMA 50", data: d.sma50, borderColor: EMBER.amber, borderWidth: 1.3, pointRadius: 0 },
    { label: "SMA 200", data: d.sma200, borderColor: EMBER.red, borderWidth: 1.3, pointRadius: 0 },
    { label: "Bollinger upper", data: d.bb_upper, borderColor: "rgba(231,229,228,.35)", borderWidth: 1, pointRadius: 0, group: "Bollinger (20,2)", chipColor: "#78716c" },
    { label: "Bollinger lower", data: d.bb_lower, borderColor: "rgba(231,229,228,.35)", borderWidth: 1, pointRadius: 0, group: "Bollinger (20,2)",
      fill: "-1", backgroundColor: "rgba(231,229,228,.04)" },
    { label: "All-time high", data: d.ath_line, borderColor: "#57534e", borderWidth: 1, borderDash: [3, 3], pointRadius: 0 },
  ];
  if (d.trigger) {
    // Polymarket trigger: the price that would be X% below the running all-time high
    ds.push({ label: `Polymarket trigger (−${d.trigger.drawdown * 100}%)`, data: d.ath_line.map((v) => (v == null ? null : +(v * (1 - d.trigger.drawdown)).toFixed(2))),
      borderColor: EMBER.red, borderDash: [8, 5], borderWidth: 1.5, pointRadius: 0 });
  }
  if (d.pm_main.values) {
    ds.push({ label: "Polymarket YES (right axis)", data: d.pm_main.values, borderColor: "#a78bfa", borderWidth: 1.5, pointRadius: 0, yAxisID: "y1", spanGaps: true });
  }
  const priceChart = new Chart(s$("priceChart"), {
    type: "line", data: { labels: d.dates, datasets: ds },
    options: { responsive: true, animation: false, plugins: { legend: { display: false } },
      scales: { x: { ticks: { maxTicksLimit: 9 } },
                y: { position: "right", ticks: { callback: (v) => N(v, v < 10 ? 2 : 0) } },
                y1: { position: "left", min: 0, max: 1, display: "auto", grid: { drawOnChartArea: false }, ticks: { callback: (v) => v * 100 + "%" } } } },
  });
  // Start with the extras hidden, like investing.com (click a chip to add them).
  ChartKit.st.priceChart = { hidden: new Set(["SMA 20", "Bollinger (20,2)", "All-time high", "Polymarket YES (right axis)"]) };
  ChartKit.attach("priceChart", priceChart, { xKind: "date", ranges: DATE_RANGES, defaultRange: "1Y", log: true, axis: "y",
    onApply: (s) => ["rsiChart", "macdChart"].forEach((id) => {          // keep RSI / MACD on the same dates
      const o = ChartKit.st[id];
      if (o && o.range !== s.range) { o.range = s.range; ChartKit.apply(id); }
    }) });

  // ---------- RSI chart ----------
  const rsiChart = new Chart(s$("rsiChart"), {
    type: "line",
    data: { labels: d.dates, datasets: [
      { label: "RSI (14)", data: d.rsi, borderColor: EMBER.amber, borderWidth: 1.6, pointRadius: 0 },
      { label: "Overbought (70)", data: d.dates.map(() => 70), borderColor: "rgba(239,68,68,.7)", borderDash: [5, 4], borderWidth: 1, pointRadius: 0, group: "70 / 30 lines" },
      { label: "Oversold (30)", data: d.dates.map(() => 30), borderColor: "rgba(34,197,94,.7)", borderDash: [5, 4], borderWidth: 1, pointRadius: 0, group: "70 / 30 lines",
        fill: "-1", backgroundColor: "rgba(245,158,11,.05)" },
    ] },
    options: { responsive: true, animation: false, plugins: { legend: { display: false } },
      scales: { x: { ticks: { maxTicksLimit: 9 } }, y: { position: "right", min: 0, max: 100, ticks: { stepSize: 10, callback: (v) => ([30, 50, 70].includes(v) ? v : "") } } } },
  });
  ChartKit.st.rsiChart = { range: ChartKit.st.priceChart.range };
  ChartKit.attach("rsiChart", rsiChart, { xKind: "date", ranges: DATE_RANGES, hideRanges: true, area: false });

  // ---------- MACD chart ----------
  const macdChart = new Chart(s$("macdChart"), {
    type: "line",
    data: { labels: d.dates, datasets: [
      { type: "bar", label: "Histogram", data: d.macd_hist, backgroundColor: d.macd_hist.map((v) => (v >= 0 ? "rgba(34,197,94,.55)" : "rgba(239,68,68,.55)")),
        chipColor: "#78716c", borderColor: "#78716c" },
      { label: "MACD", data: d.macd, borderColor: EMBER.orange, borderWidth: 1.4, pointRadius: 0 },
      { label: "Signal", data: d.macd_signal, borderColor: EMBER.light, borderWidth: 1.2, pointRadius: 0 },
    ] },
    options: { responsive: true, animation: false, plugins: { legend: { display: false } }, scales: { x: { ticks: { maxTicksLimit: 9 } }, y: { position: "right" } } },
  });
  ChartKit.st.macdChart = { range: ChartKit.st.priceChart.range };
  ChartKit.attach("macdChart", macdChart, { xKind: "date", ranges: DATE_RANGES, hideRanges: true, area: false });
  // histogram bar colours must be re-sliced with the range
  const fullHistColors = macdChart.data.datasets[0].backgroundColor;
  ChartKit.st.macdChart.opts.onApply = (s) => {
    const n = macdChart.data.labels.length;
    macdChart.data.datasets[0].backgroundColor = fullHistColors.slice(fullHistColors.length - n);
    macdChart.update("none");
  };
  ChartKit.apply("macdChart");

  // ---------- technical summary ----------
  const sm = d.summary;
  s$("overall").innerHTML = `<span class="${actionCls(sm.overall)}">${sm.overall}</span>`;
  s$("needle").style.left = ((sm.score + 1) / 2) * 100 + "%";
  s$("votes").innerHTML = `<span class="sig-buy">Buy ${sm.buys}</span> · Neutral ${sm.neutral} · <span class="sig-sell">Sell ${sm.sells}</span>`;
  s$("techTable").innerHTML = "<tr><th>Indicator</th><th class='num'>Value</th><th>Action</th></tr>" +
    sm.rows.map((r) => `<tr title="${r.note}"><td>${r.name}</td><td class="num">${r.value}</td><td class="${actionCls(r.action)}"><b>${r.action}</b></td></tr>`).join("");

  s$("rsiNow").innerHTML = `<span class="${st.rsi >= 70 ? "sig-sell" : st.rsi <= 30 ? "sig-buy" : ""}">${st.rsi.toFixed(1)}</span>`;
  s$("rsiWord").textContent = st.rsi >= 70 ? "Overbought: the stock has risen fast; pull-backs are more common from here."
    : st.rsi <= 30 ? "Oversold: the stock has fallen fast; bounces are more common from here."
    : "Neutral: between 30 and 70, no extreme reading.";

  // ---------- Polymarket trigger card ----------
  if (d.trigger) {
    const trig = st.ath * (1 - d.trigger.drawdown);
    const need = Math.max(0, 1 - trig / st.last);
    s$("triggerCard").style.display = "";
    s$("triggerBody").innerHTML = `<p class="muted small">${d.trigger.label} counts toward the “AI bubble burst” market (3 of 6 events in 90 days).</p>
      <div class="stat-grid" style="grid-template-columns:1fr">
        <div><span>Trigger price</span><b>${N(trig)}</b></div>
        <div><span>Now</span><b>${N(st.last)}</b></div>
        <div><span>Further drop needed</span><b class="${need === 0 ? "neg" : ""}">${need === 0 ? "TRIGGERED" : P(need, 1)}</b></div></div>`;
    s$("triggerBadge").innerHTML = `<span class="pill on">Polymarket trigger stock · ${need === 0 ? "triggered" : P(need, 1) + " to go"}</span>`;
  }

  // ---------- stock switcher (prev / next / drop-down) ----------
  const list = d.watchlist, i = list.indexOf(d.ticker);
  s$("stockJump").innerHTML = list.map((t) => `<option ${t === d.ticker ? "selected" : ""}>${t}</option>`).join("");
  s$("stockJump").onchange = (e) => (location.href = "/stock/" + e.target.value);
  s$("prevStock").onclick = () => (location.href = "/stock/" + list[(i - 1 + list.length) % list.length]);
  s$("nextStock").onclick = () => (location.href = "/stock/" + list[(i + 1) % list.length]);
}

// Sidebar list of all basket stocks with price change + RSI
async function loadPeers() {
  const ov = await fetch("/api/overview").then((r) => r.json());
  s$("peers").innerHTML = "<tr><th>Ticker</th><th class='num'>Chg %</th><th class='num'>RSI</th></tr>" +
    ov.watchlist.map((w) => `<tr${w.ticker === TICKER ? ' style="background:rgba(249,115,22,.08)"' : ""}>
      <td><a class="tick" href="/stock/${w.ticker}">${w.ticker}</a></td>
      <td class="num ${w.chg_1d >= 0 ? "pos" : "neg"}">${w.chg_1d >= 0 ? "+" : ""}${(w.chg_1d * 100).toFixed(2)}%</td>
      <td class="num ${w.rsi >= 70 ? "sig-sell" : w.rsi <= 30 ? "sig-buy" : ""}">${w.rsi.toFixed(0)}</td></tr>`).join("");
}

loadStock().then(loadPeers);
