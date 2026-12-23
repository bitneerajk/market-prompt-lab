"""Crypto paper-trader tests with a scripted feed (the live feed is Coinbase's public API)."""
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

os.environ["DATABASE_URL"] = "sqlite:///test_crypto.db"

T0 = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)   # 11:30 IST


def frame(n, step, end, start_px, drift, noise=0.002, vol_boost_last=1.0, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(end=end, periods=n, freq=step, tz="UTC")
    rets = rng.normal(drift, noise, n)
    close = start_px * np.exp(np.cumsum(rets))
    op = np.r_[close[0], close[:-1]]
    high = np.maximum(op, close) * (1 + abs(rng.normal(0, noise / 2, n)))
    low = np.minimum(op, close) * (1 - abs(rng.normal(0, noise / 2, n)))
    vol = rng.uniform(900, 1100, n)
    vol[-3:] *= vol_boost_last
    return pd.DataFrame({"Open": op, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)


class Feed:
    """Uptrend for SOL, flat/down for the rest unless told otherwise."""

    def __init__(self, now=T0, bull=("SOL",), btc_down=False, m5=None):
        self.now, self.bull, self.btc_down, self.m5 = now, set(bull), btc_down, m5
        self.calls = []

    def usd_inr(self):
        return 85.0

    def snapshot(self, asset, quote="USD"):
        up = asset in self.bull
        if asset == "BTC":
            d = -0.004 if self.btc_down else 0.001
            m = frame(300, "15min", self.now, 90000, d / 4, seed=1)
            h = frame(300, "1h", self.now, 90000, d / 2, seed=2)
            dd = frame(300, "1D", self.now, 60000, d, noise=0.01, seed=3)
        elif up:
            h = frame(300, "1h", self.now, 100, 0.0012, noise=0.006, vol_boost_last=1.8, seed=5)
            m = frame(300, "15min", self.now, 100, 0.0004, noise=0.003, seed=4)
            m[["Open", "High", "Low", "Close"]] *= h["Close"].iloc[-1] / m["Close"].iloc[-1]
            dd = frame(300, "1D", self.now, 60, 0.002, noise=0.01, seed=6)
            # make the latest 15m close the highest high in 24h (breakout)
            last = max(h["High"].iloc[-25:].max(), m["Close"].iloc[-1]) * 1.002
            m.iloc[-1, m.columns.get_loc("Close")] = last
            m.iloc[-1, m.columns.get_loc("High")] = last * 1.001
        else:
            m = frame(300, "15min", self.now, 10, -0.0004, seed=7)
            h = frame(300, "1h", self.now, 10, -0.0008, seed=8)
            dd = frame(300, "1D", self.now, 12, -0.001, noise=0.01, seed=9)
        px = m["Close"].iloc[-1]
        book = {"bids": [[px * 0.9999, 50, 1], [px * 0.995, 400, 1]],
                "asks": [[px * 1.0001, 30, 1], [px * 1.005, 100, 1]]}
        if not up and asset != "BTC":
            book = {"bids": [[px * 0.999, 10, 1]], "asks": [[px * 1.001, 100, 1]]}
        return {"product": f"{asset}-USD", "m15": m, "h1": h, "d1": dd, "book": book, "stats": {}}

    def candles(self, product, granularity, start=None):
        self.calls.append(product)
        return self.m5


@pytest.fixture(autouse=True)
def fresh():
    from engine import db
    os.environ["DATABASE_URL"] = "sqlite:///test_crypto.db"
    db._engine = None
    if os.path.exists("test_crypto.db"):
        os.remove("test_crypto.db")
    yield
    db._engine = None


def m5_bars(entry, path, start):
    idx = pd.date_range(start=start + timedelta(minutes=5), periods=len(path), freq="5min", tz="UTC")
    rows = [{"Open": o, "High": h, "Low": l, "Close": c, "Volume": 1} for o, h, l, c in path]
    return pd.DataFrame(rows, index=idx)


def test_entry_sizing_and_logging():
    from engine.crypto import store, trader
    cfg = trader.load_config()
    r = trader.tick(Feed(), cfg, force=True, now=T0)
    assert r["regime"] in ("risk-on", "mixed")
    ent = [e for e in r["events"] if "entered" in e]
    assert ent and ent[0]["entered"] == "SOL" and ent[0]["score"] > 70
    t = store.open_trade()
    stop_pct = (t["entry_usd"] - t["stop_usd"]) / t["entry_usd"] * 100
    assert 1.0 <= stop_pct <= 10.0
    assert t["target_usd"] == pytest.approx(t["entry_usd"] + 2 * (t["entry_usd"] - t["stop_usd"]))
    # risk ≈ 1% of ₹1,00,000 (plus fees), never more than ~1.3%
    assert 900 <= t["risk_inr"] <= 1300
    assert t["cost_inr"] <= 50_000 * 1.001 + 0.01  # 50% position cap (+ entry fee)
    # every other asset logged as filtered with a reason
    scans = store.latest_scans()
    assert len(scans) == 8 and sum(s["decision"] == "filtered" for s in scans) == 7
    assert all(s["reason"] for s in scans)


def test_target_exit_profit_and_stats():
    from engine.crypto import store, trader
    cfg = trader.load_config()
    trader.tick(Feed(), cfg, force=True, now=T0)
    t = store.open_trade()
    e, tgt = t["entry_usd"], t["target_usd"]
    path = [(e, e * 1.01, e * 0.999, e * 1.005), (e * 1.005, tgt * 1.001, e * 1.004, tgt)]
    feed = Feed(now=T0 + timedelta(minutes=30), bull=(), m5=m5_bars(e, path, T0))
    r = trader.tick(feed, cfg, force=True, now=T0 + timedelta(minutes=30))
    closed = [x for x in r["events"] if x.get("reason") == "target"]
    assert closed and closed[0]["pnl_inr"] > 0 and closed[0]["r"] > 1.5
    d = trader.dashboard()
    assert d["stats"]["wins"] == 1 and d["stats"]["win_rate_pct"] == 100.0
    assert d["position"] is None and d["account"]["equity_inr"] > 100_000


def test_stop_first_when_candle_hits_both_and_loss_streak_pause():
    from engine.crypto import store, trader
    cfg = trader.load_config()
    now = T0
    for i in range(3):
        trader.tick(Feed(now=now), cfg, force=True, now=now)
        t = store.open_trade()
        assert t, f"no entry on round {i}"
        e, s, tgt = t["entry_usd"], t["stop_usd"], t["target_usd"]
        path = [(e, tgt * 1.01, s * 0.99, e)]  # touches both: must count as a loss
        now = now + timedelta(minutes=30)
        r = trader.tick(Feed(now=now, bull=(), m5=m5_bars(e, path, now - timedelta(minutes=30))), cfg, force=True, now=now)
        assert any(x.get("reason") == "stop" for x in r["events"])
    acct = store.get_account(100000)
    assert acct["loss_streak"] == 3 and acct["paused_until"] > now
    r = trader.tick(Feed(now=now + timedelta(minutes=30)), cfg, force=True, now=now + timedelta(minutes=30))
    assert not any("entered" in e for e in r["events"]) and r["block"].startswith("paused")
    # equity drop ≈ 3 x 1% risk, never a 10% hit
    assert 96_000 < acct["cash_inr"] < 98_000


def test_breakeven_then_stopped_flat():
    from engine.crypto import store, trader
    cfg = trader.load_config()
    trader.tick(Feed(), cfg, force=True, now=T0)
    t = store.open_trade()
    e, s = t["entry_usd"], t["stop_usd"]
    one_r = e + (e - s)
    path = [(e, one_r * 1.001, e * 1.001, one_r), (one_r, one_r, e * 0.998, e * 0.999)]
    r = trader.tick(Feed(now=T0 + timedelta(minutes=30), bull=(), m5=m5_bars(e, path, T0)), cfg, force=True,
                    now=T0 + timedelta(minutes=30))
    ev = [x for x in r["events"] if "reason" in x][0]
    assert ev["reason"] == "breakeven stop" and abs(ev["pnl_inr"]) < 200  # only fees/slippage


def test_risk_off_stays_in_cash():
    from engine.crypto import store, trader
    r = trader.tick(Feed(btc_down=True), trader.load_config(), force=True, now=T0)
    assert r["regime"] == "risk-off" and not any("entered" in e for e in r["events"])
    assert store.open_trade() is None


def test_session_report_and_no_fabrication():
    from engine.crypto import store, trader
    cfg = trader.load_config()
    trader.tick(Feed(bull=()), cfg, force=True, now=T0)
    nxt = T0 + timedelta(days=1)
    r = trader.tick(Feed(now=nxt, bull=()), cfg, force=True, now=nxt)
    assert any("report" in e for e in r["events"])
    rep = store.list_reports()[0]
    assert rep["session_date"] == "2026-12-23"
    assert rep["body"]["session"]["trades"] == 0 and "No trades closed" in rep["markdown"]


def test_threshold_is_strictly_above():
    from engine.crypto import score
    s = {"score": 70, "agreeing": ["trend", "momentum", "volume"], "flags": []}
    assert score.qualifies(s, {"min_score": 70, "min_groups": 3})[0] is False
    s["score"] = 71
    assert score.qualifies(s, {"min_score": 70, "min_groups": 3})[0] is True


def test_coinbase_candle_parsing():
    from engine.crypto.data import candles_frame
    df = candles_frame([[1700003600, 9, 12, 10, 11, 5], [1700000000, 8, 11, 9, 10, 4]])
    assert list(df["Close"]) == [10, 11] and df.index.is_monotonic_increasing
