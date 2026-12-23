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


class FakeClient:
    """Stands in for anthropic.Anthropic()."""

    def __init__(self):
        self.messages = self
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        if kw.get("tools"):
            return SimpleNamespace(stop_reason="end_turn", content=[
                SimpleNamespace(type="web_search_tool_result",
                                content=[SimpleNamespace(url="https://example.com/a", title="News A")]),
                SimpleNamespace(type="text", text="**Verdict: Bullish (65%)**\n\n## Key news\nSample.",
                                citations=None)])
        body = {"signal": "Buy", "confidence": 71, "headline": "Uptrend intact above 50-day average",
                "plan": {"entry": 1010, "stop_loss": 980, "target": 1080, "risk_reward": 2.3},
                "watch": ["1050 resistance"], "risks": ["Close below 980"]}
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text="```json\n" + json.dumps(body) + "\n```")])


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


def test_parse_json_variants():
    from engine.llm import normalise, parse_json
    assert parse_json('Here: {"signal":"buy"} done')["signal"] == "buy"
    assert normalise({"signal": "Strong Buy", "confidence": "140"}) == {"signal": "strong_buy", "confidence": 100}
    assert normalise({"signal": "moon"})["signal"] == "hold"


def test_quick_and_deep_runs_and_api():
    from engine import run as runner
    cfg = runner.load_config()
    client = FakeClient()
    fetch = lambda t: (fake_daily(seed=hash(t) % 100), None)

    r = runner.run("quick", cfg, force=True, fetch=fetch, client=client)
    assert r["status"] == "ok" and r["ok"] == len(cfg["symbols"])
    r = runner.run("deep", cfg, force=True, fetch=fetch, client=client)
    assert r["status"] == "ok"

    from fastapi.testclient import TestClient
    from api.main import app
    c = TestClient(app)
    d = c.get("/api/latest").json()
    assert len(d["quick"]) == len(cfg["symbols"])
    assert d["quick"][0]["signal"] == "buy" and d["quick"][0]["source"] == "claude"
    assert d["deep"][0]["analysis"]["verdict"] == "Bullish"
    assert d["deep"][0]["analysis"]["sources"][0]["url"] == "https://example.com/a"
    assert d["last_run"]["mode"] == "deep"
    h = c.get("/api/history/reliance?mode=quick").json()
    assert h and h[0]["symbol"] == "RELIANCE"


def test_rules_fallback_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from engine import db
    from engine import run as runner
    cfg = runner.load_config()
    r = runner.run("quick", cfg, force=True, fetch=lambda t: (fake_daily(), None))
    assert r["ok"] == len(cfg["symbols"]) and r["claude_calls"] == 0
    assert db.latest("quick")[0]["source"] == "rules"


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
    r = runner.run("quick", cfg, force=False, fetch=lambda t: (old, None), client=FakeClient())
    assert r["ok"] == 0 and "Market closed" in r["notes"][0]


def test_deep_once_a_day():
    from engine import run as runner
    cfg = runner.load_config()
    fetch = lambda t: (fake_daily(), None)
    assert runner.run("deep", cfg, fetch=fetch, client=FakeClient())["status"] == "ok"
    assert "skipped" in runner.run("deep", cfg, fetch=fetch, client=FakeClient())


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
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = TestClient(main.app)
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
