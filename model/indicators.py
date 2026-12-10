"""
indicators.py  -  technical indicators for the stock pages (like investing.com).
===============================================================================

All of these only use daily CLOSING prices from Alpaca.

RSI (Relative Strength Index, 14 days)
    Measures how strong recent up-days are compared with down-days, 0-100.
      above 70  -> "overbought" (rose fast, may pull back)
      below 30  -> "oversold"   (fell fast, may bounce)
    Formula (Wilder's original):
      avg_gain = smoothed average of up-moves over 14 days
      avg_loss = smoothed average of down-moves over 14 days
      RSI = 100 - 100 / (1 + avg_gain / avg_loss)

SMA  (Simple Moving Average)      = average close of the last N days
EMA  (Exponential Moving Average) = average that weights recent days more
MACD = EMA(12) - EMA(26); its "signal" line = EMA(9) of MACD.
       MACD above its signal = upward momentum.
Bollinger Bands = SMA(20) +/- 2 standard deviations (a "normal range").
"""

import numpy as np
import pandas as pd


def rsi(close, period=14):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    # Wilder's smoothing is an exponential average with alpha = 1 / period.
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(avg_loss != 0, 100.0)   # no down-days at all -> RSI 100


def sma(close, n):
    return close.rolling(n, min_periods=n).mean()


def ema(close, n):
    return close.ewm(span=n, adjust=False, min_periods=n).mean()


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def bollinger(close, n=20, k=2.0):
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std()
    return mid + k * sd, mid - k * sd


def rsi_label(value):
    if value is None or np.isnan(value):
        return "–"
    if value >= 70:
        return "Overbought"
    if value <= 30:
        return "Oversold"
    return "Neutral"


def technical_summary(close):
    """
    An investing.com-style "Technical Summary": each indicator votes
    Buy / Sell / Neutral on the LATEST day, then we add up the votes.
    """
    c = close.dropna()
    last = float(c.iloc[-1])
    r = float(rsi(c).iloc[-1])
    m_line, m_sig, _ = macd(c)
    upper, lower = bollinger(c)
    rows = []

    def vote(name, value, action, note):
        rows.append({"name": name, "value": value, "action": action, "note": note})

    vote("RSI (14)", round(r, 2), "Buy" if r <= 30 else "Sell" if r >= 70 else "Neutral",
         "oversold" if r <= 30 else "overbought" if r >= 70 else "between 30 and 70")
    if not np.isnan(m_line.iloc[-1]):
        above = m_line.iloc[-1] > m_sig.iloc[-1]
        vote("MACD (12,26)", round(float(m_line.iloc[-1]), 3), "Buy" if above else "Sell",
             "MACD above signal" if above else "MACD below signal")
    for n in (20, 50, 100, 200):
        ma = sma(c, n).iloc[-1]
        if not np.isnan(ma):
            vote(f"SMA ({n})", round(float(ma), 2), "Buy" if last > ma else "Sell",
                 "price above average" if last > ma else "price below average")
    if not np.isnan(upper.iloc[-1]):
        a = "Sell" if last > upper.iloc[-1] else "Buy" if last < lower.iloc[-1] else "Neutral"
        vote("Bollinger (20,2)", f"{lower.iloc[-1]:.2f}–{upper.iloc[-1]:.2f}", a,
             "above upper band" if a == "Sell" else "below lower band" if a == "Buy" else "inside the bands")

    buys = sum(r["action"] == "Buy" for r in rows)
    sells = sum(r["action"] == "Sell" for r in rows)
    score = (buys - sells) / max(len(rows), 1)          # -1 (all sell) .. +1 (all buy)
    overall = ("Strong Buy" if score >= 0.5 else "Buy" if score > 0.1 else
               "Strong Sell" if score <= -0.5 else "Sell" if score < -0.1 else "Neutral")
    return {"overall": overall, "score": round(score, 3), "buys": buys, "sells": sells,
            "neutral": len(rows) - buys - sells, "rows": rows}
