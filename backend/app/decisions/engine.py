"""AI decision engine.

An agent proposes a decision (`Proposal`): what to do, why, which rules it applied and how sure it is. The engine
runs the compliance check, then:

* **blocked** - a compliance rule forbids it: nothing happens, the managers are told why;
* **awaiting_approval** - a limit or rule needs a person: an approval is requested and the decision is applied only
  when a person approves it (`ai.decision` approval handler);
* **applied** - within the limits of the published Written Statement of Services: applied at once.

Every decision is stored in `ai_decisions` with its reasons, rules, compliance findings and result, and audited with
actor type `ai`. Decisions run only for developments with a published statement: without the factor's own limits
the AI decides nothing on its own.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import AppError, InvalidTransition, NotFound
from app.core.scope import AccessContext
from app.core.utils import utcnow
from app.modules.factoring.models import AiDecision
from app.modules.notifications.service import notify
from app.modules.platform_core.approvals import ApprovalHandler, register_handler, request_approval
from app.modules.platform_core.models import ActionApproval
from app.modules.platform_core.recipients import users_with_permission

log = logging.getLogger("above.decisions")


@dataclass
class Finding:
    code: str
    level: str  # ok | warn | person | block
    message: str
    reference: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "level": self.level, "message": self.message, "reference": self.reference}


@dataclass
class Proposal:
    decision_type: str
    agent_key: str
    project_id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID | None
    summary: str
    outcome: dict[str, Any]
    reasons: list[str]
    rules: list[str] = field(default_factory=list)
    confidence: float | None = None
    source: str = "rules"
    model: str | None = None
    amount: Decimal | None = None
    needs_person: str | None = None  # why a person must approve, if a limit requires it
    approval_permission: str = "override_ai_decision"


Applier = Callable[[Session, AiDecision], dict[str, Any]]
APPLIERS: dict[str, Applier] = {}
REJECTERS: dict[str, Callable[[Session, AiDecision], None]] = {}


def applier(decision_type: str) -> Callable[[Applier], Applier]:
    def wrap(fn: Applier) -> Applier:
        APPLIERS[decision_type] = fn
        return fn
    return wrap


def on_reject(decision_type: str):
    def wrap(fn):
        REJECTERS[decision_type] = fn
        return fn
    return wrap


def _managers(db: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    return users_with_permission(db, "view_ai_decisions", project_id=project_id, include_company=False)


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal | uuid.UUID):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def take(db: Session, p: Proposal) -> AiDecision:
    """Check, record and (when allowed) apply a proposal."""
    from app.decisions.compliance import check

    findings = check(db, p)
    d = AiDecision(project_id=p.project_id, agent_key=p.agent_key, decision_type=p.decision_type,
                   subject_type=p.subject_type, subject_id=p.subject_id, summary=p.summary[:300],
                   outcome=_jsonable(p.outcome), reasons=[str(r) for r in p.reasons], rules=[str(r) for r in p.rules],
                   confidence=Decimal(str(round(p.confidence, 3))) if p.confidence is not None else None,
                   source=p.source, model=p.model, amount=p.amount, status="pending",
                   compliance={"passed": not any(f.level == "block" for f in findings),
                               "findings": [f.as_dict() for f in findings]})
    db.add(d)
    db.flush()
    blocking = [f for f in findings if f.level == "block"]
    person = [f.message for f in findings if f.level == "person"]
    if p.needs_person:
        person.insert(0, p.needs_person)
    if blocking:
        d.status = "blocked"
        notify(db, _managers(db, p.project_id), title=f"AI held back: {p.summary[:120]}",
               body="; ".join(f.message for f in blocking)[:500], category="ai_decision", project_id=p.project_id,
               link="/ai-decisions", priority="high", entity_type="ai_decision", entity_id=d.id)
    elif person:
        a = request_approval(db, None, action_type="ai.decision", title=f"AI proposes: {p.summary[:150]}",
                             params={"decision_id": str(d.id)}, required_permission=p.approval_permission,
                             project_id=p.project_id, entity_type="ai_decision", entity_id=d.id, amount=p.amount,
                             expires_in_hours=24 * 7)
        d.status, d.approval_id = "awaiting_approval", a.id
        d.compliance = {**d.compliance, "needs_person": person}
    else:
        _apply(db, d, "applied")
    audit(db, None, f"ai_decision.{d.status}", "ai_decision", d.id, project_id=p.project_id, actor_type="ai",
          changes={"type": p.decision_type, "summary": p.summary[:200], "source": p.source})
    return d


def _apply(db: Session, d: AiDecision, status: str) -> None:
    fn = APPLIERS.get(d.decision_type)
    if fn is None:
        d.status, d.result = "failed", {"error": f"No applier for {d.decision_type}"}
        return
    try:
        with db.begin_nested():
            result = fn(db, d)
        d.status, d.result, d.applied_at = status, _jsonable(result or {}), utcnow()
    except AppError as e:
        log.warning("decision %s failed: %s", d.id, e.message)
        d.status, d.result = "failed", {"error": e.message}
        notify(db, _managers(db, d.project_id), title=f"AI decision could not be applied: {d.summary[:120]}",
               body=e.message, category="ai_decision", project_id=d.project_id, link="/ai-decisions",
               entity_type="ai_decision", entity_id=d.id)


def run_safely(db: Session, fn: Callable[[], Any], what: str) -> Any:
    """Run a decision hook without ever breaking the user's own action."""
    try:
        with db.begin_nested():
            return fn()
    except Exception:  # noqa: BLE001 - a failing decision must not fail the request that triggered it
        log.exception("decision hook %s failed", what)
        return None


