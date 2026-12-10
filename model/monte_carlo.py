"""
monte_carlo.py  -  STEP 2 of the strategy: the SIGNAL (our own probability).
============================================================================

THE BIG IDEA (plain English)
----------------------------
We can't know the future, but we can imagine thousands of possible futures
and count how often the Polymarket market would resolve YES.

  1. Take the last few years of REAL daily returns for the 7 trigger stocks
     (NVDA, SOXX, TSM, ASML, AVGO, ANET, SMCI).
  2. Build a fake future by gluing together random CHUNKS of those real days
     ("block bootstrap"). Using whole days keeps the stocks moving together
     like they really do; using chunks keeps calm/volatile streaks together.
  3. Walk each fake future forward day by day, tracking each stock's
     all-time high, and check the trigger rules every day.
  4. Randomly decide whether the 3 non-stock events (bankruptcy, OpenAI
     acquired, cheap H100s) happen, using the probabilities you choose.
  5. A path is a "YES" if, on some day before the deadline, at least 3
     different events happened inside the same ~90-day window.
  6.  P(YES) = (# YES paths) / (# paths).   That is our model probability.

Accuracy of the estimate itself: with N paths the standard error is
    sqrt(p * (1 - p) / N)      (e.g. p=0.30, N=5000  ->  +/- 0.65%)
The app also shows a convergence chart so you can SEE it settle down.
"""

import numpy as np
import pandas as pd

import config
from model.triggers import event_flags

PRICE_EVENT_NAMES = list(config.PRICE_EVENTS)          # E1, E2, E6
ALL_EVENT_NAMES = PRICE_EVENT_NAMES + list(config.NON_PRICE_EVENTS)


def deadline_of(end_date):
    """Polymarket end dates are midnight-ish UTC; the rule says 11:59 PM ET.
    Subtract 5 hours to get the real calendar deadline day."""
    return (pd.Timestamp(end_date) - pd.Timedelta(hours=5)).normalize()


def trading_days_until(last_date, deadline):
    """Number of weekdays after `last_date` up to and including `deadline`."""
    if deadline <= last_date:
        return 0
    return len(pd.bdate_range(last_date + pd.Timedelta(days=1), deadline))


def _stationary_bootstrap_index(rng, n_hist, n_paths, horizon, block_size):
    """
    Pick which historical day to copy for each simulated day.
    Each day: with probability 1/block_size jump to a random new day,
    otherwise move on to the next historical day (continuing the chunk).
    """
    idx = np.empty((n_paths, horizon), dtype=np.int64)
    idx[:, 0] = rng.integers(0, n_hist, n_paths)
    jump = rng.random((n_paths, horizon)) < 1.0 / max(block_size, 1)
    fresh = rng.integers(0, n_hist, (n_paths, horizon))
    for t in range(1, horizon):
        nxt = (idx[:, t - 1] + 1) % n_hist
        idx[:, t] = np.where(jump[:, t], fresh[:, t], nxt)
    return idx


def prepare_inputs(prices, as_of=None, lookback_years=5, remove_drift=True, vol_regime="blend"):
    """
    Everything the simulator needs, using ONLY data up to `as_of`
    (that's what makes the backtest honest - no peeking at the future).
    """
    p = prices[config.TRIGGER_TICKERS]
    if as_of is not None:
        p = p[p.index <= as_of]
    p = p.ffill()

    log_ret = np.log(p).diff()
    hist = log_ret.iloc[-int(lookback_years * 252):].dropna(how="all").fillna(0.0)

    if remove_drift:
        # Strip out the average daily return so the simulation doesn't just
        # assume the past bull market keeps going.
        hist = hist - hist.mean()

    # Volatility scaling: compare the last 3 months to the whole lookback.
    long_vol = hist.std().replace(0, np.nan)
    recent_vol = hist.iloc[-63:].std()
    ratio = (recent_vol / long_vol).fillna(1.0).clip(0.5, 3.0)
    if vol_regime == "recent":
        scale = ratio
    elif vol_regime == "blend":
        scale = 0.5 * (1 + ratio)
    else:  # "historical"
        scale = ratio * 0 + 1.0

    flags = event_flags(p)
    # The last (window - 1) days of REAL event flags, so events that already
    # happened recently still count toward a 90-day window in the future.
    tail = flags.iloc[-(config.WINDOW_TRADING_DAYS - 1):].values.astype(bool)

    return {
        "returns": (hist * scale).values.astype(np.float32),
        "last_price": p.iloc[-1].values.astype(np.float32),
        "ath": p.max().values.astype(np.float32),
        "hist_flags": tail,
        "as_of": p.index[-1],
    }


