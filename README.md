# Market Prompt Lab

Live buy / hold / sell reads on an NSE watchlist, refreshed every 30 minutes in market hours, plus nine analyst-style prompts to copy into Claude.

Runs on the same free stack as LeafDoc:

| Part | Where | What it does |
|---|---|---|
| `engine/` | Runs inside the API on Render | Every 30 min, 09:15–15:30 IST, Mon–Fri: pulls prices from NSE's own website (daily history + live quote with VWAP, delivery % and order-book split; bonus/split adjusted), computes RSI, MACD, Bollinger Bands, 20/50/100/200-day averages, ATR, support/resistance and Fibonacci levels, then asks Claude for a structured trade read. Before the open (~08:30 IST) it writes a web-researched note per stock. |
| `api/` | Render (free web service) | FastAPI. `/api/latest`, `/api/history/{symbol}`, `/api/runs`, `/api/tick`, `/health`. |
| `.github/workflows/engine.yml` | GitHub Actions (cron) | Every 30 min it wakes the Render service and calls `/api/tick`. No secrets needed in GitHub. |
| `web/` | Vercel (static) | The site: **Live signals** tab + **Prompt lab** tab. |
| database | Neon Postgres | Tables `mpl_runs` and `mpl_signals`. The LeafDoc Neon database can be reused — the tables have their own `mpl_` prefix. |

All keys live only on Render. `/api/tick` is safe to leave open: it runs at most once per 20 minutes per mode and only in the right time window; a forced run (`?force=true`) needs the access key.

## Set it up

1. **Render:** Dashboard → New → Blueprint → this repo. Fill in `DATABASE_URL` (Neon connection string), `ANTHROPIC_API_KEY`, and `ACCESS_KEY` (any password).
2. **Vercel:** Add New → Project → import this repo → Root Directory `web` → Deploy. If Render's URL differs from `market-prompt-lab-api.onrender.com`, update `web/config.js` and add a repo variable `API_URL` (Settings → Secrets and variables → Actions → Variables).
3. **First run:** open `https://<render-url>/api/tick?force=true&mode=quick&key=<ACCESS_KEY>` or wait for market hours.

## Change the watchlist or schedule

Edit `config/watchlist.yaml` (symbols, models, daily notes on/off, call cap) and push; Render redeploys. Times live in `.github/workflows/engine.yml`.

## Rough Claude API cost

With 5 stocks: about 13 quick reads per stock per market day (no web search, ~3k tokens each) plus one researched note per stock per day (up to 4 searches at $10 per 1,000). At Sonnet-class prices that's roughly **$1.5–2 per market day, ~$35–45 a month**. Cut it by using fewer stocks, a smaller model in `watchlist.yaml`, or `deep.enabled: false`. `max_claude_calls_per_run` caps each run.

## Run locally

```bash
pip install -r requirements-dev.txt
python -m pytest -q                          # tests use fake prices and a fake Claude client
python -m engine.run --mode quick --force    # uses ./local.db unless DATABASE_URL is set
uvicorn api.main:app --reload
```

## Data source: nseindia.com

The engine uses the open-source [`nse`](https://github.com/BennyThadikaran/NseIndiaApi) client, which reads the same endpoints as NSE's quote pages and handles their cookies and rate limits. Two things to know:

- NSE sometimes blocks requests from cloud servers. The Render service is in Singapore. If runs fail with HTTP 401/403 errors from NSE, the engine has to run from an Indian connection (e.g. `python -m engine.run` on your laptop with the same `DATABASE_URL`).
- NSE's website terms restrict automated access; keep the watchlist small (each run makes ~6 requests per stock) and use it for personal research.

## Note

Output is research generated from delayed data, not investment advice. Publishing buy/sell calls to the public in India falls under SEBI's Research Analyst rules — keep `ACCESS_KEY` set if the site isn't just for you.

## Crypto paper trading (BTC, ETH, SOL, AVAX, XRP, ADA, DOT, LINK)

Simulated spot trading on live Coinbase Exchange prices (public API, no key). **No real orders are placed — there is no exchange connection or order code in this repo.** The account starts at ₹1,00,000 and is valued at the live USD/INR rate from Coinbase. Settings: `config/crypto.yaml`.

Every 30 minutes, 24/7 (`/api/crypto/tick`):
1. **Manage the open position** by replaying every 5-minute candle since the last check: stop, target, move stop to breakeven at +1R. If one candle touches both stop and target, the stop is assumed to hit first; a gap below the stop fills at the open.
2. **Scan all 8 coins** on 15m, 1h and daily candles plus the order book, and score each 0–100 across six independent groups: trend (25), momentum (20), volume (20), structure (20), order book (10), strength vs BTC (5). Penalties for chasing (>12% up in 24h) and a stretched daily RSI.
3. **Market filter from BTC**: risk-off (BTC down on daily and 1h) or 1h ATR above 3% → stay in cash.
4. **Enter at most one position**: the best coin scoring *above* 70 with at least 3 agreeing groups including trend, and room to a 2R target.
5. **Log everything**: each coin's score, decision (entered / filtered / skipped / holding) and reason; every entry and exit with fees and slippage.

Risk controls: 1% of equity at risk per trade; stop 1–10% (2×ATR, capped at 10%); target 2R; position capped at 50% of equity; no averaging down, and size shrinks with equity after losses; exit if the setup score falls below 40 or +1R isn't reached in 72h; pause after 3% daily loss (rest of IST day), 3 losses in a row (24h) or 15% drawdown (until `POST /api/crypto/resume` with the access key).

A session report (IST day) is written automatically after midnight IST: equity change, trades, win rate, filtered signals, all-time stats. See the **Crypto paper** tab, or `GET /api/crypto/dashboard`.

Render's free plan gives 750 instance-hours a month per workspace, shared with LeafDoc. Waking the service every 30 minutes, 24/7, uses most of that; if LeafDoc also needs hours, upgrade the instance or reduce the schedule.
