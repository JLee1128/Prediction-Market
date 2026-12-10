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


def test_live_order_book_parsing(monkeypatch):
    """Order book -> best bid/ask/mid/spread, whatever order the levels come in."""
    from data import polymarket_client

    class Resp:
        status_code, text = 200, ""
        def json(self):
            return {"bids": [{"price": "0.27", "size": "100"}, {"price": "0.28", "size": "50"}],
                    "asks": [{"price": "0.31", "size": "10"}, {"price": "0.30", "size": "200"}],
                    "timestamp": "1796875388000"}
    monkeypatch.setattr("requests.get", lambda *a, **k: Resp())
    b = polymarket_client.get_order_book("111")
    assert b["best_bid"] == 0.28 and b["best_ask"] == 0.30
    assert abs(b["mid"] - 0.29) < 1e-9 and abs(b["spread"] - 0.02) < 1e-9


def test_live_endpoint_demo():
    c = app.test_client()
    c.post("/api/montecarlo", json={"n_paths": 500})
    snap = c.get("/api/live").get_json()
    assert snap["markets"] and snap["markets"][0]["mid"] is not None
    assert "signal" in snap["markets"][0]          # live edge once a model has run
    hist = c.get("/api/live/history").get_json()
    assert all(len(v) > 100 for v in hist.values())


def test_live_polymarket_without_alpaca_keys(monkeypatch):
    """No Alpaca keys -> stocks are demo, but Polymarket (no key needed) is LIVE."""
    import app as app_module
    from data import pipeline

    class Resp:
        def __init__(self, payload): self.payload, self.status_code, self.text = payload, 200, ""
        def json(self): return self.payload

    def fake_get(url, params=None, **kw):
        if "gamma" in url:
            return Resp([{"title": "AI bubble burst by...?", "markets": [
                {"question": "AI bubble burst in 2026?", "slug": "a", "endDate": "2027-01-01T04:59:00Z",
                 "outcomes": '["Yes","No"]', "outcomePrices": '["0.288","0.712"]',
                 "clobTokenIds": '["111","222"]', "closed": False, "volume": "4000000"},
                {"question": "AI bubble burst by June 30, 2027?", "slug": "b", "endDate": "2027-07-01T03:59:00Z",
                 "outcomes": '["Yes","No"]', "outcomePrices": '["0.60","0.40"]',
                 "clobTokenIds": '["333","444"]', "closed": False, "volume": "900000"}]}])
        if "prices-history" in url:
            return Resp({"history": [{"t": 1796600000 + i * 86400, "p": 0.25 + i * 0.01} for i in range(3)]})
        if url.endswith("/book"):
            return Resp({"bids": [{"price": "0.28", "size": "500"}], "asks": [{"price": "0.30", "size": "400"}]})
        if "last-trade-price" in url:
            return Resp({"price": "0.29", "side": "BUY"})
        raise AssertionError("unexpected url " + url)

    monkeypatch.setattr(config, "DEMO_MODE", False)
    monkeypatch.setattr(config, "ALPACA_API_KEY", "")
    monkeypatch.setattr("requests.get", fake_get)
    app_module._DATA.clear()

    data = pipeline.load_all()
    assert data["source"] == "demo" and data["pm_source"] == "live"

    c = app.test_client()
    ov = c.get("/api/overview").get_json()
    assert ov["pm_source"] == "live" and ov["markets"][0]["yes_price"] == 0.288
    snap = c.get("/api/live").get_json()
    assert snap["source"] == "live" and snap["ws_url"].startswith("wss://")
    assert abs(snap["markets"][0]["mid"] - 0.29) < 1e-9 and snap["markets"][0]["last_trade"]["price"] == 0.29
    app_module._DATA.clear()


def test_rsi_and_stock_pages():
    import pandas as pd
    from model import indicators
    up = pd.Series(range(1, 60), dtype=float)                      # only rises -> RSI 100
    assert indicators.rsi(up).iloc[-1] == 100
    zigzag = pd.Series([10, 11] * 40, dtype=float)                 # equal ups and downs -> ~50
    assert 45 < indicators.rsi(zigzag).iloc[-1] < 55
    c = app.test_client()
    assert c.get("/stock/NVDA").status_code == 200
    j = c.get("/api/stock/NVDA").get_json()
    assert 0 <= j["stats"]["rsi"] <= 100 and len(j["rsi"]) == len(j["dates"])
    assert j["trigger"]["drawdown"] == 0.5 and j["summary"]["overall"]
    assert c.get("/api/stock/NOPE").status_code == 404
