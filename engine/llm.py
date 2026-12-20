"""Claude calls: a quick structured trade read and a daily web-researched note."""
from __future__ import annotations

import json
import os
import re

SIGNALS = ["strong_sell", "sell", "hold", "buy", "strong_buy"]

QUICK_SYSTEM = """You are a senior technical analyst on an Indian equities desk.
You receive indicator data computed from NSE prices (daily history plus the live NSE quote, which includes VWAP, delivery % and the order-book buy/sell split). Base every statement only on that data;
do not invent news, fundamentals or prices. Prices are in INR.
Reply with ONE JSON object and nothing else, using exactly these keys:
{
 "signal": one of "strong_sell","sell","hold","buy","strong_buy",
 "confidence": integer 0-100,
 "headline": short plain-English read of the setup (max 14 words),
 "trend": {"daily": "...", "weekly": "...", "monthly": "..."},
 "indicators": {"moving_averages": "...", "rsi": "...", "macd": "...", "bollinger": "...", "volume": "..."},
 "pattern": chart pattern visible in the data, or "none clear",
 "plan": {"entry": number or null, "entry_zone": "e.g. 2410-2430", "stop_loss": number or null, "target": number or null, "risk_reward": number or null, "horizon": "e.g. 2-4 weeks"},
 "watch": ["levels or events to watch", "..."],
 "risks": ["what would invalidate this view", "..."]
}
Keep each string under 30 words. Base the stop on support/ATR and the target on resistance/Fibonacci.
Risk-reward = (target-entry)/(entry-stop) for longs. If the setup is unclear, say hold and explain."""

DEEP_SYSTEM = """You are an equity research analyst covering Indian listed companies.
Write a concise pre-market research note in Markdown for the stock given. Use web search for current facts:
latest news, the most recent quarterly results vs estimates, the next results date, promoter/FII/DII/mutual fund
holding changes, sector moves, and any corporate actions. Date every price and figure you cite and name the source.
Combine that with the technical data provided (computed from NSE prices).
Structure: a one-line verdict (Bullish / Neutral / Bearish with a confidence %), Key news, Results & guidance,
Fund flows & ownership, Technical picture, Trade plan (entry zone, stop-loss, target, risk-reward), Risks.
Use Markdown tables where they help. Under 500 words. This is research, not personal financial advice."""


def _client():
    import anthropic
    return anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _text(resp) -> str:
    return "".join(getattr(b, "text", "") or "" for b in resp.content if getattr(b, "type", "") == "text")


def parse_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            text = text[a:b + 1]
    return json.loads(text)


def normalise(d: dict) -> dict:
    sig = str(d.get("signal", "hold")).lower().replace(" ", "_")
    d["signal"] = sig if sig in SIGNALS else "hold"
    try:
        d["confidence"] = max(0, min(100, int(d.get("confidence", 50))))
    except (TypeError, ValueError):
        d["confidence"] = 50
    return d


def quick_read(symbol: str, metrics: dict, model: str, max_tokens: int = 1500, client=None) -> dict:
    client = client or _client()
    msg = (f"Stock: {symbol} (NSE)\nIndicator data (JSON):\n{json.dumps(metrics)}\n\n"
           "Give the trade read as the JSON object described.")
    resp = client.messages.create(model=model, max_tokens=max_tokens, system=QUICK_SYSTEM,
                                  messages=[{"role": "user", "content": msg}])
    return normalise(parse_json(_text(resp)))


def deep_note(symbol: str, metrics: dict, model: str, max_searches: int = 4,
              max_tokens: int = 4000, client=None) -> dict:
    client = client or _client()
    messages = [{"role": "user", "content":
                 f"Stock: {symbol} (NSE). Technical data from NSE (JSON):\n{json.dumps(metrics)}\n\n"
                 "Write today's research note."}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches,
              "user_location": {"type": "approximate", "country": "IN", "timezone": "Asia/Kolkata"}}]
    parts, sources = [], {}
    for _ in range(4):  # server tools may pause a long turn; continue it
        resp = client.messages.create(model=model, max_tokens=max_tokens, system=DEEP_SYSTEM,
                                      messages=messages, tools=tools)
        for b in resp.content:
            t = getattr(b, "type", "")
            if t == "text":
                parts.append(b.text)
                for cit in getattr(b, "citations", None) or []:
                    url = getattr(cit, "url", None)
                    if url:
                        sources[url] = getattr(cit, "title", None) or url
            elif t == "web_search_tool_result":
                for r in getattr(b, "content", None) or []:
                    url = getattr(r, "url", None)
                    if url and url not in sources:
                        sources[url] = getattr(r, "title", None) or url
        if resp.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": resp.content}]
    md = "".join(parts).strip()
    verdict = "Neutral"
    m = re.search(r"\b(Bullish|Neutral|Bearish)\b", md[:400], re.I)
    if m:
        verdict = m.group(1).capitalize()
    return {"markdown": md, "verdict": verdict,
            "sources": [{"url": u, "title": t} for u, t in list(sources.items())[:12]]}
