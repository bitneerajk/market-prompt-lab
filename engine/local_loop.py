"""Run the NSE engine on your own computer (Indian connection: nseindia.com allows it).

    python -m engine.local_loop          # keeps running; does the right job at the right time
    python -m engine.local_loop --once   # one quick read now, even outside market hours

Reads DATABASE_URL (and nothing else) from a `.env` file in the project folder, so results land
in the same Neon database the website reads.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("local")


def load_env(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def next_wake(now):
    """Seconds until the next slot: :15 and :45 past each hour in market hours, 08:30 for the
    daily note, otherwise the next weekday morning."""
    from engine import market
    if market.in_market_hours(now) or market.is_premarket(now):
        m = now.minute
        nxt = now.replace(second=5, microsecond=0)
        nxt = nxt.replace(minute=45) if 15 <= m < 45 else (nxt.replace(minute=15) + (timedelta(hours=1) if m >= 45 else timedelta()))
        return max(30, (nxt - now).total_seconds())
    day = now + timedelta(days=1) if now.hour >= 9 else now
    nxt = day.replace(hour=8, minute=30, second=5, microsecond=0)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return max(60, (nxt - now).total_seconds())


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M")
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    load_env()
    if not os.environ.get("DATABASE_URL", "").startswith("postgres"):
        print("DATABASE_URL is missing. Put your Neon connection string in a file named .env:\n"
              "    DATABASE_URL=postgresql://...\n")
        return 1
    from engine import market, run as runner
    cfg = runner.load_config()
    if a.once:
        print(runner.run("quick", cfg, force=True))
        return 0
    log.info("NSE engine running. Leave this window open. Ctrl+C to stop.")
    while True:
        now = market.ist_now()
        mode = runner.pick_mode("auto")
        if mode:
            try:
                res = runner.run(mode, cfg)
                log.info("%s run: %s", mode, {k: res.get(k) for k in ("status", "ok", "failed", "skipped", "notes")})
            except Exception as e:  # keep looping; NSE hiccups are common
                log.warning("run failed: %s: %s", type(e).__name__, e)
        wait = next_wake(market.ist_now())
        log.info("next check in %d min", wait // 60)
        try:
            time.sleep(wait)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    sys.exit(main())
