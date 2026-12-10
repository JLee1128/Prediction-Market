# AI Bubble Monitor

A web app that tracks 30 AI / tech stocks (Alpaca API) against Polymarket's
**"AI bubble burst by…?"** market, prices the market with a **Monte Carlo
simulation**, and tests how accurate that simulation is (Brier score,
calibration, and a paper-trading backtest).

Built for the Digital Asset Fund prediction-markets track:
**data pull → signal → sizing → (paper) execution → logging**.

---

## 1. Quick start (demo mode — no keys needed, works offline)

You need Python 3.9 or newer.

```bash
cd ai-bubble-monitor
python -m venv .venv
# Mac/Linux:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000**. With no keys the app uses **synthetic demo data**
(an orange "DEMO DATA" badge shows at the top) so you can try every tab.

Demo walkthrough (about 2 minutes, good for a live presentation):
1. **Overview** – Polymarket YES price vs the 30-stock AI basket, and the 6-event checklist.
2. **Live** – real-time Polymarket prices (bid, ask, spread, last trade, depth), a live chart,
   the model's live edge, move alerts and a trade feed. In demo mode the live prices are simulated.
3. **Trigger monitor** – how far NVDA, SOXX and the 5 suppliers are from their thresholds.
4. **Tech basket (30)** – click column headers to sort.
5. **Monte Carlo** – it runs automatically on load. Change "Paths" to 20000, or the
   H100 probability, and press **Run Monte Carlo**. Watch the model %, edge and signal change.
6. **Accuracy testing** – press **1 · Calibration test**, then **2 · Strategy vs Polymarket**.
7. Back on Monte Carlo, click **Log paper trade**, then open **Paper trades**.

## 2. Where to put your API keys

1. Copy `.env.example` to a new file called **`.env`** (same folder as `app.py`).
2. Fill in the two Alpaca lines:

```
ALPACA_API_KEY=PKxxxxxxxxxxxxxxxx
ALPACA_SECRET_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

3. Restart `python app.py` and click **Refresh data**. The badge turns green: **LIVE DATA**.

* Get keys at https://app.alpaca.markets → (Paper) account → **API Keys**. Paper-account keys work fine for market data.
* **Polymarket needs no key** – its Gamma and CLOB data APIs are public.
* `.env` is listed in `.gitignore`, so your keys won't be committed to GitHub.
* If your plan rejects the full-market `sip` feed, the app retries with `iex` automatically
  (or set `ALPACA_DATA_FEED=iex` in `.env`).

## 3. What's in the folder

| File | What it does |
|---|---|
| `config.py` | Every setting: watchlist, market rules, Monte Carlo + trading defaults |
| `data/alpaca_client.py` | Downloads daily closes (split/dividend adjusted) from Alpaca |
| `data/polymarket_client.py` | Reads the event, sub-markets and YES price history from Polymarket |
| `data/live.py` | Real-time snapshots of the order book + 24h history, logged to `cache/live_ticks.csv` |
| `static/live.js` | Live tab: Polymarket WebSocket stream, polling fallback, live edge, alerts |
| `data/demo_data.py` | Synthetic data so the app runs with no keys |
| `data/pipeline.py` | One `load_all()` call: live data → cache → or demo fallback |
| `model/triggers.py` | The Polymarket rules in code (drawdowns, 3-of-6 in 90 days) |
| `model/monte_carlo.py` | Block-bootstrap Monte Carlo → P(YES) for each deadline |
| `model/strategy.py` | Edge, fractional Kelly sizing, paper-trade log |
| `model/backtest.py` | Accuracy testing: Brier/calibration + strategy backtest |
| `app.py` | Flask web server + JSON API |
| `model/indicators.py` | RSI, moving averages, MACD, Bollinger bands, technical summary |
| `templates/stock.html`, `static/stock.js` | One investing.com-style page per stock: `/stock/NVDA` |
| `static/charts.js` | Ember colour theme + the chart toolbar (ranges, chips, Line/Area, Log) |
| `templates/`, `static/` | The web page (HTML, CSS, JavaScript, Chart.js) |
| `scripts/real_anchor_scenario.py` | Same engine started from real reported Dec-2026 drawdowns |
| `tests/test_smoke.py` | Quick check that everything runs: `python -m pytest -q` |

