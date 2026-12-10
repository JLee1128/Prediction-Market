"""
app.py  -  the web server. Run it with:   python app.py
=====================================================
Then open  http://127.0.0.1:5000  in your browser.

How the pieces connect:

  browser (templates/index.html + static/app.js)
        |   asks for JSON at the /api/... addresses below
        v
  app.py  (this file)
        |-- data/pipeline.py      STEP 1  data pull  (Alpaca + Polymarket)
        |-- model/monte_carlo.py  STEP 2  signal     (our probability)
        |-- model/strategy.py     STEP 3-5 sizing, paper execution, logging
        '-- model/backtest.py     accuracy testing   (Brier, calibration, P&L)
"""

import json
import math
import threading

import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request

import config
from data import live, pipeline
from model import backtest, indicators, monte_carlo as mc, strategy, triggers

app = Flask(__name__)
_DATA = {}            # downloaded data lives here while the server runs
_BACKTEST_CACHE = {}  # backtests are slow-ish, so remember recent results
_LAST_MODEL = {}      # last Monte Carlo answer per market (used by the Live tab)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
_LOCK = threading.Lock()   # several browser requests can arrive at once


def get_data(refresh=False):
    with _LOCK:            # make sure only ONE request downloads the data
        if refresh or not _DATA:
            new = pipeline.load_all(force_refresh=refresh)
            _DATA.clear()
            _DATA.update(new)
            _BACKTEST_CACHE.clear()
    return _DATA


