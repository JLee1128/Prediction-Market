"""
Quick checks that the whole app works end to end on demo data.
Run from the project folder:   python -m pytest -q
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEMO_MODE"] = "1"   # never touch real APIs in tests

import config  # noqa: E402
config.DEMO_MODE = True

from app import app  # noqa: E402
from model import strategy  # noqa: E402


def test_kelly_math():
    # 70% belief, 62c price -> full Kelly = (0.70-0.62)/(1-0.62) = 21%
    assert abs(strategy.kelly_fraction(0.70, 0.62) - 0.2105) < 1e-3
    assert strategy.decide(0.40, 0.40)["side"] == "HOLD"


def test_api_end_to_end():
    c = app.test_client()
    ov = c.get("/api/overview").get_json()
    assert ov["source"] == "demo" and len(ov["watchlist"]) >= 20
    mc = c.post("/api/montecarlo", json={"n_paths": 1000}).get_json()
    for s in mc["signals"]:
        assert 0 <= s["model"] <= 1
    bt = c.post("/api/backtest", json={"kind": "calibration", "bt_paths": 300}).get_json()
    assert bt["overall_brier"] < 0.25


def test_live_parsers_with_fake_responses(monkeypatch):
    """Feed the API clients responses shaped exactly like Alpaca / Polymarket's."""
    from data import alpaca_client, polymarket_client

    class Resp:
        def __init__(self, payload): self.payload, self.status_code, self.text = payload, 200, ""
        def json(self): return self.payload

    pages = [{"bars": {"NVDA": [{"t": "2026-12-03T05:00:00Z", "c": 150.57}]}, "next_page_token": "p2"},
             {"bars": {"NVDA": [{"t": "2026-12-04T05:00:00Z", "c": 138.81}],
                       "SOXX": [{"t": "2026-12-04T05:00:00Z", "c": 137.60}]}, "next_page_token": None}]

    def fake_get(url, **kw):
        if "alpaca" in url:
            return Resp(pages.pop(0))
        if "gamma" in url:
            return Resp([{"title": "AI bubble burst by...?", "markets": [{
                "question": "AI bubble burst in 2026?", "slug": "x", "endDate": "2027-01-01T04:59:00Z",
                "outcomes": '["Yes", "No"]', "outcomePrices": '["0.3375", "0.6625"]',
                "clobTokenIds": '["111", "222"]', "closed": False, "volume": "4015146"}]}])
        return Resp({"history": [{"t": 1796774426, "p": 0.3295}, {"t": 1796860812, "p": 0.2435}]})

    monkeypatch.setattr(config, "ALPACA_API_KEY", "k")
    monkeypatch.setattr(config, "ALPACA_SECRET_KEY", "s")
    monkeypatch.setattr("requests.get", fake_get)

    closes = alpaca_client.get_daily_closes(["NVDA", "SOXX"])
    assert closes.loc["2026-12-04", "NVDA"] == 138.81 and closes.shape == (2, 2)
    ev = polymarket_client.get_event_markets()
    m = ev["markets"][0]
    assert m["yes_token"] == "111" and abs(m["yes_price"] - 0.3375) < 1e-9
    hist = polymarket_client.get_price_history("111")
    assert len(hist) == 2 and hist.iloc[-1] == 0.2435
