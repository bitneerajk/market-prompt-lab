"""Market Prompt Lab API — serves the engine's latest suggestions. Deployed on Render."""
from __future__ import annotations

import os
import secrets
import sys
import threading
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import db  # noqa: E402
from engine import run as runner  # noqa: E402

app = FastAPI(title="Market Prompt Lab API", version="1.0.0")

origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                   allow_headers=["X-Access-Key"])


def check_key(x_access_key: str | None = Header(default=None), key: str | None = Query(default=None)):
    """If ACCESS_KEY is set on the server, every data request must send it."""
    want = os.environ.get("ACCESS_KEY", "")
    if not want:
        return
    got = x_access_key or key or ""
    if not secrets.compare_digest(got, want):
        raise HTTPException(status_code=401, detail="Access key required")


@app.get("/")
def root():
    return {"service": "market-prompt-lab", "docs": "/docs", "data": "/api/latest"}


@app.get("/health")
def health():
    db.get_engine()
    return {"ok": True}


@app.get("/api/latest", dependencies=[Depends(check_key)])
def latest():
    runs = db.recent_runs(1)
    return {"quick": db.latest("quick"), "deep": db.latest("deep"),
            "last_run": runs[0] if runs else None}


@app.get("/api/history/{symbol}", dependencies=[Depends(check_key)])
def history(symbol: str, mode: str | None = Query(default=None, pattern="^(quick|deep)$"),
            limit: int = Query(default=30, ge=1, le=200)):
    return db.history(symbol.upper(), mode, limit)


@app.get("/api/runs", dependencies=[Depends(check_key)])
def runs(limit: int = Query(default=20, ge=1, le=100)):
    return db.recent_runs(limit)


# ---------------------------------------------------------------------------
# Engine trigger. GitHub Actions calls this every 30 minutes; the engine runs
# here on Render, so the Claude key and database URL live only on Render.
# Safe to leave open: it runs at most once per 20 minutes per mode, only in
# the right time window, and a forced run needs the access key.
_lock = threading.Lock()
_state = {"running": False, "last": None}
MIN_GAP = timedelta(minutes=20)


def _work(mode: str, force: bool):
    try:
        _state["last"] = runner.run(mode, runner.load_config(), force=force)
    except Exception as e:  # recorded for /api/tick status
        _state["last"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"}
    finally:
        _state["running"] = False


@app.api_route("/api/tick", methods=["GET", "POST"])
def tick(mode: str = Query(default="auto", pattern="^(auto|quick|deep)$"), force: bool = False,
         x_access_key: str | None = Header(default=None), key: str | None = Query(default=None)):
    if os.environ.get("NSE_ON_SERVER", "0") != "1":
        # nseindia.com blocks cloud servers, so the NSE engine runs on the laptop
        # (laptop/start.bat) and writes to the same database. Set NSE_ON_SERVER=1 to try here.
        return {"started": False, "reason": "NSE engine runs on the laptop (NSE blocks cloud servers)"}
    if force:
        want = os.environ.get("ACCESS_KEY", "")
        if want and not secrets.compare_digest(x_access_key or key or "", want):
            raise HTTPException(status_code=401, detail="Forced runs need the access key")
    m = runner.pick_mode(mode)
    if m is None:
        if not force:
            return {"started": False, "reason": "outside market hours", "last": _state["last"]}
        m = "quick"
    with _lock:
        if _state["running"]:
            return {"started": False, "reason": "a run is in progress"}
        if db.ran_since(m, db.now() - MIN_GAP, include_running=True):
            return {"started": False, "reason": f"{m} ran in the last 20 minutes", "last": _state["last"]}
        _state["running"] = True
    threading.Thread(target=_work, args=(m, force), daemon=True).start()
    return {"started": True, "mode": m}


# ---------------------------------------------------------------------------
# Crypto paper trading (simulated; live Coinbase prices; no real orders)
from engine.crypto import store as cstore  # noqa: E402
from engine.crypto import trader as ctrader  # noqa: E402

_cstate = {"running": False, "last": None}
_clock = threading.Lock()


def _crypto_work(force: bool):
    from engine.crypto.data import Coinbase
    feed = Coinbase()
    try:
        _cstate["last"] = ctrader.tick(feed, force=force)
    except Exception as e:
        _cstate["last"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"}
    finally:
        feed.close()
        _cstate["running"] = False


@app.api_route("/api/crypto/tick", methods=["GET", "POST"])
def crypto_tick(force: bool = False, x_access_key: str | None = Header(default=None),
                key: str | None = Query(default=None)):
    if force:
        check_key(x_access_key, key)
    with _clock:
        if _cstate["running"]:
            return {"started": False, "reason": "a crypto tick is in progress"}
        _cstate["running"] = True
    threading.Thread(target=_crypto_work, args=(force,), daemon=True).start()
    return {"started": True}


@app.get("/api/crypto/dashboard", dependencies=[Depends(check_key)])
def crypto_dashboard():
    d = ctrader.dashboard()
    d["last_tick_result"] = _cstate["last"]
    return d


@app.get("/api/crypto/reports", dependencies=[Depends(check_key)])
def crypto_reports(limit: int = Query(default=30, ge=1, le=365)):
    return cstore.list_reports(limit)


@app.post("/api/crypto/resume", dependencies=[Depends(check_key)])
def crypto_resume():
    """Clear a circuit-breaker pause (e.g. after the max-drawdown stop)."""
    cstore.get_account(ctrader.load_config()["account"]["starting_balance_inr"])
    cstore.save_account(paused_until=None, pause_reason=None, loss_streak=0)
    return {"resumed": True}


@app.get("/api/diag/nse", dependencies=[Depends(check_key)])
def diag_nse():
    """Which NSE sources answer this server? (nseindia.com blocks many cloud IPs.)"""
    import httpx
    from datetime import date, timedelta
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
         "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
    out = {}
    d = date.today()
    tried = 0
    while tried < 6:
        d -= timedelta(days=1)
        if d.weekday() >= 5:
            continue
        tried += 1
        url = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"
        try:
            r = httpx.get(url, headers=h, timeout=20, follow_redirects=True)
            out[url] = {"status": r.status_code, "bytes": len(r.content), "head": r.text[:120] if r.status_code == 200 else ""}
            if r.status_code == 200:
                break
        except Exception as e:
            out[url] = {"error": f"{type(e).__name__}: {e}"}
    for url in ("https://www.nseindia.com/", "https://www.nseindia.com/api/marketStatus"):
        try:
            r = httpx.get(url, headers=h, timeout=20)
            out[url] = {"status": r.status_code}
        except Exception as e:
            out[url] = {"error": f"{type(e).__name__}: {e}"}
    return out
