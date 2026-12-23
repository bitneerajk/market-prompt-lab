"""Confidence score 0-100 for a long spot entry, built from independent indicator groups.

Groups (points): trend 25, momentum 20, volume 20, structure 20, order book 10, relative strength 5.
A group "agrees" when it earns at least 60% of its points. A trade needs a score above the
threshold AND at least `min_groups` agreeing groups, one of which must be trend.
Spot only means long only: a bearish read is a reason to stay in cash, not to short.
"""
from __future__ import annotations

import math

import pandas as pd

from ..indicators import atr, macd, rsi

GROUP_MAX = {"trend": 25, "momentum": 20, "volume": 20, "structure": 20, "book": 10, "relative": 5}


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _f(x, n=4):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, n)


def book_metrics(book: dict, band_pct: float = 1.0) -> dict:
    bids = [(float(p), float(s)) for p, s, *_ in book.get("bids", [])]
    asks = [(float(p), float(s)) for p, s, *_ in book.get("asks", [])]
    if not bids or not asks:
        return {"spread_pct": None, "imbalance": None, "bid": None, "ask": None}
    bid, ask = bids[0][0], asks[0][0]
    mid = (bid + ask) / 2
    lo, hi = mid * (1 - band_pct / 100), mid * (1 + band_pct / 100)
    bid_depth = sum(p * s for p, s in bids if p >= lo)
    ask_depth = sum(p * s for p, s in asks if p <= hi)
    return {"bid": bid, "ask": ask, "spread_pct": _f((ask - bid) / mid * 100),
            "bid_depth_usd": _f(bid_depth, 0), "ask_depth_usd": _f(ask_depth, 0),
            "imbalance": _f(bid_depth / ask_depth, 3) if ask_depth else None}


def levels(h1: pd.DataFrame, price: float, w: int = 3, lookback: int = 120):
    d = h1.tail(lookback)
    hi, lo = d["High"].values, d["Low"].values
    res, sup = [], []
    for i in range(w, len(d) - w):
        if hi[i] == hi[i - w:i + w + 1].max() and hi[i] > price:
            res.append(hi[i])
        if lo[i] == lo[i - w:i + w + 1].min() and lo[i] < price:
            sup.append(lo[i])
    return (max(sup) if sup else None), (min(res) if res else None)