## 4. How the model works (short version)

1. **Rules → code.** YES needs 3 of 6 events inside one 90-day window. Three are
   stock events we can measure with Alpaca (NVDA −50%, SOXX −40%, any of
   TSM/ASML/AVGO/ANET/SMCI −50% from their all-time highs). Three are not
   (OpenAI/Anthropic bankruptcy, OpenAI acquired, H100 ≤ $1) – you set an annual probability for each.
2. **Simulate.** Glue together random chunks of real past trading days (all 7 stocks
   on the same day, so correlations survive) to make thousands of possible futures.
3. **Count.** In each future, track all-time highs, flag events each day, and check
   whether 3 different events ever land inside one ~62-trading-day (90-calendar-day) window.
4. **P(YES) = YES futures ÷ all futures.** Standard error = √(p(1−p)/N).
5. **Trade only if edge ≥ 5¢** after slippage/fees; size with ¼ Kelly, max 10% per market.

## 5. Real-time tracking (Live tab)

* **Instant updates:** your browser connects straight to Polymarket's public market WebSocket
  (`wss://ws-subscriptions-clob.polymarket.com/ws/market`) and receives every order-book and trade change.
* **Backup:** every 5 seconds (15 s while the stream is up) the server reads the order book
  (`https://clob.polymarket.com/book`). If your network blocks WebSockets, the tab keeps working on this alone.
* **Live edge:** uses the price you could actually trade at right now (buy YES at the ask, NO at 1 − bid)
  against the latest Monte Carlo result, so run the Monte Carlo first.
* **Alerts:** a price move of 5+ points within 5 minutes, or a signal that flips (HOLD ↔ BUY YES/NO).
  Click **Enable desktop alerts** to get pop-ups while the tab is in the background.
* Every poll is saved to `cache/live_ticks.csv`. No key is needed for any of this.
* **Polymarket is always live**, even before you add Alpaca keys: without keys only the STOCK prices
  are demo data. The badge at the top shows each source, e.g. `Stocks: DEMO · Polymarket: LIVE`.

## 6. Stock pages and chart controls

* **Every stock has its own page**: click any ticker in the Tech basket or Trigger monitor tab, use the
  "Open stock page…" menu at the top, or go to `http://127.0.0.1:5000/stock/NVDA` (any watchlist ticker).
  Each page shows the price, key stats, a price chart, **RSI (14)**, **MACD**, an investing.com-style
  **Technical summary** (Strong Sell → Strong Buy), the Polymarket trigger price for trigger stocks,
  and the whole basket with each stock's RSI. Use ‹ › to step through the 30 stocks.
* **Chart controls (investing.com style)** on every line chart:
  time ranges (1M 3M 6M YTD 1Y 5Y Max, or 1H 6H 24H on the Live tab), **coloured chips** that show/hide
  each line (e.g. SMA 50, SMA 200, Bollinger bands, the Polymarket trigger line, Polymarket YES overlay),
  **Line / Area**, and **Lin / Log** price scale. The RSI and MACD charts follow the price chart's range.
* Colours match blockchainumd.xyz (dark background with an amber → orange → red "ember" accent).

## 7. Important caveats

* "All-time high" = highest close since 2016 (where Alpaca daily history starts).
* The rules are ambiguous on whether a stock already deep below its high (e.g. SMCI) counts
  without a *new* drop inside the window. `scripts/real_anchor_scenario.py` shows both readings.
* Backtest test-dates overlap, so Brier scores are indicative, not independent.
* Execution is **paper only**. Nothing is sent to Polymarket. Not financial advice.
