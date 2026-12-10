"""
triggers.py  -  the Polymarket rules turned into code.
=====================================================

Key idea: "X closes 50% below its all-time high (ATH)" means
        today's close <= (1 - 0.50) * highest close so far
We call  1 - close / ATH  the DRAWDOWN. A drawdown of 0.50 = 50% below ATH.

This file answers, for REAL history:
  * Which price events (E1, E2, E6) were "on" each day?
  * How close is each trigger stock to its threshold right now?
"""

import numpy as np
import pandas as pd

import config
from model.indicators import rsi, rsi_label, technical_summary


def drawdowns(prices):
    """Drawdown from all-time high for every stock, every day (0 = at ATH)."""
    return 1 - prices / prices.cummax()


def event_flags(prices):
    """
    True/False table: was each PRICE event satisfied on each day?
        columns: E1_NVDA, E2_SOXX, E6_SUPPLIER
    E6 is True if ANY of the 5 supplier stocks is 50% below its ATH.
    """
    dd = drawdowns(prices)
    flags = {}
    for name, rule in config.PRICE_EVENTS.items():
        cols = [t for t in rule["tickers"] if t in dd.columns]
        flags[name] = (dd[cols] >= rule["drawdown"]).any(axis=1)
    return pd.DataFrame(flags)


def events_in_window(flags, window=config.WINDOW_TRADING_DAYS):
    """
    For each day: how many DIFFERENT events happened at least once in the
    last `window` trading days? (This is the "3 of 6 in 90 days" counter.)
    """
    return flags.astype(int).rolling(window, min_periods=1).max().sum(axis=1)


def trigger_status(prices):
    """One row per trigger stock: price, ATH, drawdown and distance to trigger."""
    rows = []
    for event, rule in config.PRICE_EVENTS.items():
        for t in rule["tickers"]:
            if t not in prices.columns:
                continue
            s = prices[t].dropna()
            ath = s.max()
            last = s.iloc[-1]
            dd = 1 - last / ath
            trigger_price = (1 - rule["drawdown"]) * ath
            rows.append({
                "event": event, "label": rule["label"], "ticker": t,
                "last": round(float(last), 2), "ath": round(float(ath), 2),
                "ath_date": s.idxmax().strftime("%Y-%m-%d"),
                "drawdown": round(float(dd), 4), "threshold": rule["drawdown"],
                "trigger_price": round(float(trigger_price), 2),
                # how much MORE it has to fall from here to hit the trigger
                "further_drop_needed": round(float(max(0.0, 1 - trigger_price / last)), 4),
                "triggered": bool(dd >= rule["drawdown"]),
            })
    return rows


def watchlist_table(prices, pm_series=None):
    """Summary row for every stock on the 30-name watchlist."""
    rows = []
    rets = np.log(prices).diff()
    pm_change = None
    if pm_series is not None and len(pm_series) > 5:
        # line Polymarket's (7-days-a-week) prices up with stock trading days
        on_trading_days = pm_series.reindex(prices.index, method="ffill")
        on_trading_days = on_trading_days[on_trading_days.index >= pm_series.index[0]]
        pm_change = on_trading_days.diff()
    for t, name in config.WATCHLIST.items():
        if t not in prices.columns:
            continue
        s = prices[t].dropna()
        if len(s) < 30:
            continue
        r = rets[t].dropna()
        row = {
            "ticker": t, "name": name, "last": round(float(s.iloc[-1]), 2),
            "chg_1d": round(float(s.iloc[-1] / s.iloc[-2] - 1), 4),
            "ret_1m": round(float(s.iloc[-1] / s.iloc[-22] - 1), 4),
            "ret_ytd": round(float(s.iloc[-1] / s[s.index.year == s.index[-1].year].iloc[0] - 1), 4),
            "drawdown": round(float(1 - s.iloc[-1] / s.max()), 4),
            "vol_3m": round(float(r.iloc[-63:].std() * np.sqrt(252)), 4),
            "corr_pm": None,
        }
        # RSI(14) + the overall investing.com-style signal for the table
        r14 = float(rsi(s).iloc[-1])
        row["rsi"] = round(r14, 1)
        row["rsi_label"] = rsi_label(r14)
        row["technical"] = technical_summary(s)["overall"]
        # last 60 closes for the little sparkline in the table
        row["spark"] = [round(float(v), 2) for v in s.iloc[-60:]]
        # Correlation between the stock's daily move and the daily change in
        # the Polymarket YES price. Negative = stock falls when "burst" odds rise.
        if pm_change is not None:
            joined = pd.concat([r, pm_change], axis=1, join="inner").dropna()
            if len(joined) > 20:
                row["corr_pm"] = round(float(joined.corr().iloc[0, 1]), 3)
        rows.append(row)
    return rows
