# Market Prompt Lab

Live buy / hold / sell reads on an NSE watchlist, refreshed every 30 minutes in market hours, crypto paper trading, and nine analyst-style prompts to copy into Claude.

**Runs entirely on free tiers: no paid APIs, no AI API key.** Prices from NSE and Coinbase (free public data), analysis by transparent rules, hosting on Render free + Neon free + GitHub Actions.

Runs on the same free stack as LeafDoc:

| Part | Where | What it does |
|---|---|---|
| `engine/` | Runs inside the API on Render | Every 30 min, 09:15–15:30 IST, Mon–Fri: pulls prices from NSE's own website (daily history + live quote with VWAP, delivery % and order-book split; bonus/split adjusted), computes RSI, MACD, Bollinger Bands, 20/50/100/200-day averages, ATR, support/resistance and Fibonacci levels, then writes a rule-based trade read (signal, confidence, entry/stop/target, levels to watch, risks). Before the open (~08:30 IST) it writes a research note per stock from NSE's own filings: announcements, results dates, corporate actions and promoter holding. |
| `api/` | Render (free web service) | FastAPI. `/api/latest`, `/api/history/{symbol}`, `/api/runs`, `/api/tick`, `/health`. |
| `.github/workflows/engine.yml` | GitHub Actions (cron) | Every 30 min it wakes the Render service and calls `/api/tick`. No secrets needed in GitHub. |
| `web/` | Render static site (free) | The site: **Live signals**, **Crypto paper** and **Prompt lab** tabs. |
| database | Neon Postgres | Tables `mpl_runs` and `mpl_signals`. The LeafDoc Neon database can be reused — the tables have their own `mpl_` prefix. |

All keys live only on Render. `/api/tick` is safe to leave open: it runs at most once per 20 minutes per mode and only in the right time window; a forced run (`?force=true`) needs the access key.

## Set it up

1. **Render:** the API service needs `DATABASE_URL` (Neon connection string) and optionally `ACCESS_KEY` (any password). The website is a Render static site with Root Directory `web`.
2. If the API's URL differs from `market-prompt-lab-api.onrender.com`, update `web/config.js` and add a repo variable `API_URL` (Settings → Secrets and variables → Actions → Variables).
3. **First run:** open `https://<render-url>/api/tick?force=true&mode=quick&key=<ACCESS_KEY>` or wait for market hours.

## Change the watchlist or schedule

Edit `config/watchlist.yaml` (symbols, models, daily notes on/off, call cap) and push; Render redeploys. Times live in `.github/workflows/engine.yml`.

## Cost: ₹0

| Piece | Free tier |
|---|---|
| Render API (web service) | 750 instance-hours/month per workspace, shared by all free services. The service sleeps when idle; the hourly schedule keeps it awake roughly 200–250 h/month. |
| Render website (static site) | Free, no hour limit |
| Neon Postgres | Free plan (0.25 CU, 0.5 GB) — this uses a few MB |
| GitHub Actions | Free for public repos |
| NSE and Coinbase data | Free public endpoints |

## Run locally

```bash
pip install -r requirements-dev.txt
python -m pytest -q                          # tests use scripted prices
python -m engine.run --mode quick --force    # uses ./local.db unless DATABASE_URL is set
uvicorn api.main:app --reload
```

## NSE engine runs on your laptop

nseindia.com returns **403 Forbidden** to cloud servers (confirmed from Render), so the NSE part runs on a Windows laptop with an Indian internet connection and writes to the same Neon database the website reads. Crypto keeps running on Render 24/7.

1. Install Python 3.12 from python.org (tick **Add python.exe to PATH**).
2. On GitHub, **Code → Download ZIP**, and unzip it anywhere (e.g. `D:\market-prompt-lab`).
3. Double-click `laptop\setup.bat`. When Notepad opens `.env`, paste the Neon connection string after `DATABASE_URL=` and save.
4. Double-click `laptop\test_now.bat` to check: it prints `'status': 'ok'` and the cards appear on the website.
5. Double-click `laptop\start.bat` on market days and leave the window open. It writes the daily note at ~08:30 and a read every 30 min from 09:15 to 15:30 IST, and sleeps the rest of the time.
6. Optional: `laptop\autostart_on.bat` starts it every time you log in to Windows.

The server's `/api/tick` stays off for NSE unless `NSE_ON_SERVER=1` is set on Render.

## Data source: nseindia.com

The engine uses the open-source [`nse`](https://github.com/BennyThadikaran/NseIndiaApi) client, which reads the same endpoints as NSE's quote pages and handles their cookies and rate limits. Two things to know:

- NSE blocks cloud servers, which is why the NSE engine runs on the laptop (above).
- NSE's website terms restrict automated access; keep the watchlist small (each run makes ~6 requests per stock) and use it for personal research.

## Note

Output is research generated from delayed data, not investment advice. Publishing buy/sell calls to the public in India falls under SEBI's Research Analyst rules — keep `ACCESS_KEY` set if the site isn't just for you.

## Crypto paper trading (BTC, ETH, SOL, AVAX, XRP, ADA, DOT, LINK)

Simulated spot trading on live Coinbase Exchange prices (public API, no key). **No real orders are placed — there is no exchange connection or order code in this repo.** The account starts at ₹1,00,000 and is valued at the live USD/INR rate from Coinbase. Settings: `config/crypto.yaml`.

Every hour, 24/7, plus half-hours during NSE hours (`/api/crypto/tick`):
1. **Manage the open position** by replaying every 5-minute candle since the last check: stop, target, move stop to breakeven at +1R. If one candle touches both stop and target, the stop is assumed to hit first; a gap below the stop fills at the open.
2. **Scan all 8 coins** on 15m, 1h and daily candles plus the order book, and score each 0–100 across six independent groups: trend (25), momentum (20), volume (20), structure (20), order book (10), strength vs BTC (5). Penalties for chasing (>12% up in 24h) and a stretched daily RSI.
3. **Market filter from BTC**: risk-off (BTC down on daily and 1h) or 1h ATR above 3% → stay in cash.
4. **Enter at most one position**: the best coin scoring *above* 70 with at least 3 agreeing groups including trend, and room to a 2R target.
5. **Log everything**: each coin's score, decision (entered / filtered / skipped / holding) and reason; every entry and exit with fees and slippage.

Risk controls: 1% of equity at risk per trade; stop 1–10% (2×ATR, capped at 10%); target 2R; position capped at 50% of equity; no averaging down, and size shrinks with equity after losses; exit if the setup score falls below 40 or +1R isn't reached in 72h; pause after 3% daily loss (rest of IST day), 3 losses in a row (24h) or 15% drawdown (until `POST /api/crypto/resume` with the access key).

A session report (IST day) is written automatically after midnight IST: equity change, trades, win rate, filtered signals, all-time stats. See the **Crypto paper** tab, or `GET /api/crypto/dashboard`.

Crypto runs on every scheduled ping (hourly, plus half-hours in NSE hours).
