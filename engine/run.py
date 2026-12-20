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

from . import db, indicators, llm, market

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


def run(mode: str, cfg: dict, force: bool = False, fetch=None, client=None) -> dict:
    """fetch(symbol) -> (daily OHLCV DataFrame, live quote dict). Defaults to NSE's website."""
    if fetch is None:
        with market.NSEData() as nse:
            return run(mode, cfg, force, fetch=nse.fetch, client=client)
    symbols = [s.strip().upper() for s in cfg.get("symbols", []) if s and s.strip()]
    use_claude = llm.available() or client is not None
    budget = int(cfg.get("max_claude_calls_per_run", 12))
    today = market.ist_now().date().isoformat()

    if mode == "deep" and not cfg.get("deep", {}).get("enabled", True):
        return {"skipped": "deep notes disabled"}
    if mode == "deep" and not force:
        start_of_day = market.ist_now().replace(hour=0, minute=0, second=0, microsecond=0)
        if db.ran_since("deep", start_of_day):
            return {"skipped": "today's research notes are already done"}

    run_id = db.start_run(mode)
    ok = failed = calls = 0
    notes: list[str] = []
    stale = 0
    for sym in symbols:
        try:
            daily, live = fetch(sym)
            m = indicators.compute(daily, live)
            m["data_source"] = "NSE (nseindia.com)"
            if mode == "quick" and not force and m["as_of"] != today:
                stale += 1
                continue  # market closed today (holiday) — nothing new to read

            if mode == "quick":
                q = cfg.get("quick", {})
                analysis, source, model = None, "rules", None
                if use_claude and calls < budget:
                    calls += 1
                    try:
                        analysis = llm.quick_read(sym, m, q.get("model", "claude-sonnet-5-5"),
                                                  q.get("max_tokens", 1500), client=client)
                        source, model = "claude", q.get("model")
                    except Exception as e:  # fall back to rules, keep going
                        notes.append(f"{sym}: Claude failed ({type(e).__name__}: {e})")
                if analysis is None:
                    analysis = {"signal": m["rule_signal"], "confidence": None,
                                "headline": "Rule-based score (Claude unavailable)",
                                "plan": {}, "watch": [], "risks": []}
                db.save_signal(run_id, sym, "quick", m["price"], analysis["signal"],
                               analysis.get("confidence"), source, model, m, analysis)
            else:
                d = cfg.get("deep", {})
                if not use_claude or calls >= budget:
                    notes.append(f"{sym}: deep note skipped (no Claude key or budget reached)")
                    continue
                calls += 1
                note = llm.deep_note(sym, m, d.get("model", "claude-sonnet-5-5"), d.get("max_searches", 4),
                                     d.get("max_tokens", 4000), client=client)
                sig = {"Bullish": "buy", "Bearish": "sell"}.get(note["verdict"], "hold")
                db.save_signal(run_id, sym, "deep", m["price"], sig, None, "claude", d.get("model"), m, note)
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
           "claude_calls": calls, "pruned": pruned, "notes": notes}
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
