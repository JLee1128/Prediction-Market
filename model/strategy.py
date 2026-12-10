"""
strategy.py  -  STEPS 3-5 of the strategy: SIZING, EXECUTION, LOGGING.
======================================================================

  edge  = our probability - price we'd actually pay (incl. slippage & fees)

  * If our probability is HIGHER than the YES price  -> consider buying YES.
  * If our probability is LOWER  than the YES price  -> consider buying NO
    (a NO share costs 1 - YES price and pays $1 if the event does NOT happen).

SIZING with the Kelly formula (for a $1-payout contract bought at price c,
when we believe the win chance is q):
        kelly fraction of bankroll  f* = (q - c) / (1 - c)
Full Kelly is very aggressive, so we bet only a FRACTION of it (default 1/4)
and never more than `max_position` of the bankroll in one market.

EXECUTION here is PAPER ONLY: we write the trade to cache/paper_trades.csv.
This app never sends real orders to Polymarket.
"""

import csv
import os
from datetime import datetime

import config

PAPER_LOG = os.path.join(config.CACHE_DIR, "paper_trades.csv")


def kelly_fraction(q, cost):
    """Full-Kelly share of bankroll for a contract costing `cost` that wins with prob q."""
    if cost >= 1 or cost <= 0:
        return 0.0
    return max(0.0, (q - cost) / (1 - cost))


def decide(q, yes_price, params=None, best_bid=None, best_ask=None):
    """
    q          = model probability of YES (0..1)
    yes_price  = Polymarket YES price (0..1)
    best_bid / best_ask (optional, from the LIVE order book): if given, we use
        the real prices we'd pay - buy YES at the ask, buy NO at (1 - bid) -
        instead of guessing with the midpoint.
    Returns the side to take (or HOLD), the edge and the bet size.
    """
    s = dict(config.STRATEGY_DEFAULTS, **(params or {}))
    extra = s["slippage"] + s["fee_rate"]

    yes_px = best_ask if best_ask is not None else yes_price        # price to buy YES
    no_px = (1 - best_bid) if best_bid is not None else (1 - yes_price)  # price to buy NO
    yes_cost = min(0.999, yes_px + extra)             # what 1 YES share really costs
    no_cost = min(0.999, no_px + extra)               # what 1 NO share really costs
    edge_yes = q - yes_cost
    edge_no = (1 - q) - no_cost

    side, edge, cost, win_prob = "HOLD", max(edge_yes, edge_no), None, None
    if edge_yes >= s["min_edge"]:
        side, edge, cost, win_prob = "BUY YES", edge_yes, yes_cost, q
    elif edge_no >= s["min_edge"]:
        side, edge, cost, win_prob = "BUY NO", edge_no, no_cost, 1 - q

    frac = 0.0
    if side != "HOLD":
        frac = min(s["kelly_fraction"] * kelly_fraction(win_prob, cost), s["max_position"])

    return {"side": side, "edge": round(float(edge), 4), "cost": cost,
            "bankroll_fraction": round(float(frac), 4),
            "dollars": round(float(frac * s["bankroll"]), 2)}


def log_paper_trade(row):
    """Append one paper trade to cache/paper_trades.csv (creates the file if needed)."""
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    new = not os.path.exists(PAPER_LOG)
    row = dict(row, logged_at=datetime.now().isoformat(timespec="seconds"))
    with open(PAPER_LOG, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)
    return row


def read_paper_trades():
    if not os.path.exists(PAPER_LOG):
        return []
    with open(PAPER_LOG) as f:
        return list(csv.DictReader(f))
