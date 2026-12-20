# Market Prompt Lab

Live buy / hold / sell reads on an NSE watchlist, refreshed every 30 minutes in market hours, plus nine analyst-style prompts to copy into Claude.

Runs on the same free stack as LeafDoc:

| Part | Where | What it does |
|---|---|---|
| `engine/` | GitHub Actions (cron) | Every 30 min, 09:15–15:30 IST, Mon–Fri: pulls prices from NSE's own website (daily history + live quote with VWAP, delivery % and order-book split; bonus/split adjusted), computes RSI, MACD, Bollinger Bands, 20/50/100/200-day averages, ATR, support/resistance and Fibonacci levels, then asks Claude for a structured trade read. Before the open (~08:30 IST) it writes a web-researched note per stock. |
| `api/` | Render (free web service) | FastAPI. `/api/latest`, `/api/history/{symbol}`, `/api/runs`, `/health`. |
| `web/` | Vercel (static) | The site: **Live signals** tab + **Prompt lab** tab. |
| database | Neon Postgres | Tables `mpl_runs` and `mpl_signals`. The LeafDoc Neon database can be reused — the tables have their own `mpl_` prefix. |

Why GitHub Actions for the 30-minute schedule: Render's free plan puts services to sleep and cron jobs there are paid. Actions cron is free and reliable (GitHub may start a run a few minutes late at busy times).

## Set it up (about 10 minutes)

**1. Database (Neon).** Use LeafDoc's Neon connection string, or create a new Neon project and copy its connection string (`postgresql://…?sslmode=require`).

**2. GitHub secrets.** Repo → Settings → Secrets and variables → Actions → New repository secret:
- `DATABASE_URL` — the Neon connection string
- `ANTHROPIC_API_KEY` — from console.anthropic.com (enable web search in the Console for the daily notes)

Without the Claude key the engine still runs and stores a transparent rule-based score.

**3. API (Render).** Dashboard → New → Blueprint → choose this repo. Render reads `render.yaml`. Fill in:
- `DATABASE_URL` — same Neon string
- `ACCESS_KEY` — optional password; if set, the site asks for it before showing signals

If Render names the service differently, put its URL in `web/config.js`.

**4. Site (Vercel).** Add New → Project → import this repo → set **Root Directory** to `web` → Deploy. Then set `CORS_ORIGINS` on Render to the Vercel URL.

**5. First run.** GitHub → Actions → *Analysis engine* → Run workflow (mode `quick`, force on). Open the site.

## Change the watchlist or schedule

Edit `config/watchlist.yaml` (symbols, models, daily notes on/off, call cap) and push. Times live in `.github/workflows/engine.yml`.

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

- NSE sometimes blocks requests from cloud servers (GitHub's runners are in the US/Europe). If runs fail with HTTP 401/403 errors, run the engine from an Indian connection instead, e.g. add your laptop as a GitHub [self-hosted runner](https://docs.github.com/actions/hosting-your-own-runners) and change `runs-on` to `self-hosted`.
- NSE's website terms restrict automated access; keep the watchlist small (each run makes ~6 requests per stock) and use it for personal research.

## Note

Output is research generated from delayed data, not investment advice. Publishing buy/sell calls to the public in India falls under SEBI's Research Analyst rules — keep `ACCESS_KEY` set if the site isn't just for you.
