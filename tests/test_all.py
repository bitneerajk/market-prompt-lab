import json
import os
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

os.environ["DATABASE_URL"] = "sqlite:///test.db"


def fake_daily(n=400, seed=1, trend=0.0008):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    close = 1000 * np.exp(np.cumsum(rng.normal(trend, 0.015, n)))
    high = close * (1 + rng.uniform(0, 0.015, n))
    low = close * (1 - rng.uniform(0, 0.015, n))
    op = close * (1 + rng.normal(0, 0.005, n))
    vol = rng.integers(1_000_000, 5_000_000, n)
    return pd.DataFrame({"Open": op, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)


SAMPLE_EVENTS = {
    "announcements": [{"desc": "Outcome of Board Meeting", "an_dt": "24-Dec-2026 18:01:00",
                       "attchmntText": "Board approved interim dividend of Rs 5 per share.",
                       "attchmntFile": "https://nsearchives.nseindia.com/corporate/X.pdf"}],
    "board_meetings": [{"bm_date": "16-Jan-2027", "bm_purpose": "To consider quarterly results", "attachment": ""}],
    "actions": [{"subject": "Interim Dividend - Rs 5 Per Share", "exDate": "02-Jan-2027"}],
    "shareholding": [{"date": "30-SEP-2026", "pr_and_prgrp": "50.30", "public_val": "49.70"},
                     {"date": "30-JUN-2026", "pr_and_prgrp": "50.10", "public_val": "49.90"}],
    "errors": [],
}


@pytest.fixture(autouse=True)
def fresh_db():
    from engine import db
    os.environ["DATABASE_URL"] = "sqlite:///test.db"
    db._engine = None
    if os.path.exists("test.db"):
        db._engine = None
        os.remove("test.db")
    yield


def test_indicators_shape():
    from engine import indicators
    m = indicators.compute(fake_daily())
    for k in ("price", "rsi14", "macd", "bollinger", "sma", "support", "resistance", "fibonacci_6m", "rule_signal"):
        assert k in m
    assert 0 <= m["rsi14"] <= 100
    assert all(s < m["price"] for s in m["support"])
    assert all(r > m["price"] for r in m["resistance"])
    json.dumps(m)  # must be JSON-safe


def test_analyst_read_is_complete_and_consistent():
    from engine import analyst, indicators
    for seed, trend in ((1, 0.002), (2, -0.002), (3, 0.0)):
        m = indicators.compute(fake_daily(seed=seed, trend=trend))
        a = analyst.quick_read("TEST", m)
        assert a["signal"] in analyst.SIGNALS and 0 <= a["confidence"] <= 100
        assert all(a["indicators"][k] for k in ("moving_averages", "rsi", "macd", "bollinger", "volume"))
        p = a["plan"]
        if a["signal"] in ("buy", "strong_buy"):
            assert p["stop_loss"] < p["entry"] < p["target"]
            assert (p["entry"] - p["stop_loss"]) / p["entry"] <= 0.1001
        else:
            assert p["entry"] is None


def test_quick_and_deep_runs_and_api():
    from engine import run as runner
    cfg = runner.load_config()
    fetch = lambda t: (fake_daily(seed=sum(map(ord, t)) % 100, trend=0.002), None)

    r = runner.run("quick", cfg, force=True, fetch=fetch)
    assert r["status"] == "ok" and r["ok"] == len(cfg["symbols"])
    r = runner.run("deep", cfg, force=True, fetch=fetch, events=lambda s: SAMPLE_EVENTS)
    assert r["status"] == "ok"

    from fastapi.testclient import TestClient
    from api.main import app
    c = TestClient(app)
    d = c.get("/api/latest").json()
    assert len(d["quick"]) == len(cfg["symbols"])
    assert d["quick"][0]["source"] == "rules" and d["quick"][0]["analysis"]["headline"]
    note = d["deep"][0]["analysis"]
    assert note["verdict"] in ("Bullish", "Neutral", "Bearish")
    assert "16-Jan-2027" in note["markdown"] and "promoters buying" in note["markdown"]
    assert note["sources"][0]["url"].startswith("https://nsearchives")
    assert d["last_run"]["mode"] == "deep"
    h = c.get("/api/history/reliance?mode=quick").json()
    assert h and h[0]["symbol"] == "RELIANCE"


def test_access_key(monkeypatch):
    monkeypatch.setenv("ACCESS_KEY", "s3cret")
    from fastapi.testclient import TestClient
    from api.main import app
    c = TestClient(app)
    assert c.get("/api/latest").status_code == 401
    assert c.get("/api/latest", headers={"X-Access-Key": "s3cret"}).status_code == 200
    assert c.get("/health").status_code == 200


def test_holiday_skip():
    from engine import run as runner
    cfg = runner.load_config()
    old = fake_daily().iloc[:-5]  # last bar is days ago
    r = runner.run("quick", cfg, force=False, fetch=lambda t: (old, None))
    assert r["ok"] == 0 and "Market closed" in r["notes"][0]


def test_deep_once_a_day():
    from engine import run as runner
    cfg = runner.load_config()
    fetch = lambda t: (fake_daily(), None)
    assert runner.run("deep", cfg, fetch=fetch)["status"] == "ok"
    assert "skipped" in runner.run("deep", cfg, fetch=fetch)


def nse_rows():
    """Rows shaped like NSE's getHistoricalTradeData response, with a 1:1 bonus on day 4."""
    closes = [1800, 1820, 1810, 905, 915]
    prev = [1790, 1800, 1820, 905, 905]   # NSE adjusts prev close on the ex-date
    days = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    return [{"CH_SYMBOL": "HDFCBANK", "CH_SERIES": "EQ", "CH_TIMESTAMP": d, "CH_OPENING_PRICE": c,
             "CH_TRADE_HIGH_PRICE": c + 10, "CH_TRADE_LOW_PRICE": c - 10, "CH_CLOSING_PRICE": c,
             "CH_PREVIOUS_CLS_PRICE": p, "CH_TOT_TRADED_QTY": 1000} for d, c, p in zip(days, closes, prev)]


def test_nse_history_bonus_adjusted():
    from engine.market import history_frame
    df = history_frame(nse_rows())
    assert list(df["Close"].round(1)) == [900, 910, 905, 905, 915]
    assert df["Volume"].iloc[0] == 2000
    assert df.attrs["adjustments"][0]["date"] == "2026-12-17"


def test_nse_live_quote_merge():
    from engine.market import history_frame, merge_live
    q = {"lastUpdateTime": "18-Dec-2026 15:30:00",
         "metaData": {"open": 906, "dayHigh": 920, "dayLow": 900, "previousClose": 905, "averagePrice": 912, "pChange": 1.1},
         "tradeInfo": {"totalTradedVolume": 5000, "deliveryToTradedQuantity": 55.2},
         "orderBook": {"lastPrice": 916, "perBuyQty": 54.0, "perSellQty": 46.0}}
    df, live = merge_live(history_frame(nse_rows()), q)
    assert df["Close"].iloc[-1] == 916 and len(df) == 5
    assert live["vwap"] == 912 and live["date"] == "2026-12-18"


def test_tick_endpoint(monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from api import main
    from engine import run as runner
    from tests.test_all import fake_daily
    real = runner.run
    monkeypatch.setattr(runner, "run", lambda mode, cfg, force=False: real(mode, cfg, force=force, fetch=lambda t: (fake_daily(), None)))
    monkeypatch.setenv("ACCESS_KEY", "k")
    c = TestClient(main.app)
    assert c.post("/api/tick").json()["started"] is False  # off by default: NSE runs on the laptop
    monkeypatch.setenv("NSE_ON_SERVER", "1")
    assert c.post("/api/tick?force=true").status_code == 401
    r = c.post("/api/tick?force=true&mode=quick", headers={"X-Access-Key": "k"}).json()
    assert r["started"] is True
    for _ in range(50):
        if not main._state["running"]:
            break
        time.sleep(0.1)
    assert main._state["last"]["status"] == "ok"
    again = c.post("/api/tick?force=true&mode=quick", headers={"X-Access-Key": "k"}).json()
    assert again["started"] is False


def test_local_loop_schedule():
    from datetime import datetime
    from engine.local_loop import next_wake
    from engine.market import IST
    assert next_wake(datetime(2026, 12, 28, 10, 20, tzinfo=IST)) // 60 == 25      # -> 10:45
    assert next_wake(datetime(2026, 12, 28, 10, 50, tzinfo=IST)) // 60 == 25      # -> 11:15
    assert 60 * 60 * 16.5 <= next_wake(datetime(2026, 12, 28, 16, 0, tzinfo=IST)) < 60 * 60 * 16.5 + 60  # -> 08:30 next day
    sat = next_wake(datetime(2026, 12, 26, 12, 0, tzinfo=IST))
    assert 60 * 60 * 44 < sat < 60 * 60 * 45                                       # Sat noon -> Mon 08:30
