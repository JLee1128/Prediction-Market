// charts.js - dark ember theme for Chart.js + an investing.com-style toolbar.
// ===========================================================================
// Every LINE chart in the app gets a toolbar above it with:
//   * time ranges   1M 3M 6M YTD 1Y 5Y Max   (only when the x-axis is dates/time)
//   * series chips  click a coloured chip to show / hide that line
//   * Line / Area   switch the main lines between plain lines and filled areas
//   * Lin / Log     linear or logarithmic price scale (stock pages)
//
// How it works: ChartKit keeps a FULL copy of each chart's data, and every
// button click rebuilds what's visible from that copy (so zooming in and out
// never loses data). Settings are remembered per chart while the page is open.

// ---------- theme (colours from blockchainumd.xyz) ----------
const EMBER = { amber: "#f59e0b", orange: "#f97316", red: "#dc2626", light: "#e7e5e4",
                stone: "#78716c", up: "#22c55e", down: "#ef4444", text: "#b7b2ac", line: "#232323" };
Chart.defaults.color = EMBER.text;
Chart.defaults.borderColor = EMBER.line;
Chart.defaults.font.family = "'Space Grotesk', system-ui, sans-serif";
Chart.defaults.plugins.tooltip.backgroundColor = "#1b1b1b";
Chart.defaults.plugins.tooltip.borderColor = "#333";
Chart.defaults.plugins.tooltip.borderWidth = 1;
Chart.defaults.plugins.tooltip.titleColor = EMBER.light;
Chart.defaults.plugins.tooltip.bodyColor = EMBER.light;
Chart.defaults.interaction = { mode: "index", intersect: false };   // crosshair-style tooltips

function hexA(hex, a) {               // "#f97316", 0.2 -> "rgba(249,115,22,0.2)"
  if (!hex || hex[0] !== "#") return hex;
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}

const DATE_RANGES = [
  { label: "1M", days: 31 }, { label: "3M", days: 92 }, { label: "6M", days: 183 },
  { label: "YTD" }, { label: "1Y", days: 365 }, { label: "5Y", days: 1826 }, { label: "Max" },
];
const TIME_RANGES = [
  { label: "1H", ms: 36e5 }, { label: "6H", ms: 6 * 36e5 }, { label: "24H", ms: 24 * 36e5 }, { label: "Max" },
];

