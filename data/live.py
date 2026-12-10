"""
live.py  -  REAL-TIME Polymarket tracking (powers the "Live" tab).
==================================================================

What happens when the Live tab is open:

  browser ──WebSocket──► Polymarket  (instant price pushes, see static/live.js)
     │
     └──every few seconds──► /api/live (app.py) ──► this file ──► Polymarket
                                                     order book REST API

This file:
  * snapshot()       -> current bid / ask / mid / spread / depth / last trade
                        for every open sub-market
  * intraday()       -> last 24h of prices to draw the chart when you open the tab
  * every snapshot is appended to cache/live_ticks.csv so you keep a record

In DEMO mode (no keys / DEMO_MODE=1) prices are simulated so the tab still
moves - they are NOT real.
"""

import csv
import os
import time

import numpy as np

import config
from data import polymarket_client as pm

TICK_LOG = os.path.join(config.CACHE_DIR, "live_ticks.csv")
_demo_state = {}           # demo mode: current fake price per token
_rng = np.random.default_rng()


def _demo_quote(token, start_price):
    """A small random walk so the demo looks alive. NOT real data."""
    p = _demo_state.get(token, start_price or 0.5)
    p = float(np.clip(p + _rng.normal(0, 0.004), 0.01, 0.99))
    _demo_state[token] = p
    half = 0.005 + abs(_rng.normal(0, 0.003))
    return {"best_bid": round(p - half, 3), "best_ask": round(p + half, 3), "mid": round(p, 4),
            "spread": round(2 * half, 3), "bid_depth": round(float(_rng.uniform(2e3, 2e4)), 2),
            "ask_depth": round(float(_rng.uniform(2e3, 2e4)), 2), "book_time": None,
            "last_trade": {"price": round(p + _rng.choice([-half, half]), 3),
                           "side": str(_rng.choice(["BUY", "SELL"]))}}


def snapshot(markets, demo=False):
    """
    One live reading for each OPEN market.
    markets: list of market dicts from pipeline (question, yes_token, closed, ...)
    """
    now = time.time()
    rows, errors = [], []
    for m in markets:
        if m["closed"] or not m.get("yes_token"):
            continue
        try:
            if demo:
                q = _demo_quote(m["yes_token"], m.get("yes_price"))
            else:
                q = pm.get_order_book(m["yes_token"])
                q["last_trade"] = pm.get_last_trade(m["yes_token"])
        except Exception as err:   # one bad market shouldn't break the others
            errors.append(f"{m['question']}: {err}")
            continue
        rows.append({"question": m["question"], "token": m["yes_token"], "ts": now, **q})

    _log(rows)
    return {"ts": now, "markets": rows, "errors": errors}


def intraday(markets, demo=False):
    """{token: [{t, p}, ...]} for the last 24 hours (demo: simulated)."""
    out = {}
    for m in markets:
        if m["closed"] or not m.get("yes_token"):
            continue
        tok = m["yes_token"]
        if demo:
            n = 288                                     # 24h of 5-minute points
            end = m.get("yes_price") or 0.5
            walk = np.cumsum(_rng.normal(0, 0.004, n))
            prices = np.clip(end + walk - walk[-1], 0.01, 0.99)
            t0 = int(time.time()) - n * 300
            out[tok] = [{"t": t0 + i * 300, "p": round(float(p), 4)} for i, p in enumerate(prices)]
            _demo_state[tok] = float(prices[-1])
        else:
            try:
                out[tok] = pm.get_intraday_history(tok)
            except Exception:
                out[tok] = []
    return out


def _log(rows):
    """Append live readings to cache/live_ticks.csv (one line per market per poll)."""
    if not rows:
        return
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    new = not os.path.exists(TICK_LOG)
    with open(TICK_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time_utc", "market", "best_bid", "best_ask", "mid", "spread", "last_trade"])
        for r in rows:
            lt = r.get("last_trade") or {}
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r["ts"])), r["question"],
                        r["best_bid"], r["best_ask"], r["mid"], r["spread"], lt.get("price")])
