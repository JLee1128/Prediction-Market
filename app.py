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

import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request

import config
from data import pipeline
from model import backtest, monte_carlo as mc, strategy, triggers

app = Flask(__name__)
_DATA = {}            # downloaded data lives here while the server runs
_BACKTEST_CACHE = {}  # backtests are slow-ish, so remember recent results


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def get_data(refresh=False):
    if refresh or not _DATA:
        _DATA.clear()
        _DATA.update(pipeline.load_all(force_refresh=refresh))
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
        "source": data["source"], "warnings": data["warnings"],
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
