"""Price data from NSE's official website (nseindia.com).

Daily history comes from NSE's historical trade data (the "Historical data"
section on each stock's quote page) and today's live bar from NSE's quote API.
The `nse` package handles NSE's session cookies, retries and rate limits.

NSE's history is not adjusted for bonuses and splits. NSE does adjust the
"previous close" on the ex-date, so we use that to back-adjust older bars;
otherwise a 1:1 bonus would look like a 50% crash to the indicators.
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
HISTORY_DAYS = 420  # ~290 sessions: enough for the 200-day average and 52-week range


class NSEData:
    """One NSE session reused for every symbol in a run."""

    def __init__(self):
        from nse import NSE
        self._dir = tempfile.mkdtemp(prefix="nse-")
        self.nse = NSE(download_folder=self._dir, timeout=20)

    def close(self):
        try:
            self.nse.exit()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- history -----------------------------------------------------------
    def history(self, symbol: str, days: int = HISTORY_DAYS) -> pd.DataFrame:
        today = ist_now().date()
        rows = self.nse.fetch_equity_historical_data(symbol, from_date=today - timedelta(days=days), to_date=today)
        if not rows:
            raise RuntimeError(f"NSE returned no history for {symbol}")
        return history_frame(rows)

    # -- live --------------------------------------------------------------
    def quote(self, symbol: str) -> dict:
        return self.nse.quote(symbol)

    def fetch(self, symbol: str) -> tuple[pd.DataFrame, dict | None]:
        daily = self.history(symbol)
        live = None
        try:
            q = self.quote(symbol)
            daily, live = merge_live(daily, q)
        except Exception as e:  # history alone is still usable
            live = {"error": f"live quote failed: {type(e).__name__}"}
        return daily, live


def history_frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    df = df[df.get("CH_SERIES", "EQ") == "EQ"] if "CH_SERIES" in df else df
    idx = pd.to_datetime(df["CH_TIMESTAMP"])
    out = pd.DataFrame({
        "Open": pd.to_numeric(df["CH_OPENING_PRICE"], errors="coerce").values,
        "High": pd.to_numeric(df["CH_TRADE_HIGH_PRICE"], errors="coerce").values,
        "Low": pd.to_numeric(df["CH_TRADE_LOW_PRICE"], errors="coerce").values,
        "Close": pd.to_numeric(df["CH_CLOSING_PRICE"], errors="coerce").values,
        "Volume": pd.to_numeric(df["CH_TOT_TRADED_QTY"], errors="coerce").values,
        "PrevClose": pd.to_numeric(df.get("CH_PREVIOUS_CLS_PRICE"), errors="coerce").values
        if "CH_PREVIOUS_CLS_PRICE" in df else float("nan"),
    }, index=idx)
    out = out[~out.index.duplicated(keep="last")].sort_index().dropna(subset=["Close"])
    return adjust_corporate_actions(out)


def adjust_corporate_actions(df: pd.DataFrame, threshold: float = 0.03) -> pd.DataFrame:
    """Back-adjust for bonuses/splits using NSE's adjusted previous close."""
    df = df.copy()
    if "PrevClose" not in df or df["PrevClose"].isna().all():
        return df.drop(columns=["PrevClose"], errors="ignore")
    factor = pd.Series(1.0, index=df.index)
    ratio = df["PrevClose"] / df["Close"].shift(1)
    events = ratio[(ratio - 1).abs() > threshold].dropna()
    for day, r in events.items():
        factor[factor.index < day] *= r
    for c in ("Open", "High", "Low", "Close"):
        df[c] = df[c] * factor
    df["Volume"] = df["Volume"] / factor
    df.attrs["adjustments"] = [{"date": str(d.date()), "factor": round(float(r), 4)} for d, r in events.items()]
    return df.drop(columns=["PrevClose"])


def merge_live(daily: pd.DataFrame, q: dict) -> tuple[pd.DataFrame, dict]:
    """Put today's live bar from the quote on the end of the daily history."""
    md, tr, ob = q.get("metaData", {}), q.get("tradeInfo", {}), q.get("orderBook", {})
    last = ob.get("lastPrice") or tr.get("lastPrice")
    when = q.get("lastUpdateTime") or ""
    live = {
        "last": last, "open": md.get("open"), "high": md.get("dayHigh"), "low": md.get("dayLow"),
        "prev_close": md.get("previousClose"), "vwap": md.get("averagePrice"),
        "change_pct": md.get("pChange"), "volume": tr.get("totalTradedVolume"),
        "delivery_pct": tr.get("deliveryToTradedQuantity"),
        "buy_qty_pct": ob.get("perBuyQty"), "sell_qty_pct": ob.get("perSellQty"),
        "updated": when,
    }
    try:
        day = pd.Timestamp(datetime.strptime(when[:11], "%d-%b-%Y").date())
    except ValueError:
        day = pd.Timestamp(ist_now().date())
    live["date"] = str(day.date())
    if last and md.get("open"):
        bar = pd.DataFrame({"Open": [md["open"]], "High": [md.get("dayHigh") or last],
                            "Low": [md.get("dayLow") or last], "Close": [last],
                            "Volume": [tr.get("totalTradedVolume") or 0]}, index=[day])
        daily = pd.concat([daily[daily.index < day], bar])
    return daily, live


def ist_now() -> datetime:
    return datetime.now(IST)


def in_market_hours(t: datetime | None = None) -> bool:
    t = t or ist_now()
    if t.weekday() >= 5:
        return False
    mins = t.hour * 60 + t.minute
    return 9 * 60 + 15 <= mins <= 15 * 60 + 45  # small buffer after the 15:30 close


def is_premarket(t: datetime | None = None) -> bool:
    t = t or ist_now()
    mins = t.hour * 60 + t.minute
    return t.weekday() < 5 and 7 * 60 <= mins < 9 * 60 + 15
