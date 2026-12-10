"""
demo_data.py  -  FAKE data so the app runs with no API keys / no internet.
==========================================================================

!!!  Everything in this file is SYNTHETIC. It is NOT real market data.  !!!

It exists so you can click around the app, test the Monte Carlo and the
backtest, and make sure everything works BEFORE adding your Alpaca keys.
The app shows a big "DEMO DATA" banner whenever this file is being used.

How the fake prices are made:
  * One "tech market" factor + one extra "semiconductor" factor drive all
    stocks (so they move together, like real tech stocks do).
  * We bake in a few sell-offs at historically sensible times (late 2018,
    COVID 2020, the 2022 bear market, a 2026 chip sell-off) so the trigger
    rules and the backtest have something to detect.
"""

import numpy as np
import pandas as pd

import config

# (start, end, tech-factor total move, extra semi move, volatility multiplier)
_REGIMES = [
    ("2016-01-04", "2018-09-28", 0.55, 0.45, 0.9),
    ("2018-10-01", "2018-12-24", -0.15, -0.20, 1.8),
    ("2018-12-26", "2020-02-19", 0.45, 0.35, 1.0),
    ("2020-02-20", "2020-03-23", -0.32, -0.10, 3.2),
    ("2020-03-24", "2021-11-22", 0.85, 0.45, 1.1),
    ("2021-11-23", "2022-10-13", -0.30, -0.25, 1.7),
    ("2022-10-14", "2024-07-10", 0.75, 0.90, 1.1),
    ("2024-07-11", "2026-06-15", 0.25, 0.25, 1.2),
    ("2026-06-16", "2099-12-31", -0.08, -0.17, 1.9),
]

# (beta to tech factor, beta to semi factor, own daily noise, first trading day)
_PROFILE = {
    "NVDA": (1.5, 1.4, 0.020, None), "AMD": (1.5, 1.3, 0.022, None),
    "AVGO": (1.1, 1.0, 0.015, None), "TSM": (1.0, 1.0, 0.014, None),
    "ASML": (1.1, 1.1, 0.015, None), "MU": (1.3, 1.4, 0.020, None),
    "QCOM": (1.0, 0.8, 0.015, None), "INTC": (0.9, 0.8, 0.017, None),
    "ARM": (1.6, 1.3, 0.028, "2023-09-14"), "MRVL": (1.4, 1.2, 0.022, None),
    "AMAT": (1.2, 1.2, 0.016, None), "LRCX": (1.2, 1.3, 0.017, None),
    "KLAC": (1.1, 1.2, 0.015, None), "SMCI": (1.8, 1.5, 0.035, None),
    "ANET": (1.3, 0.9, 0.019, None), "DELL": (1.1, 0.6, 0.017, "2018-12-28"),
    "VRT": (1.4, 0.9, 0.024, "2020-02-07"), "ORCL": (0.9, 0.3, 0.013, None),
    "MSFT": (0.9, 0.1, 0.010, None), "GOOGL": (0.95, 0.1, 0.012, None),
    "AMZN": (1.0, 0.1, 0.013, None), "META": (1.2, 0.1, 0.017, None),
    "AAPL": (0.9, 0.2, 0.011, None), "TSLA": (1.5, 0.2, 0.030, None),
    "PLTR": (1.7, 0.2, 0.032, "2020-09-30"), "CRM": (1.0, 0.0, 0.015, None),
    "NOW": (1.1, 0.0, 0.015, None), "SNOW": (1.3, 0.0, 0.026, "2020-09-16"),
    "SOXX": (1.1, 1.0, 0.004, None), "QQQ": (1.0, 0.15, 0.003, None),
}


