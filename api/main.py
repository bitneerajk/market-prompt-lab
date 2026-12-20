"""Market Prompt Lab API — serves the engine's latest suggestions. Deployed on Render."""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import db  # noqa: E402

app = FastAPI(title="Market Prompt Lab API", version="1.0.0")

origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"],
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
