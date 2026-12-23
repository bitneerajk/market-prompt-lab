"""Live market data from Coinbase Exchange's public API (no key needed)."""
from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx
import pandas as pd

BASE = "https://api.exchange.coinbase.com"
RATES = "https://api.coinbase.com/v2/exchange-rates?currency=USD"
HEADERS = {"User-Agent": "market-prompt-lab/1.0 (paper trading)", "Accept": "application/json"}


def candles_frame(rows: list) -> pd.DataFrame:
    """Coinbase rows are [time, low, high, open, close, volume], newest first."""
    if not rows:
        raise RuntimeError("no candles")
    df = pd.DataFrame(rows, columns=["t", "Low", "High", "Open", "Close", "Volume"])
    df.index = pd.to_datetime(df["t"], unit="s", utc=True)
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float).sort_index()


class Coinbase:
    def __init__(self, client: httpx.Client | None = None, pause: float = 0.12):
        self.c = client or httpx.Client(timeout=15, headers=HEADERS)
        self.pause = pause

    def close(self):
        self.c.close()

    def _get(self, url: str, **params):
        for attempt in range(3):
            r = self.c.get(url, params=params or None)
            if r.status_code == 429:
                time.sleep(1 + attempt)
                continue
            r.raise_for_status()
            time.sleep(self.pause)  # stay well under the public rate limit
            return r.json()
        r.raise_for_status()

    def candles(self, product: str, granularity: int, start: datetime | None = None) -> pd.DataFrame:
        params = {"granularity": granularity}
        if start is not None:
            params["start"] = start.astimezone(timezone.utc).isoformat()
            params["end"] = datetime.now(timezone.utc).isoformat()
        return candles_frame(self._get(f"{BASE}/products/{product}/candles", **params))

    def book(self, product: str) -> dict:
        return self._get(f"{BASE}/products/{product}/book", level=2)

    def stats(self, product: str) -> dict:
        return self._get(f"{BASE}/products/{product}/stats")

    def usd_inr(self) -> float:
        return float(self._get(RATES)["data"]["rates"]["INR"])

    def snapshot(self, asset: str, quote: str = "USD") -> dict:
        p = f"{asset}-{quote}"
        return {
            "product": p,
            "m15": self.candles(p, 900),
            "h1": self.candles(p, 3600),
            "d1": self.candles(p, 86400),
            "book": self.book(p),
            "stats": self.stats(p),
        }
