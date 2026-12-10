"""
polymarket_client.py  -  reads the "AI bubble burst by...?" market.
==================================================================

Polymarket has two FREE, public APIs (no key needed):

  * Gamma API  -> facts about the event: each sub-market (one per deadline
                  date), its current YES price, end date, and token ids.
  * CLOB API   -> the price history of a YES token (one point per day).

A YES price of 0.33 means "the crowd thinks there's a 33% chance".
"""

import json
import requests
import pandas as pd

import config


class PolymarketError(Exception):
    pass


def _as_list(value):
    """Gamma sends some lists as JSON text like '["Yes","No"]'. Fix that."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return []
    return value or []


def get_event_markets(slug=config.POLYMARKET_EVENT_SLUG):
    """
    Returns a list of dicts, one per deadline, e.g.
      {"question": "AI bubble burst by June 30, 2027?", "end_date": Timestamp,
       "yes_price": 0.60, "yes_token": "5493...", "closed": False, ...}
    """
    resp = requests.get(config.POLYMARKET_GAMMA_URL, params={"slug": slug}, timeout=30)
    if resp.status_code != 200:
        raise PolymarketError(f"Gamma HTTP {resp.status_code}: {resp.text[:200]}")
    events = resp.json()
    if not events:
        raise PolymarketError(f"No Polymarket event found for slug '{slug}'.")

    event = events[0]
    markets = []
    for m in event.get("markets", []):
        outcomes = _as_list(m.get("outcomes"))        # ["Yes", "No"]
        prices = [float(p) for p in _as_list(m.get("outcomePrices"))]
        tokens = _as_list(m.get("clobTokenIds"))      # [yes_token, no_token]
        yes_i = outcomes.index("Yes") if "Yes" in outcomes else 0

        markets.append({
            "question": m.get("question"),
            "slug": m.get("slug"),
            "end_date": pd.Timestamp(m.get("endDate")).tz_localize(None)
                        if m.get("endDate") else None,
            "start_date": pd.Timestamp(m.get("startDate")).tz_localize(None)
                          if m.get("startDate") else None,
            "yes_price": prices[yes_i] if prices else None,
            "yes_token": tokens[yes_i] if tokens else None,
            "closed": bool(m.get("closed")),
            "volume": float(m.get("volume") or 0),
        })

    # Sort by deadline so the earliest market comes first.
    markets.sort(key=lambda x: x["end_date"] or pd.Timestamp.max)
    return {"title": event.get("title"), "description": event.get("description", ""),
            "markets": markets}


def get_price_history(yes_token):
    """
    Daily YES-price history for one market.
    Returns a pandas Series: index = date, value = price (0..1).
    """
    params = {"market": yes_token, "interval": "max", "fidelity": 1440}  # 1440 min = 1 day
    resp = requests.get(config.POLYMARKET_CLOB_URL, params=params, timeout=30)
    if resp.status_code != 200:
        raise PolymarketError(f"CLOB HTTP {resp.status_code}: {resp.text[:200]}")

    history = resp.json().get("history", [])   # [{"t": unix_seconds, "p": price}, ...]
    if not history:
        return pd.Series(dtype=float)

    s = pd.Series({pd.to_datetime(pt["t"], unit="s").normalize(): float(pt["p"])
                   for pt in history})
    # If there are several points on one day, keep the last one.
    s = s.groupby(level=0).last().sort_index()
    s.name = "yes_price"
    return s


# ===========================================================================
# REAL-TIME DATA  (used by the "Live" tab)
# ===========================================================================
# Two ways to get live prices, both public / no key:
#   1) WebSocket push  wss://ws-subscriptions-clob.polymarket.com/ws/market
#      -> the BROWSER connects to this directly (see static/live.js).
#   2) REST polling of the order book (below) -> backup if the WebSocket is
#      blocked, and to refresh depth numbers every few seconds.
POLYMARKET_BOOK_URL = "https://clob.polymarket.com/book"
POLYMARKET_LAST_TRADE_URL = "https://clob.polymarket.com/last-trade-price"
POLYMARKET_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


def get_order_book(yes_token, depth_cents=0.05):
    """
    Live order book for a YES token, boiled down to the numbers we need:
      best_bid  = highest price someone will BUY YES at right now
      best_ask  = lowest price someone will SELL YES at right now
      mid       = halfway between them (the "live probability")
      spread    = ask - bid (how much you lose crossing the market)
      bid_depth / ask_depth = $ of orders within 5 cents of the mid
    """
    resp = requests.get(POLYMARKET_BOOK_URL, params={"token_id": yes_token}, timeout=10)
    if resp.status_code != 200:
        raise PolymarketError(f"Book HTTP {resp.status_code}: {resp.text[:200]}")
    book = resp.json()
    bids = [(float(b["price"]), float(b["size"])) for b in book.get("bids", [])]
    asks = [(float(a["price"]), float(a["size"])) for a in book.get("asks", [])]

    # Don't rely on sort order - just take the best prices.
    best_bid = max((p for p, _ in bids), default=None)
    best_ask = min((p for p, _ in asks), default=None)
    if best_bid is not None and best_ask is not None:
        mid = (best_bid + best_ask) / 2
    else:
        mid = best_bid if best_bid is not None else best_ask

    def depth(levels):
        if mid is None:
            return 0.0
        return sum(p * s for p, s in levels if abs(p - mid) <= depth_cents)

    return {
        "best_bid": best_bid, "best_ask": best_ask, "mid": mid,
        "spread": (best_ask - best_bid) if best_bid is not None and best_ask is not None else None,
        "bid_depth": round(depth(bids), 2), "ask_depth": round(depth(asks), 2),
        "book_time": book.get("timestamp"),
    }


def get_last_trade(yes_token):
    """Price and side of the most recent trade (None if unavailable)."""
    try:
        resp = requests.get(POLYMARKET_LAST_TRADE_URL, params={"token_id": yes_token}, timeout=10)
        if resp.status_code != 200:
            return None
        j = resp.json()
        return {"price": float(j["price"]), "side": j.get("side")} if j.get("price") else None
    except (requests.RequestException, ValueError, KeyError):
        return None


def get_intraday_history(yes_token):
    """Last 24 hours of YES prices at 5-minute steps (fills the live chart on open)."""
    params = {"market": yes_token, "interval": "1d", "fidelity": 5}
    resp = requests.get(POLYMARKET_CLOB_URL, params=params, timeout=15)
    if resp.status_code != 200:
        raise PolymarketError(f"CLOB HTTP {resp.status_code}: {resp.text[:200]}")
    return [{"t": int(pt["t"]), "p": float(pt["p"])} for pt in resp.json().get("history", [])]