def simulate(inputs, horizons, non_price_annual=None, n_paths=5000, block_size=10,
             seed=42, chunk=1000, keep_fan=True):
    """
    Run the Monte Carlo.

    horizons:  {market_name: trading_days_until_deadline}
    non_price_annual: {"E3_BANKRUPTCY": 0.01, ...}  annual probabilities

    Returns a dict of results (probabilities, error bars, charts data).
    """
    rng = np.random.default_rng(seed)
    if non_price_annual is None:
        non_price_annual = {k: v["annual_prob"] for k, v in config.NON_PRICE_EVENTS.items()}

    H = max(1, max(horizons.values()) if horizons else 1)
    W = config.WINDOW_TRADING_DAYS
    tick = config.TRIGGER_TICKERS
    col = {t: i for i, t in enumerate(tick)}
    rets, last, ath0 = inputs["returns"], inputs["last_price"], inputs["ath"]
    hist_flags = inputs["hist_flags"]               # shape (W-1, 3)
    n_hist_tail = hist_flags.shape[0]

    first_yes = []          # first simulated day each path qualifies (or H if never)
    ever_event = []         # did each event happen at all by day h? (per path, per event)
    first_event_day = []    # first day each event occurs (per path, per event)
    max_count = []          # most events seen in any window (per path)
    fan_soxx, fan_nvda = [], []

    done = 0
    while done < n_paths:
        n = min(chunk, n_paths - done)
        done += n

        # ---- 1) simulate prices ------------------------------------------------
        idx = _stationary_bootstrap_index(rng, len(rets), n, H, block_size)
        paths = last * np.exp(np.cumsum(rets[idx], axis=1))       # (n, H, 7)
        running_ath = np.maximum(ath0, np.maximum.accumulate(paths, axis=1))
        dd = 1 - paths / running_ath

        # ---- 2) price events each day -----------------------------------------
        sim_flags = np.zeros((n, H, len(ALL_EVENT_NAMES)), dtype=bool)
        for j, name in enumerate(PRICE_EVENT_NAMES):
            rule = config.PRICE_EVENTS[name]
            cols = [col[t] for t in rule["tickers"]]
            sim_flags[:, :, j] = (dd[:, :, cols] >= rule["drawdown"]).any(axis=2)

        # ---- 3) non-price events: happen on one random day (or never) ----------
        for j, name in enumerate(config.NON_PRICE_EVENTS, start=len(PRICE_EVENT_NAMES)):
            p_annual = float(non_price_annual.get(name, 0.0))
            p_h = 1 - (1 - p_annual) ** (H / 252)     # chance over the whole horizon
            hit = rng.random(n) < p_h
            day = rng.integers(0, H, n)
            sim_flags[hit, day[hit], j] = True

        # ---- 4) glue the REAL recent past in front, then count per 90-day window
        past = np.zeros((n, n_hist_tail, len(ALL_EVENT_NAMES)), dtype=bool)
        past[:, :, :len(PRICE_EVENT_NAMES)] = hist_flags
        full = np.concatenate([past, sim_flags], axis=1).astype(np.int32)
        csum = np.cumsum(full, axis=1)
        shifted = np.concatenate([np.zeros_like(csum[:, :W]), csum[:, :-W]], axis=1)
        in_window = (csum - shifted) > 0                          # event seen in last W days?
        count = in_window.sum(axis=2)[:, n_hist_tail:]            # (n, H) only future days

        qualifies = count >= config.EVENTS_NEEDED
        first = np.where(qualifies.any(axis=1), qualifies.argmax(axis=1), H)
        first_yes.append(first)
        max_count.append(count.max(axis=1))
        occurred = sim_flags.any(axis=1)
        ever_event.append(occurred)
        fe = np.where(occurred, sim_flags.argmax(axis=1), H)
        first_event_day.append(fe)

        if keep_fan:
            fan_soxx.append(paths[:, :, col["SOXX"]])
            fan_nvda.append(paths[:, :, col["NVDA"]])

    first_yes = np.concatenate(first_yes)
    first_event_day = np.concatenate(first_event_day)
    max_count = np.concatenate(max_count)

    # ---- 5) turn path counts into probabilities for every market deadline -----
    by_market = {}
    for market, h in horizons.items():
        hits = first_yes < h
        p = float(hits.mean())
        se = float(np.sqrt(max(p * (1 - p), 1e-12) / n_paths))
        by_market[market] = {
            "p_yes": p, "std_err": se,
            "ci95": [max(0.0, p - 1.96 * se), min(1.0, p + 1.96 * se)],
            "horizon_days": int(h),
            "event_probs": {ALL_EVENT_NAMES[j]: float((first_event_day[:, j] < h).mean())
                            for j in range(len(ALL_EVENT_NAMES))},
            # convergence: running estimate as we add more paths
            "convergence": _convergence(hits),
        }

    out = {
        "n_paths": n_paths, "horizon_days": int(H), "as_of": str(inputs["as_of"].date()),
        "by_market": by_market,
        "max_events_hist": np.bincount(max_count, minlength=7)[:7].tolist(),
        "event_names": ALL_EVENT_NAMES,
    }
    if keep_fan:
        out["fan"] = {
            "SOXX": _fan(np.concatenate(fan_soxx), inputs["ath"][col["SOXX"]], 0.40),
            "NVDA": _fan(np.concatenate(fan_nvda), inputs["ath"][col["NVDA"]], 0.50),
        }
    return out


def _convergence(hits, points=40):
    """Running P(YES) after 1..N paths, with a 95% band, at ~40 checkpoints."""
    n = len(hits)
    ns = np.unique(np.geomspace(50, n, points).astype(int)) if n > 50 else np.array([n])
    running = np.cumsum(hits) / np.arange(1, n + 1)
    rows = []
    for k in ns:
        p = running[k - 1]
        se = np.sqrt(max(p * (1 - p), 1e-12) / k)
        rows.append({"n": int(k), "p": float(p), "lo": float(max(0, p - 1.96 * se)),
                     "hi": float(min(1, p + 1.96 * se))})
    return rows


def _fan(paths, ath, drawdown):
    """Percentile bands of simulated prices (for the fan chart)."""
    q = np.percentile(paths, [5, 25, 50, 75, 95], axis=0)
    step = max(1, paths.shape[1] // 120)      # thin out to ~120 points for the chart
    return {"p5": q[0][::step].round(2).tolist(), "p25": q[1][::step].round(2).tolist(),
            "p50": q[2][::step].round(2).tolist(), "p75": q[3][::step].round(2).tolist(),
            "p95": q[4][::step].round(2).tolist(), "day": list(range(0, paths.shape[1], step)),
            "trigger_level": round(float((1 - drawdown) * ath), 2)}
