"""Where the agents decide: called by the domain services after the events they react to, and by scheduled jobs.

Each hook runs inside its own savepoint (`run_safely`): a failing decision is logged and never breaks the homeowner's,
contractor's or manager's own action.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decisions import policies
from app.decisions.engine import run_safely
from app.modules.platform_core.models import Project


def after_service_request(db: Session, sr: Any) -> None:
    run_safely(db, lambda: policies.triage(db, sr), "repair.triage")


def after_work_completed(db: Session, wo: Any) -> None:
    run_safely(db, lambda: policies.signoff(db, wo), "work.signoff")


def after_quote(db: Session, qr: Any) -> None:
    run_safely(db, lambda: policies.award(db, qr), "quote.award")


def after_invoice(db: Session, inv: Any) -> None:
    run_safely(db, lambda: policies.invoice_approval(db, inv), "invoice.approval")


def after_complaint(db: Session, c: Any) -> None:
    run_safely(db, lambda: policies.complaint_intake(db, c), "complaint.intake")


def _each_project(db: Session, fn, what: str) -> dict[str, int]:
    n = 0
    for pid in db.execute(select(Project.id).where(Project.status == "active")).scalars():
        n += len(run_safely(db, lambda pid=pid: fn(db, pid), what) or [])
    return {"decisions": n}


def daily_arrears(db: Session) -> dict[str, int]:
    return _each_project(db, policies.arrears_for_project, "arrears.step")


def daily_renewals(db: Session) -> dict[str, int]:
    return _each_project(db, policies.renewals, "insurance.renewal")


def daily_quote_deadlines(db: Session) -> dict[str, int]:
    return _each_project(db, policies.quote_deadlines, "quote.award")
