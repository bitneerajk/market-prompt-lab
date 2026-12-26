"""Rule-based trade read for an NSE stock — written from the indicators, no AI service, free.

Produces the same fields the site shows: signal, confidence, headline, plain-English
indicator notes, a pattern, an entry/stop/target plan, levels to watch and risks.
Every statement is derived from the computed numbers, so nothing is invented.
"""
from __future__ import annotations

SIGNALS = ["strong_sell", "sell", "hold", "buy", "strong_buy"]


def _r(x, n=2):
    return None if x is None else round(float(x), n)


def _rupees(x):
    return "—" if x is None else f"₹{x:,.2f}"


def _ma_text(m):
    p, s, d = m["price"], m["sma"], m["price_vs_sma_pct"]
    parts = []
    for k in ("50", "200"):
        if s.get(k):
            parts.append(f"{'above' if p > s[k] else 'below'} the {k}-day ({d[k]:+.1f}%)")
    cross = ""
    if s.get("50") and s.get("200"):
        cross = " — 50-day above 200-day (long-term uptrend)" if s["50"] > s["200"] else " — 50-day below 200-day (long-term downtrend)"
    return ("Price is " + " and ".join(parts) + cross) if parts else "Not enough history for moving averages"


def _rsi_text(r, r5):
    if r is None:
        return "RSI unavailable"
    zone = ("overbought — rallies often pause here" if r >= 70 else "strong momentum" if r >= 55 else
            "neutral" if r >= 45 else "weak momentum" if r >= 30 else "oversold — watch for a bounce")
    trend = ""
    if r5 is not None:
        trend = f", {'rising' if r > r5 + 2 else 'falling' if r < r5 - 2 else 'flat'} over 5 days"
    return f"RSI {r:.0f}: {zone}{trend}"


def _macd_text(mc):
    h, hp = mc.get("hist"), mc.get("hist_prev")
    if h is None:
        return "MACD unavailable"
    side = "above" if mc["line"] > mc["signal"] else "below"
    turn = ""
    if hp is not None:
        if hp <= 0 < h:
            turn = " — fresh bullish crossover"
        elif hp >= 0 > h:
            turn = " — fresh bearish crossover"
        elif abs(h) > abs(hp):
            turn = " — momentum strengthening"
        else:
            turn = " — momentum fading"
    return f"MACD {side} its signal line{turn}"


def _bb_text(b):
    pos, w = b.get("position_pct"), b.get("width_pct")
    if pos is None:
        return "Bollinger Bands unavailable"
    where = ("pressing the upper band" if pos >= 90 else "upper half of the bands" if pos >= 55 else
             "near the middle band" if pos >= 45 else "lower half of the bands" if pos >= 10 else "at the lower band")
    sq = " Bands are tight (squeeze) — a big move often follows." if w is not None and w < 6 else ""
    return f"Price is {where} ({pos:.0f}% of the range).{sq}"


def _vol_text(v):
    r, share = v.get("ratio"), v.get("up_day_vol_share_20d")
    if r is None:
        return "Volume unavailable"
    lvl = "well above" if r >= 1.5 else "above" if r >= 1.1 else "below" if r < 0.8 else "around"
    who = ""
    if share is not None:
        who = (" Buyers dominate: most of the last 20 days' volume came on up days." if share >= 0.58 else
               " Sellers dominate: most of the last 20 days' volume came on down days." if share <= 0.42 else
               " Up-day and down-day volume are balanced.")
    return f"Today's volume is {lvl} its 20-day average ({r:.1f}x).{who}"


def _pattern(m):
    p, sma, b = m["price"], m["sma"], m["bollinger"]
    hi52 = m["range_52w"]["high"]
    res = m.get("resistance") or []
    if hi52 and p >= hi52 * 0.995:
        return "Breaking out to a 52-week high"
    if res and p >= res[0] * 0.995 and (m["volume"].get("ratio") or 0) >= 1.3:
        return "Testing resistance on strong volume — possible breakout"
    if (b.get("width_pct") or 99) < 6:
        return "Bollinger squeeze — range contracting"
    if sma.get("50") and sma.get("200") and abs(sma["50"] / sma["200"] - 1) < 0.01:
        return "50/200-day averages converging — possible cross"
    sup = m.get("support") or []
    if sup and p <= sup[0] * 1.01:
        return "Sitting on support"
    return "none clear"