def demo_prices(symbols, start=config.HISTORY_START, end=None, seed=7):
    """Fake daily closes with the same shape as alpaca_client.get_daily_closes."""
    rng = np.random.default_rng(seed)
    end = end or pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
    dates = pd.bdate_range(start, end)
    n = len(dates)

    tech = rng.standard_normal(n) * 0.011
    semi = rng.standard_normal(n) * 0.008
    for r_start, r_end, tech_move, semi_move, vol_mult in _REGIMES:
        mask = (dates >= r_start) & (dates <= r_end)
        k = mask.sum()
        if k == 0:
            continue
        # remove the random drift inside each regime so the regime's total
        # move is exactly what the table above says
        tech[mask] = (tech[mask] - tech[mask].mean()) * vol_mult + np.log1p(tech_move) / k
        semi[mask] = (semi[mask] - semi[mask].mean()) * vol_mult + np.log1p(semi_move) / k
    regime_id = np.zeros(n, dtype=int)
    for i, (r_start, r_end, *_rest) in enumerate(_REGIMES):
        regime_id[(dates >= r_start) & (dates <= r_end)] = i

    out = {}
    for sym in symbols:
        b_t, b_s, noise, first_day = _PROFILE.get(sym, (1.0, 0.3, 0.018, None))
        own = rng.standard_normal(n) * noise
        for i in np.unique(regime_id):      # same trick for each stock's own noise
            own[regime_id == i] -= own[regime_id == i].mean()
        log_ret = b_t * tech + b_s * semi + own
        # add back the "volatility drag" so noisy stocks don't drift to zero
        log_ret += 0.5 * np.var(log_ret)
        prices = 20 + 180 * rng.random()
        series = pd.Series(prices * np.exp(np.cumsum(log_ret)), index=dates)
        if first_day:
            series[series.index < first_day] = np.nan
        out[sym] = series.round(2)
    return pd.DataFrame(out)


# The 4 real sub-markets of the event (dates copied from Polymarket).
_DEMO_MARKETS = [
    ("AI Industry Downturn by December 31, 2025?", "2026-01-01", True),
    ("AI Industry Downturn by March 31, 2026?", "2026-04-01", True),
    ("AI bubble burst in 2026?", "2027-01-01", False),
    ("AI bubble burst by June 30, 2027?", "2027-07-01", False),
]


def demo_polymarket(prices, seed=11):
    """Fake Polymarket prices that react to fake chip-stock drawdowns."""
    rng = np.random.default_rng(seed)
    today = prices.index[-1]
    soxx_dd = 1 - prices["SOXX"] / prices["SOXX"].cummax()   # 0.30 = 30% below ATH
    nvda_dd = 1 - prices["NVDA"] / prices["NVDA"].cummax()

    markets, histories = [], {}
    for i, (question, end, closed) in enumerate(_DEMO_MARKETS):
        end = pd.Timestamp(end)
        days = pd.bdate_range("2025-11-20", min(end, today))
        days_left = np.asarray((end - days).days, dtype=float)
        months_left = np.maximum(days_left / 30.0, 0.01)
        x = (-5.0 + 7.0 * soxx_dd.reindex(days, method="ffill").values
             + 5.0 * nvda_dd.reindex(days, method="ffill").values
             + 0.6 * np.log(months_left))
        noise = np.cumsum(rng.standard_normal(len(days)) * 0.08)
        p = np.asarray(1 / (1 + np.exp(-(x + noise * 0.5))), dtype=float)
        if closed:   # these really did resolve NO
            p = p * np.clip(days_left / 30.0, 0, 1)
            p[-1] = 0.0
        p = np.clip(p, 0.001, 0.999 if not closed else 1)
        token = f"demo-token-{i}"
        histories[token] = pd.Series(np.round(p, 4), index=days, name="yes_price")
        markets.append({"question": question, "slug": f"demo-{i}", "end_date": end,
                        "start_date": pd.Timestamp("2025-11-19"),
                        "yes_price": float(histories[token].iloc[-1]), "yes_token": token,
                        "closed": closed, "volume": 0.0})
    return {"title": "AI bubble burst by...? (DEMO)", "description": "", "markets": markets}, histories
