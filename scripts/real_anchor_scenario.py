"""
real_anchor_scenario.py  -  "where are we RIGHT NOW?" scenario for the deck.
===========================================================================

Runs the SAME Monte Carlo engine as the web app (model/monte_carlo.py), but
instead of learning returns from Alpaca history it is started from the REAL
drawdowns reported in early December 2026, with stated volatility assumptions.

Use it when you don't have Alpaca keys yet, or to stress-test assumptions.
Run:   python scripts/real_anchor_scenario.py

Every number in ANCHORS is a real reported figure - update them as prices move.
All prices are scaled so the all-time high = 100 (only the RATIO matters).
"""

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config                     # noqa: E402
from model import monte_carlo as mc   # noqa: E402

# drawdown from all-time-high close (0.42 = 42% below) -- sources in the deck
ANCHORS = {
    "NVDA": 1 - 138.81 / 239.24,   # Dec 4 2026 close vs Oct 6 2026 record close
    "SOXX": 1 - 137.60 / 218.34,   # Dec 4 2026 close vs Jun 22 2026 record close
    "TSM": 0.227, "ASML": 0.284, "AVGO": 0.390, "ANET": 0.212,   # Nov 6 2026
    "SMCI": 1 - 28.76 / 118.81,    # Nov 6 2026 close vs Mar 13 2024 record close
}
AS_OF = pd.Timestamp("2026-12-04")
SOXX_TRIGGER_DATE = pd.Timestamp("2026-11-20")   # SOXX closed $124.03 = 43% below record

# Annualised volatility assumptions (the Nov-Dec 2026 tape had 6-12% daily chip moves)
VOL = {"NVDA": 0.60, "SOXX": 0.55, "TSM": 0.50, "ASML": 0.50, "AVGO": 0.55, "ANET": 0.55, "SMCI": 0.85}
CORR = 0.75          # average correlation between the chip names
T_DF = 4             # fat tails: Student-t with 4 degrees of freedom


def fake_history(vol_mult, n_days=2520, seed=1):
    """Correlated fat-tailed daily returns with the chosen vols (zero drift)."""
    rng = np.random.default_rng(seed)
    k = len(config.TRIGGER_TICKERS)
    cov = np.full((k, k), CORR) + np.eye(k) * (1 - CORR)
    z = rng.multivariate_normal(np.zeros(k), cov, n_days)
    chi = rng.chisquare(T_DF, (n_days, 1)) / T_DF
    t = z / np.sqrt(chi) * np.sqrt((T_DF - 2) / T_DF)          # unit-variance t
    daily_vol = np.array([VOL[s] for s in config.TRIGGER_TICKERS]) / np.sqrt(252) * vol_mult
    return (t * daily_vol).astype(np.float32)


def inputs(vol_mult, smci_counts=True):
    W = config.WINDOW_TRADING_DAYS
    days = pd.bdate_range(end=AS_OF, periods=W - 1)
    flags = np.zeros((W - 1, 3), dtype=bool)
    flags[days == SOXX_TRIGGER_DATE, 1] = True    # E2: SOXX's -40% close on Nov 20
    flags[:, 2] = smci_counts            # E6: SMCI has been >50% below its ATH all along
    dd = dict(ANCHORS)
    if not smci_counts:
        # Strict reading of the rules: SMCI's OLD crash doesn't count, so pretend
        # SMCI is at its high and E6 needs a NEW 50% drop by some supplier.
        dd["SMCI"] = 0.0
    return {"returns": fake_history(vol_mult),
            "last_price": np.array([100 * (1 - dd[s]) for s in config.TRIGGER_TICKERS], dtype=np.float32),
            "ath": np.full(len(config.TRIGGER_TICKERS), 100, dtype=np.float32),
            "hist_flags": flags, "as_of": AS_OF}


def run(vol_mult=1.0, smci_counts=True, n_paths=20000):
    horizons = {"Dec 31, 2026": mc.trading_days_until(AS_OF, pd.Timestamp("2026-12-31")),
                "Jun 30, 2027": mc.trading_days_until(AS_OF, pd.Timestamp("2027-06-30"))}
    res = mc.simulate(inputs(vol_mult, smci_counts), horizons, n_paths=n_paths,
                      block_size=1, seed=7, keep_fan=False)
    return {m: r for m, r in res["by_market"].items()}


if __name__ == "__main__":
    print("Anchored drawdowns:", {k: f"{v:.1%}" for k, v in ANCHORS.items()})
    for smci in (True, False):
        for vm in (0.75, 1.0, 1.25):
            r = run(vm, smci)
            print(f"SMCI counts={smci!s:5}  vol x{vm:.2f}:  " + "   ".join(
                f"{m}: {x['p_yes']:.1%} (±{1.96*x['std_err']:.1%}) NVDA-50%={x['event_probs']['E1_NVDA']:.1%}"
                for m, x in r.items()))
