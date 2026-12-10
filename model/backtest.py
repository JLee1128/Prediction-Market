"""
backtest.py  -  ACCURACY TESTING: is the Monte Carlo any good?
==============================================================

Two honest tests (both "walk-forward": at every test date the model only
sees data that existed ON that date - no peeking at the future).

TEST 1 - CALIBRATION on 10 years of stock history
  Every month we ask the Monte Carlo: "what's the chance each price trigger
  (NVDA -50%, SOXX -40%, supplier -50%) happens in the next 6 months?" and
  "what's the chance ALL THREE happen inside one 90-day window?"
  Then we look at what actually happened and score it with the BRIER SCORE:
        Brier = average of (forecast - outcome)^2      (0 = perfect, lower = better)
  We compare against a "climatology" forecast that always says the base
  rate. Brier Skill Score (BSS) > 0 means the model beats that baseline.
  We also bucket forecasts (0-10%, 10-20%, ...) and check that, e.g., things
  forecast at 30% really happened about 30% of the time (calibration chart).

TEST 2 - STRATEGY vs the real Polymarket prices
  Every week since the market opened we compute the model probability,
  compare it to the Polymarket YES price, and paper-trade the edge with
  fractional Kelly sizing, slippage and fees. We report return, hit rate,
  max drawdown, and model-vs-market Brier on markets that have resolved.

Caveat: forecasts made one month apart overlap (6-month windows), so the
test dates are NOT independent - treat the scores as indicative, not gospel.
"""

import numpy as np
import pandas as pd

import config
from model import monte_carlo as mc
from model.strategy import decide
from model.triggers import event_flags, events_in_window


# ---------------------------------------------------------------------------
# TEST 1: calibration / Brier score on stock history
# ---------------------------------------------------------------------------
def calibration_backtest(prices, mc_params, horizon=126, step=21, n_paths=1000):
    p = prices[config.TRIGGER_TICKERS].ffill()
    flags = event_flags(p)
    counts = events_in_window(flags)            # price-only "events in window"
    dates = p.index
    start = max(int(mc_params["lookback_years"] * 252), 504)
    rows = []

    for o in range(start, len(dates) - horizon, step):
        as_of = dates[o]
        inputs = mc.prepare_inputs(p, as_of=as_of,
                                   lookback_years=mc_params["lookback_years"],
                                   remove_drift=mc_params["remove_drift"],
                                   vol_regime=mc_params["vol_regime"])
        # non-stock events set to 0 -> we're testing ONLY what the stock data can tell us
        sim = mc.simulate(inputs, {"h": horizon},
                          non_price_annual={k: 0.0 for k in config.NON_PRICE_EVENTS},
                          n_paths=n_paths, block_size=mc_params["block_size"],
                          seed=mc_params["seed"] + o, keep_fan=False)
        res = sim["by_market"]["h"]
        future = slice(o + 1, o + 1 + horizon)

        for name in mc.PRICE_EVENT_NAMES:
            rows.append({"date": as_of, "target": name,
                         "forecast": res["event_probs"][name],
                         "outcome": int(flags[name].iloc[future].any())})
        rows.append({"date": as_of, "target": "ALL_3_PRICE_EVENTS",
                     "forecast": res["p_yes"],
                     "outcome": int((counts.iloc[future] >= config.EVENTS_NEEDED).any())})

    df = pd.DataFrame(rows)
    if df.empty:
        return {"error": "Not enough history for a calibration backtest."}

    summary = []
    for target, g in df.groupby("target", sort=False):
        brier = float(((g.forecast - g.outcome) ** 2).mean())
        base = float(g.outcome.mean())
        brier_clim = float(((base - g.outcome) ** 2).mean())
        summary.append({
            "target": target, "n": int(len(g)), "base_rate": round(base, 3),
            "avg_forecast": round(float(g.forecast.mean()), 3),
            "brier": round(brier, 4), "brier_climatology": round(brier_clim, 4),
            "skill_score": None if brier_clim == 0 else round(1 - brier / brier_clim, 3),
        })

    # calibration buckets: 0-10%, 10-20%, ... 90-100%
    df["bucket"] = np.minimum((df.forecast * 10).astype(int), 9)
    calib = [{"bucket": f"{b*10}-{b*10+10}%", "avg_forecast": round(float(g.forecast.mean()), 3),
              "observed": round(float(g.outcome.mean()), 3), "n": int(len(g))}
             for b, g in df.groupby("bucket")]

    series = {t: {"dates": [d.strftime("%Y-%m-%d") for d in g.date],
                  "forecast": g.forecast.round(4).tolist(), "outcome": g.outcome.tolist()}
              for t, g in df.groupby("target", sort=False)}

    return {"summary": summary, "calibration": calib, "series": series,
            "overall_brier": round(float(((df.forecast - df.outcome) ** 2).mean()), 4),
            "horizon_days": horizon, "n_origins": int(df.date.nunique())}