def score_asset(snap: dict, btc_ret_24h: float | None, rules: dict) -> dict:
    m15, h1, d1 = snap["m15"], snap["h1"], snap["d1"]
    c15, c1, cd = m15["Close"], h1["Close"], d1["Close"]
    price = float(c15.iloc[-1])
    pts = {k: 0.0 for k in GROUP_MAX}
    why: list[str] = []
    flags: list[str] = []

    # 1. Trend across three timeframes
    e50d = ema(cd, 50).iloc[-1]
    e20h, e50h = ema(c1, 20).iloc[-1], ema(c1, 50).iloc[-1]
    e20m = ema(c15, 20).iloc[-1]
    if cd.iloc[-1] > e50d:
        pts["trend"] += 8; why.append("daily above 50-EMA")
    if e20h > e50h:
        pts["trend"] += 9; why.append("1h 20-EMA above 50-EMA")
    if price > e20m:
        pts["trend"] += 8; why.append("15m above 20-EMA")

    # 2. Momentum
    r1 = rsi(c1).iloc[-1]
    r15 = rsi(c15).iloc[-1]
    rd = rsi(cd).iloc[-1]
    _, _, hist = macd(c1)
    if 50 <= r1 <= 70:
        pts["momentum"] += 8; why.append(f"1h RSI {r1:.0f} (healthy)")
    elif r1 > 75:
        flags.append(f"1h RSI {r1:.0f} overbought")
    if hist.iloc[-1] > 0 and hist.iloc[-1] > hist.iloc[-2]:
        pts["momentum"] += 7; why.append("1h MACD rising above zero")
    if r15 > 50:
        pts["momentum"] += 5

    # 3. Volume / participation
    v = h1["Volume"]
    rel_vol = v.iloc[-3:].mean() / v.iloc[-23:-3].mean() if v.iloc[-23:-3].mean() else 0
    up = (c1.diff() > 0).astype(int) * 2 - 1
    obv = (up * v).cumsum()
    obv_slope = obv.iloc[-1] - obv.iloc[-21]
    if rel_vol >= 1.3:
        pts["volume"] += 10; why.append(f"volume {rel_vol:.1f}x normal")
    elif rel_vol >= 1.0:
        pts["volume"] += 4
    if obv_slope > 0:
        pts["volume"] += 10; why.append("buyers in control (OBV rising)")

    # 4. Structure: breakout or support bounce, and room to the next resistance
    a1 = atr(h1).iloc[-1]
    prior_high = h1["High"].iloc[-25:-1].max()
    sup, res = levels(h1, price)
    breakout = price > prior_high
    bounce = sup is not None and 0 <= (price - sup) / price <= 0.015 and price > e20m
    if breakout:
        pts["structure"] += 12; why.append("breaking the 24h high")
    elif bounce:
        pts["structure"] += 8; why.append("bouncing off 1h support")
    stop_dist = min(2 * a1, price * rules["max_stop_pct"] / 100)
    stop_dist = max(stop_dist, price * rules["min_stop_pct"] / 100)
    room = (res - price) if res else None
    if room is None or room >= rules["reward_risk"] * stop_dist * 0.75:
        pts["structure"] += 8
    else:
        flags.append("resistance too close for a 2R target")

    # 5. Order book liquidity
    bm = book_metrics(snap["book"])
    if bm["spread_pct"] is not None and bm["spread_pct"] < 0.1:
        pts["book"] += 4
    if bm["imbalance"] is not None and bm["imbalance"] >= 1.0:
        pts["book"] += 6; why.append(f"more bids than asks within 1% ({bm['imbalance']:.2f}x)")

    # 6. Relative strength vs BTC over 24h
    ret24 = (price / float(c1.iloc[-25]) - 1) * 100 if len(c1) > 25 else 0.0
    if btc_ret_24h is None:  # BTC itself
        if ret24 > 0:
            pts["relative"] += 5
    elif ret24 > btc_ret_24h:
        pts["relative"] += 5; why.append("stronger than BTC today")

    score = sum(pts.values())
    if rd > 80:
        score -= 10; flags.append(f"daily RSI {rd:.0f} stretched")
    if ret24 > rules["chase_limit_24h_pct"]:
        score -= 15; flags.append(f"already up {ret24:.1f}% in 24h (chasing)")
    score = max(0, min(100, round(score)))
    agreeing = [g for g, p in pts.items() if p >= 0.6 * GROUP_MAX[g]]

    return {
        "price": _f(price, 6), "score": score, "groups": {g: round(p, 1) for g, p in pts.items()},
        "agreeing": agreeing, "reasons": why, "flags": flags,
        "ret_24h_pct": _f(ret24, 2), "rsi_1h": _f(r1, 1), "rsi_15m": _f(r15, 1), "rsi_1d": _f(rd, 1),
        "atr_1h": _f(a1, 6), "atr_1h_pct": _f(a1 / price * 100, 2), "rel_volume": _f(rel_vol, 2),
        "support": _f(sup, 6), "resistance": _f(res, 6), "book": bm,
        "trend_1d": "up" if cd.iloc[-1] > e50d else "down", "trend_1h": "up" if e20h > e50h else "down",
        "as_of": str(m15.index[-1]),
    }


def regime(btc: dict, rules: dict) -> dict:
    """Market-wide filter from BTC. Risk-off or wild volatility means stay in cash."""
    if btc["trend_1d"] == "down" and btc["trend_1h"] == "down":
        return {"ok": False, "label": "risk-off", "why": "BTC below its daily 50-EMA and falling on 1h"}
    if (btc.get("atr_1h_pct") or 0) > rules["btc_volatility_1h_atr_pct"]:
        return {"ok": False, "label": "volatile", "why": f"BTC 1h ATR {btc['atr_1h_pct']}% — too wild"}
    if btc["trend_1d"] == "up" and btc["trend_1h"] == "up":
        return {"ok": True, "label": "risk-on", "why": "BTC trending up on daily and 1h"}
    return {"ok": True, "label": "mixed", "why": "BTC trends disagree across timeframes"}


def qualifies(s: dict, rules: dict) -> tuple[bool, str]:
    if s["score"] <= rules["min_score"]:
        return False, f"score {s['score']} not above {rules['min_score']}"
    if "trend" not in s["agreeing"]:
        return False, "trend group does not agree"
    if len(s["agreeing"]) < rules["min_groups"]:
        return False, f"only {len(s['agreeing'])} indicator groups agree"
    if any("resistance too close" in f for f in s["flags"]):
        return False, "resistance too close for a 2R target"
    return True, "qualified"