def clean(obj):
    """Make numpy / pandas values safe to send as JSON (NaN -> null)."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        return None if math.isnan(float(obj)) or math.isinf(float(obj)) else float(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp,)):
        return obj.strftime("%Y-%m-%d")
    return obj


def read_params(body):
    """Merge what the user typed in the web page with the defaults in config.py."""
    mcp = dict(config.MC_DEFAULTS)
    for k in mcp:
        if k in body and body[k] not in (None, ""):
            v = body[k]
            if isinstance(mcp[k], bool):
                mcp[k] = v in (True, "true", "1", 1, "on")
            elif isinstance(mcp[k], int):
                mcp[k] = int(float(v))
            elif isinstance(mcp[k], float):
                mcp[k] = float(v)
            else:
                mcp[k] = v
    mcp["n_paths"] = max(200, min(mcp["n_paths"], 50000))  # keep it sane
    sp = dict(config.STRATEGY_DEFAULTS)
    for k in sp:
        if k in body and body[k] not in (None, ""):
            sp[k] = float(body[k])
    non_price = {k: float(body.get(k, v["annual_prob"]))
                 for k, v in config.NON_PRICE_EVENTS.items()}
    return mcp, sp, non_price


def open_market_horizons(data):
    last = data["prices"].index[-1]
    out = {}
    for m in data["event"]["markets"]:
        dl = mc.deadline_of(m["end_date"])
        if not m["closed"] and dl > last:
            out[m["question"]] = mc.trading_days_until(last, dl)
    return out


def main_market(data):
    """The open market with the most trading history (used for charts)."""
    open_m = [m for m in data["event"]["markets"] if not m["closed"]]
    pool = open_m or data["event"]["markets"]
    return max(pool, key=lambda m: len(data["pm_history"].get(m["yes_token"], [])))


# ---------------------------------------------------------------------------
# pages + API
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/overview")
def overview():
    data = get_data(refresh=request.args.get("refresh") == "1")
    prices = data["prices"]
    mm = main_market(data)
    pm_main = data["pm_history"].get(mm["yes_token"])

    # Equal-weight "AI basket": average daily return of all watchlist stocks.
    rets = prices.pct_change(fill_method=None)
    basket = (1 + rets.mean(axis=1).fillna(0)).cumprod()
    since = pm_main.index[0] - pd.Timedelta(days=30) if pm_main is not None and len(pm_main) else prices.index[-260]
    b = basket[basket.index >= since]
    b = b / b.iloc[0] * 100

    flags = triggers.event_flags(prices[config.TRIGGER_TICKERS].ffill())
    window_count = triggers.events_in_window(flags)
    recent_flags = flags.iloc[-config.WINDOW_TRADING_DAYS:].any()

    markets = []
    for m in data["event"]["markets"]:
        h = data["pm_history"].get(m["yes_token"])
        markets.append({
            "question": m["question"], "deadline": mc.deadline_of(m["end_date"]),
            "yes_price": m["yes_price"], "closed": m["closed"], "volume": m["volume"],
            "history": {"dates": [d.strftime("%Y-%m-%d") for d in h.index],
                        "prices": h.round(4).tolist()} if h is not None else None,
        })

    return jsonify(clean({
        "source": data["source"], "pm_source": data.get("pm_source", data["source"]),
        "warnings": data["warnings"],
        "as_of": prices.index[-1], "title": data["event"]["title"],
        "markets": markets, "main_market": mm["question"],
        "triggers": triggers.trigger_status(prices),
        "price_events_in_window": int(window_count.iloc[-1]),
        "price_events_recent": {k: bool(v) for k, v in recent_flags.items()},
        "event_labels": {**{k: v["label"] for k, v in config.PRICE_EVENTS.items()},
                         **{k: v["label"] for k, v in config.NON_PRICE_EVENTS.items()}},
        "watchlist": triggers.watchlist_table(prices, pm_main),
        "basket": {"dates": [d.strftime("%Y-%m-%d") for d in b.index], "values": b.round(2).tolist()},
        "defaults": {"mc": config.MC_DEFAULTS, "strategy": config.STRATEGY_DEFAULTS,
                     "non_price": {k: v["annual_prob"] for k, v in config.NON_PRICE_EVENTS.items()}},
    }))


@app.route("/api/montecarlo", methods=["POST"])
def run_monte_carlo():
    data = get_data()
    mcp, sp, non_price = read_params(request.get_json(silent=True) or {})
    horizons = open_market_horizons(data)
    if not horizons:
        return jsonify({"error": "No open markets left to simulate."}), 400

    inputs = mc.prepare_inputs(data["prices"], lookback_years=mcp["lookback_years"],
                               remove_drift=mcp["remove_drift"], vol_regime=mcp["vol_regime"])
    result = mc.simulate(inputs, horizons, non_price, n_paths=mcp["n_paths"],
                         block_size=mcp["block_size"], seed=mcp["seed"])

    # Turn the model probability into a trade idea for each open market.
    prices_now = {m["question"]: m["yes_price"] for m in data["event"]["markets"]}
    signals = []
    for q, r in result["by_market"].items():
        d = strategy.decide(r["p_yes"], prices_now[q], sp)
        signals.append({"market": q, "model": r["p_yes"], "ci95": r["ci95"],
                        "market_price": prices_now[q], **d})
    result["signals"] = signals
    result["params"] = {"mc": mcp, "strategy": sp, "non_price": non_price}

    # Remember the model's answer so the Live tab can compare it to live prices.
    _LAST_MODEL.clear()
    _LAST_MODEL.update({"probs": {q: r["p_yes"] for q, r in result["by_market"].items()},
                        "strategy": sp, "run_at": pd.Timestamp.now().strftime("%H:%M:%S")})
    return jsonify(clean(result))


@app.route("/api/backtest", methods=["POST"])
def run_backtest():
    data = get_data()
    body = request.get_json(silent=True) or {}
    kind = body.get("kind", "calibration")
    mcp, sp, non_price = read_params(body)
    n_paths = int(body.get("bt_paths", 1000))

    key = json.dumps([kind, mcp, sp, non_price, n_paths], sort_keys=True)
    if key not in _BACKTEST_CACHE:
        if kind == "calibration":
            res = backtest.calibration_backtest(data["prices"], mcp, n_paths=n_paths)
        else:
            res = backtest.strategy_backtest(data["prices"], data["event"], data["pm_history"],
                                             mcp, sp, non_price, n_paths=n_paths)
        _BACKTEST_CACHE[key] = clean(res)
    return jsonify(_BACKTEST_CACHE[key])


# ---------------------------------------------------------------------------
# STOCK PAGES  (one investing.com-style page per watchlist stock)
# ---------------------------------------------------------------------------
@app.route("/stock/<ticker>")
def stock_page(ticker):
    return render_template("stock.html", ticker=ticker.upper())


@app.route("/api/stock/<ticker>")
def stock_data(ticker):
    """Price history + RSI, MACD, moving averages and a technical summary."""
    data = get_data()
    t = ticker.upper()
    prices = data["prices"]
    if t not in prices.columns or prices[t].dropna().empty:
        return jsonify({"error": f"{t} is not on the watchlist (see config.py)."}), 404

    c = prices[t].dropna()
    r = lambda s, d=2: [None if pd.isna(v) else round(float(v), d) for v in s]
    m_line, m_sig, m_hist = indicators.macd(c)
    bb_up, bb_lo = indicators.bollinger(c)
    rsi14 = indicators.rsi(c)

    # Is this stock one of the Polymarket trigger stocks? Then show its trigger line.
    trigger = None
    for name, rule in config.PRICE_EVENTS.items():
        if t in rule["tickers"]:
            trigger = {"event": name, "label": rule["label"], "drawdown": rule["drawdown"]}

    # Main Polymarket market on the same dates (for the optional overlay)
    mm = main_market(data)
    pm = data["pm_history"].get(mm["yes_token"])
    pm_on_dates = pm.reindex(c.index, method="ffill").where(c.index >= pm.index[0]) if pm is not None and len(pm) else None

    def ret(days):
        return float(c.iloc[-1] / c.iloc[-days - 1] - 1) if len(c) > days else None

    last_year = c[c.index >= c.index[-1] - pd.Timedelta(days=365)]
    ytd = c[c.index.year == c.index[-1].year]
    stats = {
        "last": float(c.iloc[-1]), "prev": float(c.iloc[-2]), "date": c.index[-1],
        "chg_1d": ret(1), "chg_1w": ret(5), "chg_1m": ret(21), "chg_3m": ret(63),
        "chg_ytd": float(c.iloc[-1] / ytd.iloc[0] - 1), "chg_1y": ret(252),
        "high_52w": float(last_year.max()), "low_52w": float(last_year.min()),
        "ath": float(c.max()), "ath_date": c.idxmax(), "drawdown": float(1 - c.iloc[-1] / c.max()),
        "vol_3m": float(np.log(c).diff().iloc[-63:].std() * np.sqrt(252)),
        "rsi": float(rsi14.iloc[-1]), "rsi_label": indicators.rsi_label(float(rsi14.iloc[-1])),
    }
    return jsonify(clean({
        "ticker": t, "name": config.WATCHLIST.get(t, t), "source": data["source"],
        "stats": stats, "trigger": trigger, "summary": indicators.technical_summary(c),
        "watchlist": list(config.WATCHLIST),
        "dates": [d.strftime("%Y-%m-%d") for d in c.index],
        "close": r(c), "sma20": r(indicators.sma(c, 20)), "sma50": r(indicators.sma(c, 50)),
        "sma200": r(indicators.sma(c, 200)), "bb_upper": r(bb_up), "bb_lower": r(bb_lo),
        "ath_line": r(c.cummax()), "rsi": r(rsi14, 1),
        "macd": r(m_line, 3), "macd_signal": r(m_sig, 3), "macd_hist": r(m_hist, 3),
        "pm_main": {"question": mm["question"], "values": r(pm_on_dates, 4) if pm_on_dates is not None else None},
    }))


# ---------------------------------------------------------------------------
# REAL-TIME (Live tab)
# ---------------------------------------------------------------------------
@app.route("/api/live")
def live_snapshot():
    """Live bid/ask/mid for every open market + the model's live edge."""
    data = get_data()
    demo = data.get("pm_source", data["source"]) == "demo"   # Polymarket real or simulated?
    snap = live.snapshot(data["event"]["markets"], demo=demo)

    probs = _LAST_MODEL.get("probs", {})
    for row in snap["markets"]:
        q = probs.get(row["question"])
        row["model"] = q
        if q is not None and row["mid"] is not None:
            # Edge using the prices you could ACTUALLY trade at right now.
            row["signal"] = strategy.decide(q, row["mid"], _LAST_MODEL.get("strategy"),
                                            best_bid=row["best_bid"], best_ask=row["best_ask"])

    return jsonify(clean({
        **snap, "source": data.get("pm_source", data["source"]), "model_run_at": _LAST_MODEL.get("run_at"),
        "ws_url": None if demo else live.pm.POLYMARKET_WS_URL,   # browser streams from here
    }))


@app.route("/api/live/history")
def live_history():
    """Last 24h of prices so the live chart isn't empty when you open the tab."""
    data = get_data()
    demo = data.get("pm_source", data["source"]) == "demo"
    return jsonify(clean(live.intraday(data["event"]["markets"], demo=demo)))


@app.route("/api/paper_trades", methods=["GET", "POST"])
def paper_trades():
    if request.method == "POST":
        row = request.get_json(silent=True) or {}
        keep = ["market", "side", "model", "market_price", "edge", "bankroll_fraction", "dollars"]
        strategy.log_paper_trade({k: row.get(k) for k in keep})
    return jsonify(strategy.read_paper_trades())


if __name__ == "__main__":
    print("\n  AI Bubble Monitor running ->  http://127.0.0.1:5000\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
