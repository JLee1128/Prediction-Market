"""
pipeline.py  -  STEP 1 of the strategy: the DATA PULL.
======================================================

This is the one function the rest of the app calls to get data:

    data = load_all()

It returns a dictionary with:
    data["prices"]     -> table of daily closes for all 30 watchlist stocks
    data["event"]      -> Polymarket event info + each sub-market's details
    data["pm_history"] -> {yes_token: daily YES-price Series}
    data["source"]     -> "live" (real APIs) or "demo" (fake data)
    data["warnings"]   -> list of messages to show in the app

Flow:
    Alpaca  --->  prices  --\
                             >-- cached to ./cache  -->  model + web app
    Polymarket -> prices --/

If the Alpaca keys are missing (or DEMO_MODE=1 in .env) we use the fake data
from demo_data.py so the app still works.
"""

import os
import time
import pickle

import config
from data import alpaca_client, polymarket_client, demo_data

_CACHE_FILE = os.path.join(config.CACHE_DIR, "data_cache.pkl")


def _cache_is_fresh():
    if not os.path.exists(_CACHE_FILE):
        return False
    age_hours = (time.time() - os.path.getmtime(_CACHE_FILE)) / 3600
    return age_hours < config.CACHE_HOURS


def _save_cache(data):
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    with open(_CACHE_FILE, "wb") as f:
        pickle.dump(data, f)


def _load_cache():
    with open(_CACHE_FILE, "rb") as f:
        return pickle.load(f)


def _load_polymarket():
    """REAL Polymarket data (public, no key). Raises if Polymarket can't be reached."""
    warnings = []
    event = polymarket_client.get_event_markets()
    history = {}
    for m in event["markets"]:
        if not m["yes_token"]:
            continue
        try:
            history[m["yes_token"]] = polymarket_client.get_price_history(m["yes_token"])
        except polymarket_client.PolymarketError as err:
            warnings.append(f"No price history for '{m['question']}': {err}")
    return event, history, warnings


def _load_demo_stocks(reason, try_real_polymarket=True):
    """
    Fake STOCK prices, but REAL Polymarket data whenever Polymarket is reachable.
    Polymarket needs no key, so live Polymarket tracking works even before you
    add your Alpaca keys.
    """
    prices = demo_data.demo_prices(list(config.WATCHLIST))
    warnings = [reason]
    if try_real_polymarket:
        try:
            event, history, pm_warn = _load_polymarket()
            return {"prices": prices, "event": event, "pm_history": history,
                    "source": "demo", "pm_source": "live", "warnings": warnings + pm_warn}
        except Exception as err:
            warnings.append(f"Polymarket not reachable ({err}) - Polymarket prices are simulated too.")
    event, history = demo_data.demo_polymarket(prices)
    return {"prices": prices, "event": event, "pm_history": history,
            "source": "demo", "pm_source": "demo", "warnings": warnings}


def _load_live():
    warnings = []
    symbols = list(config.WATCHLIST)

    # --- Alpaca: stock prices ------------------------------------------------
    prices = alpaca_client.get_daily_closes(symbols)
    missing = [s for s in symbols if s not in prices.columns]
    if missing:
        warnings.append(f"Alpaca returned no data for: {', '.join(missing)}")
    for t in config.TRIGGER_TICKERS:
        if t not in prices.columns:
            raise alpaca_client.AlpacaError(f"Need {t} for the trigger rules but got no data.")

    # --- Polymarket: event + price history ------------------------------------
    event, history, pm_warn = _load_polymarket()
    return {"prices": prices, "event": event, "pm_history": history,
            "source": "live", "pm_source": "live", "warnings": warnings + pm_warn}


def load_all(force_refresh=False):
    """Main entry point. Uses the cache when it is recent enough."""
    if config.DEMO_MODE:   # everything fake - for presenting offline
        return _load_demo_stocks("DEMO_MODE=1 in .env - showing synthetic data.",
                                 try_real_polymarket=False)
    if not alpaca_client.keys_present():
        return _load_demo_stocks("No Alpaca keys found in .env - STOCK prices are synthetic DEMO data. "
                                 "Add your keys (see README) for real stock prices.")

    if not force_refresh and _cache_is_fresh():
        return _load_cache()

    try:
        data = _load_live()
        _save_cache(data)
        return data
    except Exception as err:  # network down, bad keys, etc.
        if os.path.exists(_CACHE_FILE):
            data = _load_cache()
            data["warnings"] = data.get("warnings", []) + [f"Live refresh failed ({err}); using cached data."]
            return data
        return _load_demo_stocks(f"Alpaca failed ({err}). STOCK prices are synthetic DEMO data; "
                                 "Polymarket data is still fetched live.")
