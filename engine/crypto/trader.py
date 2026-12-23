"""One tick of the crypto paper trader: manage the open position, scan 8 assets, maybe enter.

Everything here is simulated. Prices come from the live Coinbase feed; nothing is ordered.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import score as sc
from . import store

log = logging.getLogger("crypto")
IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[2]
FAR = datetime(2999, 1, 1, tzinfo=timezone.utc)


def load_config(path: str | None = None) -> dict:
    return yaml.safe_load(Path(path or ROOT / "config" / "crypto.yaml").read_text())


def ist_date(t: datetime) -> str:
    return t.astimezone(IST).date().isoformat()


# --------------------------------------------------------------------------- helpers
def _close(tr: dict, px_usd: float, usd_inr: float, when: datetime, reason: str, cfg: dict, acct: dict) -> dict:
    a = cfg["account"]
    exit_px = px_usd * (1 - a["slippage_pct"] / 100)
    gross = tr["qty"] * exit_px * usd_inr
    fee = gross * a["fee_pct"] / 100
    proceeds = gross - fee
    pnl = proceeds - tr["cost_inr"]
    r_mult = pnl / tr["risk_inr"] if tr["risk_inr"] else None
    store.update_trade(tr["id"], status="closed", closed_at=when, exit_usd=exit_px, usd_inr_exit=usd_inr,
                       proceeds_inr=proceeds, fees_inr=(tr.get("fees_inr") or 0) + fee, pnl_inr=pnl,
                       pnl_pct=pnl / tr["cost_inr"] * 100, r_multiple=r_mult, exit_reason=reason,
                       stop_usd=tr["stop_usd"], session_date=ist_date(when))
    acct["cash_inr"] += proceeds
    if pnl < 0:
        acct["loss_streak"] = (acct.get("loss_streak") or 0) + 1
        if acct["loss_streak"] >= cfg["circuit_breakers"]["loss_streak"]:
            acct["paused_until"] = when + timedelta(hours=24)
            acct["pause_reason"] = f"{acct['loss_streak']} losses in a row — 24h cool-off"
    else:
        acct["loss_streak"] = 0
    log.info("closed %s %s pnl %.2f INR (%s)", tr["asset"], reason, pnl, reason)
    return {"asset": tr["asset"], "reason": reason, "pnl_inr": round(pnl, 2), "r": r_mult}


def walk_candles(tr: dict, candles, cfg: dict) -> tuple[str | None, float | None, datetime | None]:
    """Replay 5-minute candles since the last check. Conservative: if a candle touches both
    the stop and the target, assume the stop hit first; a gap below the stop fills at the open."""
    rules = cfg["rules"]
    risk = tr["entry_usd"] - tr["initial_stop_usd"]
    for t, c in candles.iterrows():
        if c["Open"] <= tr["stop_usd"]:
            return ("stop (gap)" if tr["stop_usd"] < tr["entry_usd"] else "breakeven stop"), c["Open"], t.to_pydatetime()
        if c["Low"] <= tr["stop_usd"]:
            return ("stop" if tr["stop_usd"] < tr["entry_usd"] else "breakeven stop"), tr["stop_usd"], t.to_pydatetime()
        if c["High"] >= tr["target_usd"]:
            return "target", tr["target_usd"], t.to_pydatetime()
        if c["High"] >= tr["entry_usd"] + rules["breakeven_at_r"] * risk and tr["stop_usd"] < tr["entry_usd"]:
            tr["stop_usd"] = tr["entry_usd"]  # lock in: worst case now roughly fees
            tr["detail"]["breakeven_at"] = str(t)
    return None, None, None


def equity(acct: dict, tr: dict | None, mark_usd: float | None, usd_inr: float) -> tuple[float, float]:
    if tr and mark_usd:
        value = tr["qty"] * mark_usd * usd_inr
        return acct["cash_inr"] + value, value - tr["cost_inr"]
    return acct["cash_inr"], 0.0


# --------------------------------------------------------------------------- tick
def tick(feed, cfg: dict | None = None, force: bool = False, now: datetime | None = None) -> dict:
    cfg = cfg or load_config()
    rules, cb, a = cfg["rules"], cfg["circuit_breakers"], cfg["account"]
    now = now or datetime.now(timezone.utc)
    acct = store.get_account(a["starting_balance_inr"])
    last = acct.get("last_tick_at")
    if not force and last and now - last < timedelta(minutes=cfg["timing"]["min_minutes_between_ticks"]):
        return {"skipped": "ticked recently"}

    events: list[dict] = []
    usd_inr = feed.usd_inr()
    tr = store.open_trade()

    # 1) Manage the open position against every 5-minute candle since the last check.
    if tr:
        since = max(acct.get("last_check_at") or tr["opened_at"], tr["opened_at"])
        c5 = feed.candles(f"{tr['asset']}-{cfg['quote']}", 300, start=since)
        c5 = c5[c5.index > since]
        reason, px, when = walk_candles(tr, c5, cfg)
        if reason:
            events.append(_close(tr, px, usd_inr, when, reason, cfg, acct))
            tr = None
        else:
            store.update_trade(tr["id"], stop_usd=tr["stop_usd"], detail=tr["detail"])
            if now - tr["opened_at"] > timedelta(hours=rules["time_stop_hours"]) and \
                    tr["stop_usd"] < tr["entry_usd"]:
                tr["_time_stop"] = True
        acct["last_check_at"] = now

    # 2) Scan all assets (BTC first: it sets the market regime).
    assets = cfg["assets"]
    snaps, scores, errors = {}, {}, {}
    order = ["BTC"] + [x for x in assets if x != "BTC"]
    btc_ret = None
    for asset in order:
        try:
            snaps[asset] = feed.snapshot(asset, cfg["quote"])
            scores[asset] = sc.score_asset(snaps[asset], None if asset == "BTC" else btc_ret, rules)
            if asset == "BTC":
                btc_ret = scores[asset]["ret_24h_pct"]
        except Exception as e:  # one bad feed never stops the scan
            errors[asset] = f"{type(e).__name__}: {e}"
    if "BTC" in scores:
        reg = sc.regime(scores["BTC"], cb)
    else:
        reg = {"ok": False, "label": "no data", "why": "BTC data unavailable — staying out"}

    # 3) Exit the open position on time stop or if its setup has fallen apart.
    if tr:
        s = scores.get(tr["asset"])
        bid = (s or {}).get("book", {}).get("bid") or (s or {}).get("price")
        if tr.get("_time_stop") and bid:
            events.append(_close(tr, bid, usd_inr, now, f"time stop ({rules['time_stop_hours']}h)", cfg, acct))
            tr = None
        elif s and s["score"] < rules["exit_score_below"] and bid:
            events.append(_close(tr, bid, usd_inr, now, f"setup broke down (score {s['score']})", cfg, acct))
            tr = None

    # 4) Equity, session roll-over and circuit breakers.
    mark = None
    if tr and tr["asset"] in scores:
        mark = scores[tr["asset"]]["book"].get("bid") or scores[tr["asset"]]["price"]
    elif tr:
        mark = tr["detail"].get("last_mark")
    eq, unreal = equity(acct, tr, mark, usd_inr)
    today = ist_date(now)
    if acct.get("session_date") != today:
        if acct.get("session_date"):
            events.append({"report": build_report(acct["session_date"], eq, acct, cfg)})
        acct["session_date"] = today
        acct["session_start_equity"] = eq
    acct["peak_equity_inr"] = max(acct["peak_equity_inr"], eq)

    block = None
    if acct.get("paused_until") and now < acct["paused_until"]:
        block = f"paused: {acct.get('pause_reason')}"
    elif eq <= acct["peak_equity_inr"] * (1 - cb["max_drawdown_pct"] / 100):
        acct["paused_until"], acct["pause_reason"] = FAR, f"drawdown over {cb['max_drawdown_pct']}% — reset by hand"
        block = f"paused: {acct['pause_reason']}"
    elif acct.get("session_start_equity") and eq <= acct["session_start_equity"] * (1 - cb["daily_loss_pct"] / 100):
        block = f"daily loss limit ({cb['daily_loss_pct']}%) hit — no new trades until tomorrow (IST)"
    elif not reg["ok"]:
        block = f"market {reg['label']}: {reg['why']}"
    elif tr:
        block = "one position at a time"

    # 5) Pick at most one entry: the best qualified setup.
    qualified = []
    for asset in assets:
        if asset in errors:
            store.log_scan(now, asset, None, None, "error", errors[asset], {})
            continue
        s = scores[asset]
        ok, why = sc.qualifies(s, rules)
        if tr and asset == tr["asset"]:
            store.log_scan(now, asset, s["price"], s["score"], "holding", "open position", s)
        elif not ok:
            store.log_scan(now, asset, s["price"], s["score"], "filtered", why, s)
        else:
            qualified.append(asset)
    qualified.sort(key=lambda x: scores[x]["score"], reverse=True)

    entered = None
    for i, asset in enumerate(qualified):
        s = scores[asset]
        if block or entered:
            store.log_scan(now, asset, s["price"], s["score"], "skipped", block or "lower score than the trade taken", s)
            continue
        res = _enter(asset, s, eq, usd_inr, now, cfg, acct)
        if isinstance(res, str):
            store.log_scan(now, asset, s["price"], s["score"], "filtered", res, s)
            continue
        entered = res
        tr = store.open_trade()
        store.log_scan(now, asset, s["price"], s["score"], "entered", ", ".join(s["reasons"][:4]), s)
        events.append({"entered": asset, **res})

    if tr:
        mark = scores.get(tr["asset"], {}).get("book", {}).get("bid") or scores.get(tr["asset"], {}).get("price") or mark
        if mark:
            tr["detail"]["last_mark"] = mark
            store.update_trade(tr["id"], detail=tr["detail"])
    eq, unreal = equity(acct, tr, mark, usd_inr)
    acct["peak_equity_inr"] = max(acct["peak_equity_inr"], eq)

    state = acct.get("state") or {}
    curve = (state.get("curve") or [])[-499:] + [[now.isoformat(), round(eq, 2)]]
    state.update({"regime": reg, "usd_inr": usd_inr, "equity_inr": round(eq, 2), "unrealized_inr": round(unreal, 2),
                  "mark_usd": mark, "block": block, "errors": errors, "curve": curve, "last_events": events})
    store.save_account(cash_inr=acct["cash_inr"], peak_equity_inr=acct["peak_equity_inr"],
                       loss_streak=acct.get("loss_streak") or 0, paused_until=acct.get("paused_until"),
                       pause_reason=acct.get("pause_reason"), session_date=acct["session_date"],
                       session_start_equity=acct["session_start_equity"], last_tick_at=now,
                       last_check_at=acct.get("last_check_at") or now, state=state)
    store.prune_scans()
    return {"at": now.isoformat(), "regime": reg["label"], "equity_inr": round(eq, 2), "block": block,
            "events": events, "errors": errors,
            "top": sorted(((x, scores[x]["score"]) for x in scores), key=lambda kv: -kv[1])[:3]}


def _enter(asset, s, eq, usd_inr, now, cfg, acct):
    rules, a = cfg["rules"], cfg["account"]
    ask = s["book"].get("ask") or s["price"]
    entry = ask * (1 + a["slippage_pct"] / 100)
    stop = max(entry - 2 * (s["atr_1h"] or 0), entry * (1 - rules["max_stop_pct"] / 100))
    stop = min(stop, entry * (1 - rules["min_stop_pct"] / 100))
    stop_pct = (entry - stop) / entry
    if stop_pct > rules["max_stop_pct"] / 100 + 1e-9:
        return "stop would exceed the 10% limit"
    risk_inr = eq * rules["risk_per_trade_pct"] / 100
    pos_inr = risk_inr / stop_pct
    pos_inr = min(pos_inr, eq * rules["max_position_pct"] / 100, acct["cash_inr"] / (1 + a["fee_pct"] / 100))
    if pos_inr < 100:
        return "not enough cash for a position"
    fee = pos_inr * a["fee_pct"] / 100
    qty = pos_inr / (entry * usd_inr)
    target = entry + rules["reward_risk"] * (entry - stop)
    actual_risk = qty * (entry - stop) * usd_inr + fee * 2
    store.insert_trade(asset=asset, status="open", opened_at=now, qty=qty, entry_usd=entry, stop_usd=stop,
                       initial_stop_usd=stop, target_usd=target, usd_inr_entry=usd_inr, cost_inr=pos_inr + fee,
                       fees_inr=fee, risk_inr=actual_risk, score=s["score"],
                       detail={"reasons": s["reasons"], "groups": s["groups"], "agreeing": s["agreeing"],
                               "flags": s["flags"], "book": s["book"], "rsi_1h": s["rsi_1h"],
                               "stop_pct": round(stop_pct * 100, 2), "last_mark": s["price"]})
    acct["cash_inr"] -= pos_inr + fee
    return {"entry_usd": round(entry, 6), "stop_usd": round(stop, 6), "target_usd": round(target, 6),
            "size_inr": round(pos_inr, 2), "risk_inr": round(actual_risk, 2), "score": s["score"]}


# --------------------------------------------------------------------------- reporting
def stats(rows: list[dict]) -> dict:
    n = len(rows)
    wins = [r for r in rows if (r.get("pnl_inr") or 0) > 0]
    losses = [r for r in rows if (r.get("pnl_inr") or 0) <= 0]
    gw = sum(r["pnl_inr"] for r in wins)
    gl = -sum(r["pnl_inr"] for r in losses)
    rs = [r["r_multiple"] for r in rows if r.get("r_multiple") is not None]
    return {"trades": n, "wins": len(wins), "losses": len(losses),
            "win_rate_pct": round(len(wins) / n * 100, 1) if n else None,
            "net_pnl_inr": round(gw - gl, 2), "gross_win_inr": round(gw, 2), "gross_loss_inr": round(gl, 2),
            "profit_factor": round(gw / gl, 2) if gl else None,
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
            "fees_inr": round(sum(r.get("fees_inr") or 0 for r in rows), 2),
            "best": max(rows, key=lambda r: r["pnl_inr"])["asset"] + f" ₹{max(r['pnl_inr'] for r in rows):,.0f}" if rows else None,
            "worst": min(rows, key=lambda r: r["pnl_inr"])["asset"] + f" ₹{min(r['pnl_inr'] for r in rows):,.0f}" if rows else None}


def build_report(session_date: str, end_equity: float, acct: dict, cfg: dict) -> str:
    day = store.closed_trades(session_date=session_date)
    all_rows = store.closed_trades()
    start_eq = acct.get("session_start_equity") or cfg["account"]["starting_balance_inr"]
    day_start = datetime.fromisoformat(session_date).replace(tzinfo=IST)
    filtered = store.count_scans(day_start.astimezone(timezone.utc), "filtered")
    skipped = store.count_scans(day_start.astimezone(timezone.utc), "skipped")
    s_day, s_all = stats(day), stats(all_rows)
    start = cfg["account"]["starting_balance_inr"]
    body = {"session": session_date, "start_equity_inr": round(start_eq, 2), "end_equity_inr": round(end_equity, 2),
            "session_return_pct": round((end_equity / start_eq - 1) * 100, 2) if start_eq else None,
            "total_return_pct": round((end_equity / start - 1) * 100, 2),
            "peak_equity_inr": round(acct["peak_equity_inr"], 2),
            "drawdown_from_peak_pct": round((1 - end_equity / acct["peak_equity_inr"]) * 100, 2),
            "session": s_day, "all_time": s_all, "signals_filtered": filtered, "signals_skipped": skipped,
            "trades": [{k: t.get(k) for k in ("asset", "opened_at", "closed_at", "entry_usd", "exit_usd",
                                               "pnl_inr", "r_multiple", "exit_reason")} for t in day]}
    lines = [f"# Paper trading report — {session_date} (IST)", "",
             f"Equity ₹{start_eq:,.0f} → ₹{end_equity:,.0f} ({body['session_return_pct']:+.2f}%). "
             f"Since start: {body['total_return_pct']:+.2f}%. Drawdown from peak: {body['drawdown_from_peak_pct']:.2f}%.", "",
             f"Trades closed: {s_day['trades']} (won {s_day['wins']}, lost {s_day['losses']}). "
             f"Signals filtered: {filtered}; qualified but skipped: {skipped}.", ""]
    if day:
        lines += ["| Coin | Entry $ | Exit $ | P&L ₹ | R | Exit |", "|---|---|---|---|---|---|"]
        lines += [f"| {t['asset']} | {t['entry_usd']:.4g} | {t['exit_usd']:.4g} | {t['pnl_inr']:+,.0f} | "
                  f"{(t['r_multiple'] or 0):+.2f} | {t['exit_reason']} |" for t in day]
    else:
        lines.append("No trades closed this session — conditions did not meet the rules.")
    lines += ["", f"All time: {s_all['trades']} trades, win rate {s_all['win_rate_pct'] if s_all['win_rate_pct'] is not None else '—'}%, "
              f"net ₹{s_all['net_pnl_inr']:+,.0f}, profit factor {s_all['profit_factor'] or '—'}, avg R {s_all['avg_r'] if s_all['avg_r'] is not None else '—'}.",
              "", "_Simulated trades on live Coinbase prices, after fees and slippage. Not real orders._"]
    md = "\n".join(lines)
    store.save_report(session_date, body, md)
    return session_date


def dashboard() -> dict:
    cfg = load_config()
    acct = store.get_account(cfg["account"]["starting_balance_inr"])
    st = acct.get("state") or {}
    tr = store.open_trade()
    pos = None
    if tr:
        mark = st.get("mark_usd") or tr["detail"].get("last_mark")
        fx = st.get("usd_inr") or tr["usd_inr_entry"]
        value = tr["qty"] * (mark or tr["entry_usd"]) * fx
        pos = {"asset": tr["asset"], "opened_at": tr["opened_at"].isoformat(), "qty": tr["qty"],
               "entry_usd": tr["entry_usd"], "stop_usd": tr["stop_usd"], "target_usd": tr["target_usd"],
               "mark_usd": mark, "value_inr": round(value, 2), "cost_inr": round(tr["cost_inr"], 2),
               "unrealized_inr": round(value - tr["cost_inr"], 2),
               "unrealized_pct": round((value / tr["cost_inr"] - 1) * 100, 2), "score": tr["score"],
               "reasons": tr["detail"].get("reasons"), "breakeven": tr["stop_usd"] >= tr["entry_usd"]}
    closed = store.closed_trades()
    start = acct["start_inr"]
    eq = st.get("equity_inr", acct["cash_inr"])
    return {
        "account": {"start_inr": start, "cash_inr": round(acct["cash_inr"], 2), "equity_inr": eq,
                    "return_pct": round((eq / start - 1) * 100, 2), "peak_inr": round(acct["peak_equity_inr"], 2),
                    "drawdown_pct": round((1 - eq / acct["peak_equity_inr"]) * 100, 2) if acct["peak_equity_inr"] else 0,
                    "loss_streak": acct.get("loss_streak") or 0,
                    "paused_until": acct["paused_until"].isoformat() if acct.get("paused_until") else None,
                    "pause_reason": acct.get("pause_reason"), "usd_inr": st.get("usd_inr"),
                    "last_tick_at": acct["last_tick_at"].isoformat() if acct.get("last_tick_at") else None},
        "regime": st.get("regime"), "block": st.get("block"), "errors": st.get("errors"),
        "position": pos, "stats": stats(closed), "scans": store.latest_scans(),
        "trades": closed[:30], "filtered": store.recent_scans("filtered", 25),
        "curve": st.get("curve", []), "reports": [{k: r[k] for k in ("session_date", "markdown")} for r in store.list_reports(14)],
        "rules": cfg["rules"], "circuit_breakers": cfg["circuit_breakers"], "mode": "paper",
    }
