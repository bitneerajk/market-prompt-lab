"""Tables for the crypto paper account (same database and metadata as the NSE engine)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import (Column, DateTime, Float, Integer, String, Table, Text, delete, desc,
                        insert, select, update)

from .. import db

account = Table(
    "mpl_crypto_account", db.metadata,
    Column("id", Integer, primary_key=True),
    Column("start_inr", Float, nullable=False),
    Column("cash_inr", Float, nullable=False),
    Column("peak_equity_inr", Float, nullable=False),
    Column("loss_streak", Integer, default=0),
    Column("paused_until", DateTime(timezone=True)),
    Column("pause_reason", Text),
    Column("session_date", String(10)),        # IST date of the current session
    Column("session_start_equity", Float),
    Column("last_tick_at", DateTime(timezone=True)),
    Column("last_check_at", DateTime(timezone=True)),  # stop/target checked up to here
    Column("state", Text),                     # JSON: last regime, usd_inr, equity, etc.
)

trades = Table(
    "mpl_crypto_trades", db.metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("asset", String(10), nullable=False),
    Column("status", String(8), nullable=False),      # open / closed
    Column("opened_at", DateTime(timezone=True), nullable=False),
    Column("closed_at", DateTime(timezone=True)),
    Column("qty", Float, nullable=False),
    Column("entry_usd", Float, nullable=False),
    Column("stop_usd", Float, nullable=False),
    Column("initial_stop_usd", Float, nullable=False),
    Column("target_usd", Float, nullable=False),
    Column("exit_usd", Float),
    Column("usd_inr_entry", Float, nullable=False),
    Column("usd_inr_exit", Float),
    Column("cost_inr", Float, nullable=False),        # incl. entry fee
    Column("proceeds_inr", Float),                    # after exit fee
    Column("fees_inr", Float, default=0),
    Column("pnl_inr", Float),
    Column("pnl_pct", Float),
    Column("r_multiple", Float),
    Column("risk_inr", Float, nullable=False),
    Column("score", Integer),
    Column("exit_reason", String(64)),
    Column("detail", Text),                           # JSON: entry reasons, groups, book
    Column("session_date", String(10)),               # IST date it closed in
)

scans = Table(
    "mpl_crypto_scans", db.metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("at", DateTime(timezone=True), nullable=False, index=True),
    Column("asset", String(10), nullable=False),
    Column("price_usd", Float),
    Column("score", Integer),
    Column("decision", String(16)),   # entered / filtered / skipped / holding / error
    Column("reason", Text),
    Column("detail", Text),
)

reports = Table(
    "mpl_crypto_reports", db.metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("session_date", String(10), nullable=False, unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("body", Text, nullable=False),     # JSON numbers
    Column("markdown", Text, nullable=False),
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d):
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def row(r) -> dict:
    d = dict(r._mapping)
    for k in ("detail", "state", "body"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    for k, v in list(d.items()):
        if isinstance(v, datetime):
            d[k] = aware(v).isoformat()
    return d


def get_account(start_inr: float) -> dict:
    eng = db.get_engine()
    with eng.begin() as c:
        r = c.execute(select(account).where(account.c.id == 1)).first()
        if r is None:
            c.execute(insert(account).values(id=1, start_inr=start_inr, cash_inr=start_inr,
                                             peak_equity_inr=start_inr, loss_streak=0, state="{}"))
            r = c.execute(select(account).where(account.c.id == 1)).first()
    d = dict(r._mapping)
    d["state"] = json.loads(d.get("state") or "{}")
    for k in ("paused_until", "last_tick_at", "last_check_at"):
        d[k] = aware(d.get(k))
    return d


def save_account(**vals) -> None:
    if "state" in vals and not isinstance(vals["state"], str):
        vals["state"] = json.dumps(vals["state"], default=str)
    with db.get_engine().begin() as c:
        c.execute(update(account).where(account.c.id == 1).values(**vals))


def open_trade() -> dict | None:
    with db.get_engine().connect() as c:
        r = c.execute(select(trades).where(trades.c.status == "open").limit(1)).first()
    if not r:
        return None
    d = dict(r._mapping)
    d["opened_at"] = aware(d["opened_at"])
    d["detail"] = json.loads(d.get("detail") or "{}")
    return d


def insert_trade(**vals) -> int:
    vals["detail"] = json.dumps(vals.get("detail", {}), default=str)
    with db.get_engine().begin() as c:
        return int(c.execute(insert(trades).values(**vals)).inserted_primary_key[0])


def update_trade(tid: int, **vals) -> None:
    if "detail" in vals and not isinstance(vals["detail"], str):
        vals["detail"] = json.dumps(vals["detail"], default=str)
    with db.get_engine().begin() as c:
        c.execute(update(trades).where(trades.c.id == tid).values(**vals))


def log_scan(at, asset, price, score, decision, reason, detail) -> None:
    with db.get_engine().begin() as c:
        c.execute(insert(scans).values(at=at, asset=asset, price_usd=price, score=score, decision=decision,
                                       reason=reason[:500], detail=json.dumps(detail, default=str)))


def prune_scans(days: int = 14) -> None:
    from datetime import timedelta
    with db.get_engine().begin() as c:
        c.execute(delete(scans).where(scans.c.at < now() - timedelta(days=days)))


def closed_trades(session_date: str | None = None, limit: int | None = None) -> list[dict]:
    q = select(trades).where(trades.c.status == "closed")
    if session_date:
        q = q.where(trades.c.session_date == session_date)
    q = q.order_by(desc(trades.c.id))
    if limit:
        q = q.limit(limit)
    with db.get_engine().connect() as c:
        return [row(r) for r in c.execute(q)]


def latest_scans() -> list[dict]:
    with db.get_engine().connect() as c:
        last = c.execute(select(scans.c.at).order_by(desc(scans.c.id)).limit(1)).scalar()
        if last is None:
            return []
        return [row(r) for r in c.execute(select(scans).where(scans.c.at == last).order_by(desc(scans.c.score)))]


def recent_scans(decision: str | None = None, limit: int = 50) -> list[dict]:
    q = select(scans)
    if decision:
        q = q.where(scans.c.decision == decision)
    with db.get_engine().connect() as c:
        return [row(r) for r in c.execute(q.order_by(desc(scans.c.id)).limit(limit))]


def count_scans(since, decision: str) -> int:
    from sqlalchemy import func
    if db.get_engine().dialect.name == "sqlite":
        since = since.replace(tzinfo=None)
    with db.get_engine().connect() as c:
        return int(c.execute(select(func.count()).select_from(scans)
                             .where(scans.c.at >= since, scans.c.decision == decision)).scalar() or 0)


def save_report(session_date: str, body: dict, md: str) -> None:
    with db.get_engine().begin() as c:
        if c.execute(select(reports.c.id).where(reports.c.session_date == session_date)).first():
            return
        c.execute(insert(reports).values(session_date=session_date, created_at=now(),
                                         body=json.dumps(body, default=str), markdown=md))


def list_reports(limit: int = 30) -> list[dict]:
    with db.get_engine().connect() as c:
        return [row(r) for r in c.execute(select(reports).order_by(desc(reports.c.id)).limit(limit))]