def score(m) -> tuple[int, int]:
    """Returns (score -8..+8, confidence 0-100)."""
    s = m.get("rule_score", 0)
    v = m["volume"].get("ratio") or 1
    share = m["volume"].get("up_day_vol_share_20d") or 0.5
    if share >= 0.58:
        s += 1
    elif share <= 0.42:
        s -= 1
    tr = m["trend"]
    agree = [tr["daily"], tr["weekly"], tr["monthly"]]
    if agree.count("up") == 3:
        s += 1
    elif agree.count("down") == 3:
        s -= 1
    conf = min(95, 40 + abs(s) * 7 + (8 if v >= 1.3 else 0))
    return s, int(conf)


def label(s: int) -> str:
    return "strong_buy" if s >= 5 else "buy" if s >= 2 else "hold" if s >= -1 else "sell" if s >= -4 else "strong_sell"


def plan(m, signal: str) -> dict:
    p, atr = m["price"], m.get("atr14") or 0
    sup, res = m.get("support") or [], m.get("resistance") or []
    if signal not in ("buy", "strong_buy") or not atr:
        return {"entry": None, "entry_zone": "No long entry — wait for a better setup",
                "stop_loss": None, "target": None, "risk_reward": None, "horizon": "—"}
    stop = (sup[0] - 0.5 * atr) if sup and sup[0] > p - 3 * atr else p - 2 * atr
    stop = max(stop, p * 0.9)                      # never more than 10% away
    risk = p - stop
    target = next((r for r in res if r - p >= 1.5 * risk), p + 2 * risk)
    lo, hi = p - 0.25 * atr, p + 0.1 * atr
    return {"entry": _r(p), "entry_zone": f"{lo:,.0f}–{hi:,.0f}", "stop_loss": _r(stop), "target": _r(target),
            "risk_reward": _r((target - p) / risk, 1) if risk > 0 else None, "horizon": "2–6 weeks"}


def quick_read(symbol: str, m: dict) -> dict:
    s, conf = score(m)
    sig = label(s)
    pl = plan(m, sig)
    tr = m["trend"]
    pat = _pattern(m)
    words = {"strong_buy": "Strong uptrend", "buy": "Bullish setup", "hold": "No clear edge",
             "sell": "Weakening trend", "strong_sell": "Downtrend in force"}[sig]
    headline = f"{words}: {tr['daily']} daily, {tr['weekly']} weekly" + (f", {pat.lower()}" if pat != "none clear" else "")
    watch, risks = [], []
    if m.get("resistance"):
        watch.append(f"Resistance {_rupees(m['resistance'][0])} — a close above it opens the next leg")
    if m.get("support"):
        watch.append(f"Support {_rupees(m['support'][0])} — must hold")
    live = m.get("live") or {}
    if live.get("vwap") and live.get("last"):
        watch.append(f"Intraday: {'above' if live['last'] >= live['vwap'] else 'below'} VWAP {_rupees(live['vwap'])}")
    if live.get("delivery_pct"):
        watch.append(f"Delivery {live['delivery_pct']:.0f}% of traded volume" +
                     (" (genuine buying interest)" if live["delivery_pct"] >= 50 else ""))
    if pl["stop_loss"]:
        risks.append(f"A close below {_rupees(pl['stop_loss'])} breaks the setup")
    if (m.get("rsi14") or 50) >= 70:
        risks.append("RSI overbought — short-term pullbacks are likely")
    if (m["range_52w"].get("from_high_pct") or 0) < -20:
        risks.append(f"Still {abs(m['range_52w']['from_high_pct']):.0f}% below its 52-week high")
    if tr["weekly"] == "down" and sig in ("buy", "strong_buy"):
        risks.append("Weekly trend still down — counter-trend trade")
    if not risks:
        risks.append("Market-wide selling can override any single-stock setup")
    return {
        "signal": sig, "confidence": conf, "headline": headline[:110],
        "trend": {k: tr[k] for k in ("daily", "weekly", "monthly")},
        "indicators": {"moving_averages": _ma_text(m), "rsi": _rsi_text(m.get("rsi14"), m.get("rsi14_5d_ago")),
                       "macd": _macd_text(m["macd"]), "bollinger": _bb_text(m["bollinger"]),
                       "volume": _vol_text(m["volume"])},
        "pattern": pat, "plan": pl, "watch": watch[:4], "risks": risks[:3], "score": s,
    }
