"""Storage for runs and signals. Works with Postgres (Neon) or SQLite for local use."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import (Column, DateTime, Float, ForeignKey, Integer, MetaData,
                        String, Table, Text, create_engine, delete, desc, func,
                        insert, select, update)

metadata = MetaData()

runs = Table(
    "mpl_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mode", String(16), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", String(16), nullable=False, default="running"),
    Column("ok", Integer, default=0),
    Column("failed", Integer, default=0),
    Column("note", Text),
)

signals = Table(
    "mpl_signals", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Integer, ForeignKey("mpl_runs.id", ondelete="CASCADE")),
    Column("symbol", String(32), nullable=False, index=True),
    Column("mode", String(16), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
    Column("price", Float),
    Column("signal", String(16)),
    Column("confidence", Integer),
    Column("source", String(16)),          # "rules" (free, rule-based analyst)
    Column("model", String(64)),
    Column("metrics", Text),               # JSON: computed indicators
    Column("analysis", Text),              # JSON: Claude's structured read / note
)


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "sqlite:///local.db").strip()
    # Neon/Render give postgres:// or postgresql:// — use the psycopg 3 driver.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(database_url(), pool_pre_ping=True, future=True)
        try:  # register the crypto tables on the shared metadata
            import engine.crypto.store  # noqa: F401
        except ImportError:
            pass
        metadata.create_all(_engine)
    return _engine


def now() -> datetime:
    return datetime.now(timezone.utc)


def start_run(mode: str) -> int:
    with get_engine().begin() as c:
        r = c.execute(insert(runs).values(mode=mode, started_at=now(), status="running"))
        return int(r.inserted_primary_key[0])


def finish_run(run_id: int, status: str, ok: int, failed: int, note: str = "") -> None:
    with get_engine().begin() as c:
        c.execute(update(runs).where(runs.c.id == run_id).values(
            finished_at=now(), status=status, ok=ok, failed=failed, note=note[:2000]))


def save_signal(run_id: int, symbol: str, mode: str, price: float | None, signal: str | None,
                confidence: int | None, source: str, model: str | None,
                metrics: dict, analysis: dict) -> None:
    with get_engine().begin() as c:
        c.execute(insert(signals).values(
            run_id=run_id, symbol=symbol, mode=mode, created_at=now(), price=price,
            signal=signal, confidence=confidence, source=source, model=model,
            metrics=json.dumps(metrics, default=str), analysis=json.dumps(analysis, default=str)))


def prune(days: int) -> int:
    cutoff = now() - timedelta(days=days)
    with get_engine().begin() as c:
        n = c.execute(delete(signals).where(signals.c.created_at < cutoff)).rowcount
        c.execute(delete(runs).where(runs.c.started_at < cutoff))
        return n or 0


def _row(r) -> dict:
    d = dict(r._mapping)
    for k in ("metrics", "analysis"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    for k, v in list(d.items()):
        if isinstance(v, datetime):
            if v.tzinfo is None:
                v = v.replace(tzinfo=timezone.utc)
            d[k] = v.isoformat()
    return d


def latest(mode: str) -> list[dict]:
    """Latest signal per symbol for a mode."""
    with get_engine().connect() as c:
        sub = (select(signals.c.symbol, func.max(signals.c.id).label("mid"))
               .where(signals.c.mode == mode).group_by(signals.c.symbol).subquery())
        q = select(signals).join(sub, signals.c.id == sub.c.mid).order_by(signals.c.symbol)
        return [_row(r) for r in c.execute(q)]


def history(symbol: str, mode: str | None, limit: int) -> list[dict]:
    with get_engine().connect() as c:
        q = select(signals).where(signals.c.symbol == symbol)
        if mode:
            q = q.where(signals.c.mode == mode)
        q = q.order_by(desc(signals.c.id)).limit(limit)
        return [_row(r) for r in c.execute(q)]


def ran_since(mode: str, since: datetime, include_running: bool = False) -> bool:
    """True if a successful (or, optionally, still running) run of this mode started at or after `since`."""
    ok = ["ok", "partial"] + (["running"] if include_running else [])
    if get_engine().dialect.name == "sqlite":
        since = since.replace(tzinfo=None)  # SQLite stores naive UTC
    with get_engine().connect() as c:
        q = (select(runs.c.id).where(runs.c.mode == mode, runs.c.started_at >= since,
                                      runs.c.status.in_(ok)).limit(1))
        return c.execute(q).first() is not None


def recent_runs(limit: int) -> list[dict]:
    with get_engine().connect() as c:
        q = select(runs).order_by(desc(runs.c.id)).limit(limit)
        return [_row(r) for r in c.execute(q)]
