"""Scheduled jobs.

Every job is a plain function `(db) -> result` that wraps a domain service and is idempotent, so a missed or repeated
run is harmless. `run_job` gives each run its own transaction: a failing job rolls back alone and never affects another.
The Celery app (`app.workers.celery_app`) only schedules these; they can also be run by hand:

    python -m app.workers.jobs list
    python -m app.workers.jobs run <name>|all
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import session_factory

log = logging.getLogger("above.jobs")


@dataclass(frozen=True)
class Job:
    name: str
    fn: Callable[[Session], Any]
    description: str
    every_minutes: int | None = None  # interval schedule
    daily_at: tuple[int, int] | None = None  # (hour, minute) UTC; the job itself uses each project's local date


def _late_fees(db: Session) -> dict[str, Any]:
    from app.modules.billing.service import apply_late_fees
    from app.modules.platform_core.models import Project

    applied = 0
    for pid in db.execute(select(Project.id).where(Project.status == "active")).scalars():
        applied += int(apply_late_fees(db, None, pid).get("applied", 0))
    return {"applied": applied}


def _lazy(module: str, attr: str) -> Callable[[Session], Any]:
    """Import the service on first run, so loading the registry does not import every module."""
    def call(db: Session) -> Any:
        mod = __import__(module, fromlist=[attr])
        return getattr(mod, attr)(db)
    call.__name__ = attr
    return call


JOBS: dict[str, Job] = {j.name: j for j in [
    # platform / AI
    Job("ai.expire_drafts", _lazy("app.orchestrator.approval_manager", "expire_drafts"), "Expire unconfirmed AI drafts",
        every_minutes=5),
    Job("approvals.expire", _lazy("app.modules.platform_core.approvals", "expire_stale"), "Expire stale approvals",
        every_minutes=15),
    # billing
    Job("billing.expire_payments", _lazy("app.modules.billing.service", "expire_stale_payments"),
        "Mark abandoned online payments as expired", every_minutes=60),
    Job("billing.late_fees", _late_fees, "Apply late fees after the grace period (projects with late fees enabled)",
        daily_at=(20, 40)),
    # property
    Job("property.sla", _lazy("app.modules.property.service", "check_sla"), "Flag SLA breaches and escalate",
        every_minutes=5),
    Job("property.auto_close", _lazy("app.modules.property.service", "auto_close_resolved"),
        "Close resolved requests the resident did not confirm in time", every_minutes=60),
    Job("property.pm", _lazy("app.modules.property.assets_service", "generate_pm_work_orders"),
        "Generate preventive-maintenance work orders", daily_at=(19, 35)),
    Job("property.amc", _lazy("app.modules.property.assets_service", "amc_reminders"), "AMC expiry reminders",
        daily_at=(2, 50)),
    # community
    Job("community.notices", _lazy("app.modules.community.service", "publish_due_notices"),
        "Publish scheduled notices", every_minutes=5),
    Job("community.polls", _lazy("app.modules.community.service", "close_due_polls"), "Close polls past their end",
        every_minutes=15),
    Job("community.event_reminders", _lazy("app.modules.community.service", "event_reminders"),
        "Remind attendees of upcoming events", every_minutes=60),
    Job("gate.expire_passes", _lazy("app.modules.community.gate_service", "expire_passes"),
        "Expire visitor passes past their validity", every_minutes=15),
    Job("gate.walkin_timeout", _lazy("app.modules.community.gate_service", "expire_pending_walkins"),
        "Time out walk-in approvals nobody answered", every_minutes=1),
    Job("gate.anonymise", _lazy("app.modules.community.gate_service", "anonymise_visitor_data"),
        "Anonymise visitor personal data past retention", daily_at=(21, 15)),
    # essential services
    Job("services.subscriptions", _lazy("app.modules.essential_services.service", "generate_all"),
        "Generate upcoming subscription deliveries", every_minutes=60),
    # household
    Job("household.reminders", _lazy("app.modules.household.service", "send_due_reminders"),
        "Send household reminders that are due", daily_at=(1, 55)),
    # concierge
    Job("factor.arrears", _lazy("app.decisions.hooks", "daily_arrears"),
        "Finance agent: next step of the debt recovery procedure for overdue flats", daily_at=(7, 0)),
    Job("factor.insurance_renewals", _lazy("app.decisions.hooks", "daily_renewals"),
        "Insurance agent: start renewals 60 days before policies end", daily_at=(7, 10)),
    Job("factor.quote_deadlines", _lazy("app.decisions.hooks", "daily_quote_deadlines"),
        "Contractors agent: compare quotes when the deadline has passed", daily_at=(7, 20)),
    Job("concierge.sla", _lazy("app.modules.concierge.service", "check_sla"), "Escalate overdue concierge requests",
        every_minutes=5),
    Job("concierge.quotes", _lazy("app.modules.concierge.service", "expire_quotes"), "Expire lapsed quotes",
        every_minutes=15),
]}


def run_job(name: str, db: Session | None = None) -> Any:
    """Run one job in its own transaction. With `db` given (tests), the caller owns the transaction."""
    job = JOBS[name]
    if db is not None:
        return job.fn(db)
    started = time.monotonic()
    session = session_factory()()
    try:
        result = job.fn(session)
        session.commit()
        log.info("job %s ok in %.2fs: %s", name, time.monotonic() - started, result)
        return result
    except Exception:
        session.rollback()
        log.exception("job %s failed", name)
        raise
    finally:
        session.close()


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if len(argv) >= 1 and argv[0] == "list":
        for j in JOBS.values():
            when = f"every {j.every_minutes} min" if j.every_minutes else f"daily {j.daily_at[0]:02d}:{j.daily_at[1]:02d} UTC"  # type: ignore[index]
            print(f"{j.name:28} {when:22} {j.description}")
        return 0
    if len(argv) == 2 and argv[0] == "run":
        names = list(JOBS) if argv[1] == "all" else [argv[1]]
        failed = 0
        for n in names:
            if n not in JOBS:
                print(f"unknown job {n}", file=sys.stderr)
                return 2
            try:
                print(n, run_job(n))
            except Exception as e:  # noqa: BLE001 - report and continue with the others
                failed += 1
                print(f"{n} FAILED: {e}", file=sys.stderr)
        return 1 if failed else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