const ChartKit = {
  st: {},   // per-chart settings: range, hidden series, line/area, log

  /**
   * Attach (or refresh) the toolbar for a chart.
   *   id    : canvas id
   *   chart : the Chart.js object
   *   opts  : { xKind: "date" | "time" | "none", ranges, defaultRange, area: bool, log: bool, axis: "y",
 *             hideRanges: bool (follow another chart's range), onApply: fn called after each change }
   * Dataset flags you can set: areaable (gets filled in Area mode), group (chips that
   * toggle together), noChip (never shown as a chip).
   */
  attach(id, chart, opts = {}) {
    const old = this.st[id] || {};
    const s = (this.st[id] = {
      range: old.range || opts.defaultRange || "Max", hidden: old.hidden || new Set(),
      type: old.type || "line", log: old.log || false, opts, chart,
    });
    s.full = { labels: chart.data.labels ? [...chart.data.labels] : null,
               data: chart.data.datasets.map((d) => d.data.slice()) };
    chart.options.plugins.legend.display = false;          // the chips replace the legend
    this.renderBar(id);
    this.apply(id);
  },

  apply(id) {
    const s = this.st[id], ch = s.chart, o = s.opts;
    let start = 0, minX = null;
    const r = (o.ranges || []).find((x) => x.label === s.range);
    if (r && s.range !== "Max") {
      if (o.xKind === "time") minX = Date.now() - r.ms;
      else if (o.xKind === "date" && s.full.labels && s.full.labels.length) {
        const labels = s.full.labels, last = new Date(labels[labels.length - 1]);
        const from = r.label === "YTD" ? new Date(last.getFullYear(), 0, 1) : new Date(last - r.days * 864e5);
        const iso = from.toISOString().slice(0, 10);
        start = Math.max(0, labels.findIndex((l) => l >= iso));
      }
    }
    if (s.full.labels) ch.data.labels = s.full.labels.slice(start);
    ch.data.datasets.forEach((d, i) => {
      const full = s.full.data[i] || [];
      if (o.xKind === "time" && minX && d.flat && full.length) {
        // flat reference line (e.g. the model probability): redraw it across the visible window
        d.data = [{ x: minX, y: full[0].y }, { x: full[full.length - 1].x, y: full[0].y }];
      } else {
        d.data = o.xKind === "time" ? (minX ? full.filter((p) => p.x >= minX) : full) : full.slice(start);
      }
      d.hidden = s.hidden.has(d.group || d.label);
      if (d.areaable) {
        d.fill = s.type === "area" ? "origin" : false;
        d.backgroundColor = s.type === "area" ? hexA(d.borderColor, 0.14) : d.borderColor;
      }
    });
    if (o.xKind === "time") ch.options.scales.x.min = minX || undefined;
    if (o.log) ch.options.scales[o.axis || "y"].type = s.log ? "logarithmic" : "linear";
    ch.update("none");
    if (o.onApply) o.onApply(s);
  },

  renderBar(id) {
    const s = this.st[id], o = s.opts, ch = s.chart;
    let bar = document.getElementById(id + "-bar");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = id + "-bar"; bar.className = "toolbar";
      const canvas = document.getElementById(id);
      canvas.parentNode.insertBefore(bar, canvas);
    }
    // chips: one per series (or per group)
    const chips = [];
    ch.data.datasets.forEach((d) => {
      const key = d.group || d.label;
      if (d.noChip || chips.find((c) => c.key === key)) return;
      chips.push({ key, color: d.chipColor || d.borderColor });
    });
    const sig = JSON.stringify([chips.map((c) => c.key), s.range, s.type, s.log, [...s.hidden]]);
    if (bar.dataset.sig === sig) return;          // nothing changed -> don't redraw buttons
    bar.dataset.sig = sig;

    const seg = (items, cur, attr) => `<div class="seg">${items.map((x) =>
      `<button data-${attr}="${x}" class="${x === cur ? "on" : ""}">${x}</button>`).join("")}</div>`;
    const left = [];
    if (o.ranges && o.xKind !== "none" && !o.hideRanges) left.push(seg(o.ranges.map((r) => r.label), s.range, "range"));
    if (o.area !== false) left.push(seg(["Line", "Area"], s.type === "area" ? "Area" : "Line", "type"));
    if (o.log) left.push(seg(["Lin", "Log"], s.log ? "Log" : "Lin", "log"));
    bar.innerHTML = `<div class="group">${left.join("")}</div><div class="group">${chips.map((c) =>
      `<span class="chip ${s.hidden.has(c.key) ? "off" : ""}" data-key="${c.key.replace(/"/g, "&quot;")}">
         <i style="background:${c.color}"></i>${c.key}</span>`).join("")}</div>`;

    // Always look up the CURRENT settings at click time (charts that refresh
    // every second, like the Live chart, replace their settings object).
    const cur = () => this.st[id];
    const redo = () => { this.renderBar(id); this.apply(id); };
    bar.querySelectorAll("[data-range]").forEach((b) => (b.onclick = () => { cur().range = b.dataset.range; redo(); }));
    bar.querySelectorAll("[data-type]").forEach((b) => (b.onclick = () => { cur().type = b.dataset.type === "Area" ? "area" : "line"; redo(); }));
    bar.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => { cur().log = b.dataset.log === "Log"; redo(); }));
    bar.querySelectorAll(".chip").forEach((c) => (c.onclick = () => {
      const k = c.dataset.key, h = cur().hidden;
      h.has(k) ? h.delete(k) : h.add(k);
      redo();
    }));
  },
};

// Tiny inline sparkline (SVG) for tables, green if up over the period, red if down.
function sparkline(values, w = 90, h = 26) {
  const v = (values || []).filter((x) => x != null);
  if (v.length < 2) return "";
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const pts = v.map((x, i) => `${(i / (v.length - 1)) * w},${h - 2 - ((x - lo) / span) * (h - 4)}`).join(" ");
  const col = v[v.length - 1] >= v[0] ? EMBER.up : EMBER.down;
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline points="${pts}" fill="none" stroke="${col}" stroke-width="1.5"/></svg>`;
}
