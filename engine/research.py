"""Daily pre-market note per stock, built from NSE's own free disclosures (no AI, no paid data).

Sources: corporate announcements (last 7 days), forthcoming board meetings (results dates),
forthcoming corporate actions (dividends, bonus, splits), shareholding pattern (promoter
holding trend), plus the technical read from analyst.py.
"""
from __future__ import annotations

from datetime import timedelta

from . import analyst
from .market import ist_now


def gather(nse, symbol: str) -> dict:
    """Fetch NSE disclosures for one symbol. Each part is optional; failures are noted, not fatal."""
    out, errors = {}, []
    today = ist_now().date()
    calls = {
        "announcements": lambda: nse.announcements(symbol=symbol, from_date=today - timedelta(days=7), to_date=today),
        "board_meetings": lambda: nse.board_meetings(symbol=symbol),
        "actions": lambda: nse.actions(symbol=symbol),
        "shareholding": lambda: nse.shareholding(symbol),
    }
    for k, fn in calls.items():
        try:
            out[k] = fn() or []
        except Exception as e:
            out[k] = []
            errors.append(f"{k}: {type(e).__name__}")
    out["errors"] = errors
    return out


def _clip(s, n=220):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def note(symbol: str, m: dict, ev: dict | None) -> dict:
    ev = ev or {}
    read = analyst.quick_read(symbol, m)
    verdict = {"strong_buy": "Bullish", "buy": "Bullish", "hold": "Neutral",
               "sell": "Bearish", "strong_sell": "Bearish"}[read["signal"]]
    p = read["plan"]
    L = [f"**Verdict: {verdict} ({read['confidence']}% confidence)** — {read['headline']}", ""]
    sources = []

    L.append("## Upcoming events")
    bm = ev.get("board_meetings") or []
    ac = ev.get("actions") or []
    if bm or ac:
        for b in bm[:3]:
            L.append(f"- **{b.get('bm_date', '')}** board meeting: {_clip(b.get('bm_purpose'), 180)}")
            if str(b.get("attachment", "")).startswith("https://"):
                sources.append({"url": b["attachment"], "title": f"{symbol} board meeting notice"})
        for a in ac[:3]:
            L.append(f"- **Ex-date {a.get('exDate', '')}**: {a.get('subject', '')}")
    else:
        L.append("- No board meetings or corporate actions announced.")

    L += ["", "## Recent announcements (7 days)"]
    an = ev.get("announcements") or []
    if an:
        for a in an[:5]:
            L.append(f"- {a.get('an_dt', '')[:11]} — **{a.get('desc', '')}**: {_clip(a.get('attchmntText'))}")
            if str(a.get("attchmntFile", "")).startswith("https://"):
                sources.append({"url": a["attchmntFile"], "title": f"{symbol}: {a.get('desc', 'filing')} ({a.get('an_dt', '')[:11]})"})
    else:
        L.append("- No filings in the last 7 days.")

    sh = ev.get("shareholding") or []
    if sh:
        L += ["", "## Ownership"]
        try:
            cur = float(sh[0]["pr_and_prgrp"])
            line = f"- Promoter holding {cur:.2f}% as of {sh[0].get('date', '')}"
            if len(sh) > 1:
                prev = float(sh[1]["pr_and_prgrp"])
                ch = cur - prev
                line += f" ({ch:+.2f} pts vs {sh[1].get('date', '')}" + (
                    ", promoters buying)" if ch > 0.05 else ", promoters selling)" if ch < -0.05 else ", unchanged)")
            L.append(line)
            L.append(f"- Public holding {float(sh[0]['public_val']):.2f}%")
        except (KeyError, ValueError, TypeError):
            L.append("- Shareholding data could not be read.")

    ind = read["indicators"]
    L += ["", "## Technical picture",
          f"- Trend: daily **{m['trend']['daily']}**, weekly **{m['trend']['weekly']}**, monthly **{m['trend']['monthly']}**",
          f"- {ind['moving_averages']}", f"- {ind['rsi']}", f"- {ind['macd']}", f"- {ind['bollinger']}", f"- {ind['volume']}",
          f"- Pattern: {read['pattern']}", "", "## Trade plan"]
    if p["entry"]:
        L += ["| Entry zone | Stop-loss | Target | Risk:reward |", "|---|---|---|---|",
              f"| {p['entry_zone']} | ₹{p['stop_loss']:,.2f} | ₹{p['target']:,.2f} | {p['risk_reward']} |"]
    else:
        L.append(f"- {p['entry_zone']}")
    L += ["", "## Risks"] + [f"- {r}" for r in read["risks"]]
    if ev.get("errors"):
        L += ["", f"_Some NSE data could not be fetched: {', '.join(ev['errors'])}._"]
    L += ["", f"_Prices as of {m['as_of']} from nseindia.com. Rule-based research, not investment advice._"]
    sources.append({"url": f"https://www.nseindia.com/get-quotes/equity?symbol={symbol}", "title": f"{symbol} on NSE"})
    return {"markdown": "\n".join(L), "verdict": verdict, "sources": sources[:10]}
