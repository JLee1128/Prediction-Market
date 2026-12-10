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