# ---------------------------------------------------------------------------
# TEST 2: paper-trading the model against real Polymarket prices
# ---------------------------------------------------------------------------
def strategy_backtest(prices, event, pm_history, mc_params, strat_params,
                      non_price_annual, step=5, n_paths=1000):
    s = dict(config.STRATEGY_DEFAULTS, **(strat_params or {}))
    trade_days = prices.index

    # Daily YES price of every market, lined up with stock trading days.
    markets = []
    for m in event["markets"]:
        h = pm_history.get(m["yes_token"])
        if h is None or len(h) < 5:
            continue
        aligned = h.reindex(trade_days, method="ffill")
        aligned = aligned[(aligned.index >= h.index[0]) & (aligned.index <= h.index[-1])]
        deadline = mc.deadline_of(m["end_date"])
        outcome = None
        if m["closed"]:
            outcome = 1 if h.iloc[-1] > 0.5 else 0      # resolved: final price is ~0 or ~1
        markets.append({"q": m["question"], "px": aligned, "deadline": deadline,
                        "outcome": outcome})
    if not markets:
        return {"error": "No Polymarket price history available."}

    first = min(mk["px"].index[0] for mk in markets)
    test_dates = [d for d in trade_days if d >= first][::step]

    # ---- walk forward: compute model probability at each test date ----------
    signals = []
    for i, t in enumerate(test_dates):
        open_m = [mk for mk in markets if mk["deadline"] > t and t in mk["px"].index]
        if not open_m:
            continue
        horizons = {mk["q"]: mc.trading_days_until(t, mk["deadline"]) for mk in open_m}
        inputs = mc.prepare_inputs(prices, as_of=t,
                                   lookback_years=mc_params["lookback_years"],
                                   remove_drift=mc_params["remove_drift"],
                                   vol_regime=mc_params["vol_regime"])
        sim = mc.simulate(inputs, horizons, non_price_annual, n_paths=n_paths,
                          block_size=mc_params["block_size"],
                          seed=mc_params["seed"] + i, keep_fan=False)
        for mk in open_m:
            signals.append({"date": t, "market": mk["q"],
                            "model": sim["by_market"][mk["q"]]["p_yes"],
                            "market_price": float(mk["px"].loc[t])})
    sig = pd.DataFrame(signals)

    # ---- paper-trade: enter at each test date, exit at the next one ----------
    equity = s["bankroll"]
    curve, trades = [], []
    by_market = {mk["q"]: mk for mk in markets}
    for t, g in sig.groupby("date"):
        start_equity = equity
        nxt_idx = test_dates.index(t) + 1
        t_next = test_dates[nxt_idx] if nxt_idx < len(test_dates) else None
        for _, r in g.iterrows():
            mk = by_market[r.market]
            d = decide(r.model, r.market_price, s)
            if d["side"] == "HOLD" or d["bankroll_fraction"] <= 0:
                continue
            stake = d["bankroll_fraction"] * start_equity
            shares = stake / d["cost"]

            # Exit value of one share: settle if the market ended, else sell.
            if t_next is None or t_next >= mk["deadline"] or t_next > mk["px"].index[-1]:
                if mk["outcome"] is not None:
                    yes_final = float(mk["outcome"])
                    exit_px = yes_final if d["side"] == "BUY YES" else 1 - yes_final
                else:  # still open at end of data: sell at last price
                    last = float(mk["px"].iloc[-1])
                    exit_px = (last if d["side"] == "BUY YES" else 1 - last) - s["slippage"]
            else:
                yes_next = float(mk["px"].loc[t_next])
                exit_px = (yes_next if d["side"] == "BUY YES" else 1 - yes_next) - s["slippage"]
            exit_px = max(0.0, exit_px)
            pnl = shares * exit_px * (1 - s["fee_rate"]) - stake
            equity += pnl
            trades.append({"date": t.strftime("%Y-%m-%d"), "market": r.market, "side": d["side"],
                           "model": round(r.model, 3), "price": round(r.market_price, 3),
                           "edge": d["edge"], "stake": round(stake, 2), "pnl": round(pnl, 2)})
        curve.append({"date": t.strftime("%Y-%m-%d"), "equity": round(equity, 2)})

    eq = pd.Series([c["equity"] for c in curve]) if curve else pd.Series([s["bankroll"]])
    max_dd = float((1 - eq / eq.cummax()).max())
    wins = sum(1 for tr in trades if tr["pnl"] > 0)

    # ---- Brier: model vs market on markets that already resolved -------------
    brier_rows = []
    for mk in markets:
        if mk["outcome"] is None:
            continue
        g = sig[sig.market == mk["q"]]
        if g.empty:
            continue
        brier_rows.append({
            "market": mk["q"], "outcome": "YES" if mk["outcome"] else "NO", "n": int(len(g)),
            "brier_model": round(float(((g.model - mk["outcome"]) ** 2).mean()), 4),
            "brier_market": round(float(((g.market_price - mk["outcome"]) ** 2).mean()), 4),
        })

    series = {m: {"dates": [d.strftime("%Y-%m-%d") for d in g.date],
                  "model": g.model.round(4).tolist(), "market": g.market_price.round(4).tolist()}
              for m, g in sig.groupby("market", sort=False)}

    return {
        "equity_curve": curve, "trades": trades[-200:], "series": series,
        "brier_resolved": brier_rows,
        "stats": {"start_bankroll": s["bankroll"], "end_equity": round(equity, 2),
                  "total_return": round(equity / s["bankroll"] - 1, 4),
                  "n_trades": len(trades),
                  "hit_rate": round(wins / len(trades), 3) if trades else None,
                  "max_drawdown": round(max_dd, 4),
                  "avg_edge": round(float(np.mean([t["edge"] for t in trades])), 4) if trades else None},
    }
