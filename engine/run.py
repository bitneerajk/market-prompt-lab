"""Run the analysis engine once.

    python -m engine.run --mode auto     # what the scheduler calls every 30 minutes
    python -m engine.run --mode quick --force
    python -m engine.run --mode deep --force

auto: 07:00-09:14 IST -> deep notes, 09:15-15:45 IST -> quick reads, otherwise nothing.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import yaml

from . import analyst, db, indicators, market, research

log = logging.getLogger("engine")
ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | None = None) -> dict:
    p = Path(path or os.environ.get("MPL_CONFIG", ROOT / "config" / "watchlist.yaml"))
    return yaml.safe_load(p.read_text())


def pick_mode(requested: str) -> str | None:
    if requested != "auto":
        return requested
    if market.in_market_hours():
        return "quick"
    if market.is_premarket():
        return "deep"
    return None


def run(mode: str, cfg: dict, force: bool = False, fetch=None, events=None) -> dict:
    """fetch(symbol) -> (daily OHLCV DataFrame, live quote dict); events(symbol) -> NSE disclosures.
    Both default to NSE's website. No paid services are used."""
    if fetch is None:
        with market.NSEData() as nse:
            return run(mode, cfg, force, fetch=nse.fetch, events=lambda s: research.gather(nse.nse, s))
    symbols = [s.strip().upper() for s in cfg.get("symbols", []) if s and s.strip()]
    today = market.ist_now().date().isoformat()

    if mode == "deep" and not cfg.get("deep", {}).get("enabled", True):
        return {"skipped": "daily notes disabled"}
    if mode == "deep" and not force:
        start_of_day = market.ist_now().replace(hour=0, minute=0, second=0, microsecond=0)
        if db.ran_since("deep", start_of_day):
            return {"skipped": "today's research notes are already done"}

    run_id = db.start_run(mode)
    ok = failed = stale = 0
    notes: list[str] = []
    for sym in symbols:
        try:
            daily, live = fetch(sym)
            m = indicators.compute(daily, live)
            m["data_source"] = "NSE (nseindia.com)"
            if mode == "quick" and not force and m["as_of"] != today:
                stale += 1
                continue  # market closed today (holiday) — nothing new to read
            if mode == "quick":
                a = analyst.quick_read(sym, m)
                db.save_signal(run_id, sym, "quick", m["price"], a["signal"], a["confidence"], "rules", None, m, a)
            else:
                ev = events(sym) if events else None
                n = research.note(sym, m, ev)
                sig = {"Bullish": "buy", "Bearish": "sell"}.get(n["verdict"], "hold")
                db.save_signal(run_id, sym, "deep", m["price"], sig, None, "rules", None, m, n)
            ok += 1
        except Exception as e:
            failed += 1
            notes.append(f"{sym}: {type(e).__name__}: {e}")
            log.exception("failed on %s", sym)

    if stale and not ok and not failed:
        notes.insert(0, "Market closed today — no new bars")
    status = "ok" if failed == 0 else ("partial" if ok else "failed")
    db.finish_run(run_id, status, ok, failed, "\n".join(notes))
    pruned = db.prune(int(cfg.get("retention_days", 45)))
    res = {"run_id": run_id, "mode": mode, "status": status, "ok": ok, "failed": failed,
           "pruned": pruned, "notes": notes}
    log.info("%s", res)
    return res


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "quick", "deep"], default="auto")
    ap.add_argument("--force", action="store_true", help="run even outside market hours / on holidays")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    mode = pick_mode(a.mode)
    if mode is None:
        if not a.force:
            log.info("Outside market and pre-market hours — nothing to do.")
            return 0
        mode = "quick"
    res = run(mode, load_config(a.config), force=a.force)
    print(res)
    return 1 if res.get("status") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