# ===================================================================================== approvals and overrides


def _decision_for(db: Session, a: ActionApproval) -> AiDecision:
    d = db.execute(select(AiDecision).where(AiDecision.id == uuid.UUID(a.params["decision_id"])).with_for_update()
                   ).scalar_one_or_none()
    if d is None:
        raise NotFound()
    if d.status != "awaiting_approval":
        raise InvalidTransition(f"This decision is {d.status}")
    return d


def _execute(db: Session, ctx: AccessContext, a: ActionApproval) -> dict[str, Any]:
    d = _decision_for(db, a)
    _apply(db, d, "approved")
    if d.status == "failed":
        raise AppError(d.result.get("error", "Could not apply the decision"), code="decision_failed",
                       status_code=409)
    return {"decision_id": str(d.id), **(d.result or {})}


def _reject(db: Session, ctx: AccessContext, a: ActionApproval) -> None:
    d = _decision_for(db, a)
    d.status = "rejected"
    if d.decision_type in REJECTERS:
        REJECTERS[d.decision_type](db, d)


register_handler(ApprovalHandler("ai.decision", _execute, _reject))


def override(db: Session, ctx: AccessContext, decision_id: uuid.UUID, note: str) -> AiDecision:
    """Record that a person disagrees with an applied decision. The person then corrects the record by hand
    (e.g. changes the priority or reassigns the job); the AI's decision and the override stay in the log."""
    d = db.get(AiDecision, decision_id)
    if d is None or not ctx.can("view_ai_decisions", project_id=d.project_id):
        raise NotFound()
    ctx.require("override_ai_decision", project_id=d.project_id)
    if d.status not in ("applied", "approved", "blocked", "failed"):
        raise InvalidTransition(f"A decision that is {d.status} cannot be overridden")
    d.status, d.overridden_by, d.override_note = "overridden", ctx.user_id, note
    audit(db, ctx, "ai_decision.overridden", "ai_decision", d.id, project_id=d.project_id, changes={"note": note})
    return d


def has_statement(db: Session, project_id: uuid.UUID) -> bool:
    from app.modules.factoring.service import current_statement

    return current_statement(db, project_id) is not None
