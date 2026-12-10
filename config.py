"""
config.py  -  ALL the settings for the app live here.
=====================================================

>>> WHERE DO MY API KEYS GO? <<<
    Not in this file! Put them in a file called `.env` in this same folder.
    Copy `.env.example` to `.env` and fill in the two Alpaca lines.
    This file just READS them from `.env` so your keys never get hard-coded.

Polymarket's public data API needs NO key, so there is nothing to add for it.
"""

import os
from dotenv import load_dotenv

# Load the .env file that sits next to this file (if it exists).
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# ---------------------------------------------------------------------------
# 1) API KEYS  (read from .env  -> see .env.example)
# ---------------------------------------------------------------------------
ALPACA_API_KEY = os.getenv("ALPACA_API_KEY", "").strip()
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "").strip()

# "sip" = all US exchanges (free plan allows SIP history older than 15 min).
# If your account rejects "sip", the app automatically retries with "iex".
ALPACA_DATA_FEED = os.getenv("ALPACA_DATA_FEED", "sip").strip()

# Force demo (fake) data even if keys exist. Handy for testing offline.
#   DEMO_MODE=1  -> always use fake data
#   DEMO_MODE=0  -> use real APIs (falls back to demo if keys are missing)
DEMO_MODE = os.getenv("DEMO_MODE", "0").strip() == "1"

# ---------------------------------------------------------------------------
# 2) API ADDRESSES (you should not need to change these)
# ---------------------------------------------------------------------------
ALPACA_DATA_URL = "https://data.alpaca.markets/v2/stocks/bars"
POLYMARKET_GAMMA_URL = "https://gamma-api.polymarket.com/events"   # market info
POLYMARKET_CLOB_URL = "https://clob.polymarket.com/prices-history"  # price history
POLYMARKET_EVENT_SLUG = "ai-bubble-burst-by"  # from polymarket.com/event/ai-bubble-burst-by

# How far back to pull stock history. Alpaca daily data starts in 2016,
# so "all-time high" in this app really means "highest close since 2016".
HISTORY_START = "2016-01-01"

# Where downloaded data is cached so the app doesn't re-download every click.
CACHE_DIR = os.path.join(BASE_DIR, "cache")
CACHE_HOURS = 6  # re-download after this many hours

# ---------------------------------------------------------------------------
# 3) THE POLYMARKET RULES, TRANSLATED INTO NUMBERS
# ---------------------------------------------------------------------------
# The market resolves YES when at least 3 of these 6 events happen
# inside the SAME 90-day window:
#   E1  NVDA closes >= 50% below its all-time high
#   E2  SOXX closes >= 40% below its all-time high
#   E3  OpenAI or Anthropic declares bankruptcy          (not stock data)
#   E4  OpenAI is acquired                                (not stock data)
#   E5  H100 rental price <= $1.00 for 5 straight days    (not stock data)
#   E6  Any of TSM / ASML / AVGO / ANET / SMCI closes >= 50% below its ATH
#
# E1, E2, E6 can be measured with Alpaca stock prices.
# E3, E4, E5 cannot come from Alpaca or Polymarket, so YOU give the model an
# annual probability for each one (editable in the web app).
PRICE_EVENTS = {
    "E1_NVDA": {"tickers": ["NVDA"], "drawdown": 0.50,
                "label": "NVDA -50% from ATH"},
    "E2_SOXX": {"tickers": ["SOXX"], "drawdown": 0.40,
                "label": "SOXX -40% from ATH"},
    "E6_SUPPLIER": {"tickers": ["TSM", "ASML", "AVGO", "ANET", "SMCI"],
                    "drawdown": 0.50,
                    "label": "TSM/ASML/AVGO/ANET/SMCI -50% from ATH"},
}

# Default ANNUAL probabilities for the 3 non-stock events (0.02 = 2% a year).
# These are assumptions -- change them in the app's Monte Carlo tab.
NON_PRICE_EVENTS = {
    "E3_BANKRUPTCY": {"annual_prob": 0.01, "label": "OpenAI or Anthropic bankruptcy"},
    "E4_OPENAI_ACQUIRED": {"annual_prob": 0.01, "label": "OpenAI acquired"},
    "E5_H100_1USD": {"annual_prob": 0.03, "label": "H100 rental <= $1.00 (5 days)"},
}

EVENTS_NEEDED = 3        # need 3 of the 6 events ...
WINDOW_CALENDAR_DAYS = 90  # ... inside one 90-day window
# 90 calendar days is about 62 trading days (252 trading days / 365 days).
WINDOW_TRADING_DAYS = round(WINDOW_CALENDAR_DAYS * 252 / 365)

# The tickers the trigger rules need (subset of the watchlist below).
TRIGGER_TICKERS = ["NVDA", "SOXX", "TSM", "ASML", "AVGO", "ANET", "SMCI"]

# ---------------------------------------------------------------------------
# 4) THE 30-STOCK AI / TECH WATCHLIST  (edit freely: 20-30 symbols is ideal)
# ---------------------------------------------------------------------------
WATCHLIST = {
    # Chips & chip equipment
    "NVDA": "Nvidia", "AMD": "AMD", "AVGO": "Broadcom", "TSM": "TSMC",
    "ASML": "ASML", "MU": "Micron", "QCOM": "Qualcomm", "INTC": "Intel",
    "ARM": "Arm Holdings", "MRVL": "Marvell", "AMAT": "Applied Materials",
    "LRCX": "Lam Research", "KLAC": "KLA",
    # AI infrastructure / servers / networking
    "SMCI": "Super Micro", "ANET": "Arista Networks", "DELL": "Dell",
    "VRT": "Vertiv", "ORCL": "Oracle",
    # Hyperscalers & big tech
    "MSFT": "Microsoft", "GOOGL": "Alphabet", "AMZN": "Amazon",
    "META": "Meta", "AAPL": "Apple", "TSLA": "Tesla",
    # AI software
    "PLTR": "Palantir", "CRM": "Salesforce", "NOW": "ServiceNow",
    "SNOW": "Snowflake",
    # Benchmarks (ETFs)
    "SOXX": "iShares Semiconductor ETF", "QQQ": "Nasdaq-100 ETF",
}

# ---------------------------------------------------------------------------
# 5) MONTE CARLO + STRATEGY DEFAULTS  (all can be changed in the web app)
# ---------------------------------------------------------------------------
MC_DEFAULTS = {
    "n_paths": 5000,         # how many fake futures to simulate
    "lookback_years": 5,     # how much history the simulator learns from
    "block_size": 10,        # avg length (days) of history chunks we re-use
    "remove_drift": True,    # True = assume no built-in up-trend (more honest)
    "vol_regime": "blend",   # "historical" | "recent" | "blend" volatility
    "seed": 42,              # same seed -> same answer every run
}

STRATEGY_DEFAULTS = {
    "min_edge": 0.05,        # only trade if model and market differ by 5+ cents
    "kelly_fraction": 0.25,  # bet 1/4 of what the Kelly formula says (safer)
    "max_position": 0.10,    # never put more than 10% of bankroll in one market
    "slippage": 0.01,        # assume we pay 1 cent worse than the quoted price
    "fee_rate": 0.00,        # Polymarket fee as a fraction of notional
    "bankroll": 10000.0,     # paper-trading starting money ($)
}
