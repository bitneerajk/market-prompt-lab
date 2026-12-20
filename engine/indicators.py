"""Technical indicators computed from OHLCV data (pandas only, no TA library)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _r(x, n=2):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, n)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def macd(close: pd.Series, fast=12, slow=26, sig=9):
    line = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    signal = line.ewm(span=sig, adjust=False).mean()
    return line, signal, line - signal


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _trend(close: pd.Series, n: int) -> str:
    if len(close) < n + 3:
        return "not enough data"
    ma = close.rolling(n).mean()
    slope = ma.iloc[-1] - ma.iloc[-4]
    above = close.iloc[-1] > ma.iloc[-1]
    if above and slope > 0:
        return "up"
    if not above and slope < 0:
        return "down"
    return "sideways"


def swing_levels(df: pd.DataFrame, price: float, lookback: int = 160, w: int = 5):
    d = df.tail(lookback)
    hi, lo = d["High"].values, d["Low"].values
    highs, lows = [], []
    for i in range(w, len(d) - w):
        if hi[i] == hi[i - w:i + w + 1].max():
            highs.append(hi[i])
        if lo[i] == lo[i - w:i + w + 1].min():
            lows.append(lo[i])

    def cluster(levels):
        out = []
        for v in sorted(levels):
            if out and abs(v - out[-1]) / out[-1] < 0.012:
                out[-1] = (out[-1] + v) / 2
            else:
                out.append(v)
        return out

    sup = [x for x in cluster(lows + highs) if x < price * 0.997]
    res = [x for x in cluster(highs + lows) if x > price * 1.003]
    return [_r(x) for x in sorted(sup, reverse=True)[:3]], [_r(x) for x in sorted(res)[:3]]


def compute(daily: pd.DataFrame, live: dict | None = None) -> dict:
    """Return a JSON-friendly dict of indicators for the latest bar."""
    df = daily.dropna(subset=["Close"]).copy()
    c = df["Close"]
    price = float(c.iloc[-1])
    prev = float(c.iloc[-2]) if len(c) > 1 else price

    sma = {n: c.rolling(n).mean().iloc[-1] for n in (20, 50, 100, 200)}
    r = rsi(c)
    ml, ms, mh = macd(c)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std()
    bb_up, bb_lo = mid + 2 * sd, mid - 2 * sd
    a = atr(df)
    vol = df["Volume"]
    vol_avg = vol.iloc[-21:-1].mean() if len(vol) > 21 else vol.mean()

    y = df.tail(252)
    six = df.tail(126)
    sh, sl = float(six["High"].max()), float(six["Low"].min())
    fib = {f"{int(k*1000)/10}%": _r(sh - (sh - sl) * k) for k in (0.236, 0.382, 0.5, 0.618, 0.786)}
    sup, res = swing_levels(df, price)

    weekly = c.resample("W").last().dropna()
    monthly = c.resample("ME").last().dropna()

    bbw = (bb_up.iloc[-1] - bb_lo.iloc[-1])
    out = {
        "as_of": str(df.index[-1].date()),
        "price": _r(price),
        "change_pct": _r((price / prev - 1) * 100),
        "trend": {"daily": _trend(c, 50), "weekly": _trend(weekly, 10), "monthly": _trend(monthly, 10)},
        "sma": {str(k): _r(v) for k, v in sma.items()},
        "price_vs_sma_pct": {str(k): _r((price / v - 1) * 100) if v and not math.isnan(v) else None for k, v in sma.items()},
        "rsi14": _r(r.iloc[-1], 1),
        "rsi14_5d_ago": _r(r.iloc[-6], 1) if len(r) > 6 else None,
        "macd": {"line": _r(ml.iloc[-1]), "signal": _r(ms.iloc[-1]), "hist": _r(mh.iloc[-1]),
                 "hist_prev": _r(mh.iloc[-2]) if len(mh) > 1 else None},
        "bollinger": {"upper": _r(bb_up.iloc[-1]), "middle": _r(mid.iloc[-1]), "lower": _r(bb_lo.iloc[-1]),
                      "position_pct": _r((price - bb_lo.iloc[-1]) / bbw * 100, 1) if bbw else None,
                      "width_pct": _r(bbw / mid.iloc[-1] * 100) if mid.iloc[-1] else None},
        "atr14": _r(a.iloc[-1]),
        "atr_pct": _r(a.iloc[-1] / price * 100),
        "volume": {"last": int(vol.iloc[-1]) if not math.isnan(vol.iloc[-1]) else None,
                   "avg20": int(vol_avg) if vol_avg and not math.isnan(vol_avg) else None,
                   "ratio": _r(vol.iloc[-1] / vol_avg) if vol_avg else None,
                   "up_day_vol_share_20d": _r(_updown_share(df.tail(20)), 2)},
        "range_52w": {"high": _r(y["High"].max()), "low": _r(y["Low"].min()),
                      "from_high_pct": _r((price / y["High"].max() - 1) * 100)},
        "support": sup,
        "resistance": res,
        "fibonacci_6m": {"swing_high": _r(sh), "swing_low": _r(sl), "levels": fib},
        "returns_pct": {k: _r((price / float(c.iloc[-n - 1]) - 1) * 100) if len(c) > n else None
                        for k, n in (("1w", 5), ("1m", 21), ("3m", 63), ("6m", 126), ("1y", 250))},
    }
    if live:
        out["live"] = live  # NSE quote: VWAP, delivery %, order-book buy/sell split
    if daily.attrs.get("adjustments"):
        out["bonus_split_adjustments"] = daily.attrs["adjustments"]
    out["rule_score"], out["rule_signal"] = rule_signal(out)
    return out


def _updown_share(d: pd.DataFrame):
    up = d["Close"] > d["Close"].shift()
    tot = d["Volume"].sum()
    return float(d.loc[up, "Volume"].sum() / tot) if tot else None


def rule_signal(m: dict):
    """Simple transparent score used when Claude is unavailable, and as a cross-check."""
    s = 0
    p, sma = m["price"], m["sma"]
    for k, w in (("50", 1), ("200", 1)):
        if sma.get(k):
            s += w if p > sma[k] else -w
    if sma.get("50") and sma.get("200"):
        s += 1 if sma["50"] > sma["200"] else -1
    h = m["macd"]["hist"]
    if h is not None:
        s += 1 if h > 0 else -1
    rs = m["rsi14"] or 50
    if rs > 75:
        s -= 1
    elif rs < 30:
        s += 1
    elif 50 <= rs <= 70:
        s += 1
    elif rs < 45:
        s -= 1
    label = ("strong_buy" if s >= 4 else "buy" if s >= 2 else "hold" if s >= -1
             else "sell" if s >= -3 else "strong_sell")
    return s, label
