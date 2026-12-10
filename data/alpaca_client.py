"""
alpaca_client.py  -  downloads daily stock prices from Alpaca.
=============================================================

What it does, in plain words:
  1. Sends your Alpaca keys (from .env) in the request headers.
  2. Asks for one bar (open/high/low/close/volume) per trading day per stock.
  3. Alpaca returns data in "pages"; we keep asking for the next page
     until there are none left.
  4. Returns a table: one row per date, one column per ticker (closing price).

Docs: https://docs.alpaca.markets/reference/stockbars
"""

import requests
import pandas as pd

import config


class AlpacaError(Exception):
    """Raised when Alpaca says no (bad keys, wrong plan, network down...)."""


def _headers():
    # Alpaca reads your keys from these two headers.
    return {
        "APCA-API-KEY-ID": config.ALPACA_API_KEY,
        "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
    }


def keys_present():
    """True if both Alpaca keys are filled in inside .env"""
    return bool(config.ALPACA_API_KEY and config.ALPACA_SECRET_KEY)


def _download(symbols, start, end, feed):
    """Download all pages of daily bars for a list of symbols."""
    params = {
        "symbols": ",".join(symbols),
        "timeframe": "1Day",
        "start": start,
        "adjustment": "all",   # adjust for splits + dividends so ATHs are fair
        "feed": feed,
        "limit": 10000,        # max rows per page
        "sort": "asc",
    }
    if end:
        params["end"] = end

    rows = []
    page_token = None
    while True:
        if page_token:
            params["page_token"] = page_token
        resp = requests.get(config.ALPACA_DATA_URL, headers=_headers(),
                            params=params, timeout=30)
        if resp.status_code != 200:
            raise AlpacaError(f"Alpaca HTTP {resp.status_code}: {resp.text[:300]}")

        payload = resp.json()
        # payload["bars"] looks like {"NVDA": [{"t": "...", "c": 123.4, ...}, ...]}
        for symbol, bars in (payload.get("bars") or {}).items():
            for bar in bars:
                rows.append({"date": bar["t"][:10], "symbol": symbol, "close": bar["c"]})

        page_token = payload.get("next_page_token")
        if not page_token:   # no more pages -> we're done
            break
    return rows


def get_daily_closes(symbols, start=config.HISTORY_START, end=None):
    """
    Returns a pandas DataFrame of closing prices:
        index   = trading dates
        columns = ticker symbols
    """
    if not keys_present():
        raise AlpacaError("Alpaca keys missing - add them to the .env file.")

    try:
        rows = _download(symbols, start, end, config.ALPACA_DATA_FEED)
    except AlpacaError as err:
        # Free accounts sometimes can't use the "sip" feed -> try "iex".
        if config.ALPACA_DATA_FEED != "iex" and ("403" in str(err) or "subscription" in str(err)):
            rows = _download(symbols, start, end, "iex")
        else:
            raise

    if not rows:
        raise AlpacaError("Alpaca returned no data. Check the symbols and dates.")

    df = pd.DataFrame(rows)
    # Turn the long list into a wide table: rows=dates, columns=tickers.
    wide = df.pivot_table(index="date", columns="symbol", values="close")
    wide.index = pd.to_datetime(wide.index)
    return wide.sort_index()
