"""Property factoring services: title deeds and cost sharing, the Written Statement of Services, funds, budgets,
quotations, contractor invoices and reviews, insurance and complaints.

Functions taking an `AccessContext` check permissions; the `*_as` / underscored helpers take an `actor_id` and are
also used by the AI decision engine, which acts within the limits of the published statement (see
`app.decisions`).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.utils import local_today, money, next_number, utcnow  # noqa: F401 (utcnow used by policies)
from app.modules.billing.models import Invoice
from app.modules.billing.service import OPEN_STATES, post_charges
from app.modules.factoring.models import (
    AiDecision,
    Budget,
    BudgetLine,
    ClaimEvent,
    Complaint,
    ComplaintEvent,
    ContractorInvoice,
    ContractorReview,
    CostGroup,
    CostShare,
    DeedResponsibility,
    FundTransaction,
    InsuranceClaim,
    InsurancePolicy,
    MaintenanceFund,
    Quote,
    QuoteRequest,
    ServiceStatement,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Project, StaffProfile, Unit, UnitOwnership, Vendor
from app.modules.platform_core.recipients import unit_residents, users_with_permission
from app.modules.platform_core.service import project_timezone
from app.modules.property.models import WorkOrder

DEFAULT_DEBT_STEPS: list[dict[str, Any]] = [
    {"step": "reminder", "days_overdue": 14, "label": "Friendly reminder", "needs_person": False},
    {"step": "second_reminder", "days_overdue": 28, "label": "Second reminder", "needs_person": False},
    {"step": "final_notice", "days_overdue": 42,
     "label": "Final notice before further action", "needs_person": False},
    {"step": "legal_referral", "days_overdue": 70, "label": "Referral for legal action", "needs_person": True},
]


def _project(db: Session, project_id: uuid.UUID) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise NotFound()
    return p


def today_for(db: Session, project_id: uuid.UUID) -> date:
    return local_today(project_timezone(db, project_id))


def managers(db: Session, project_id: uuid.UUID, perm: str = "manage_quotes") -> list[uuid.UUID]:
    return users_with_permission(db, perm, project_id=project_id, include_company=False)


def homeowners(db: Session, unit_id: uuid.UUID) -> list[uuid.UUID]:
    return unit_residents(db, unit_id, "view_factor_info")


def all_homeowners(db: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """Every homeowner (and tenant with delegated access) of every flat in the development."""
    out: list[uuid.UUID] = []
    for unit_id in db.execute(select(Unit.id).where(Unit.project_id == project_id)).scalars():
        out += [u for u in homeowners(db, unit_id) if u not in out]
    return out


# ===================================================================================================== title deeds


def create_cost_group(db: Session, ctx: AccessContext, data: Any) -> CostGroup:
    ctx.require("manage_deeds", project_id=data.project_id)
    if db.execute(select(CostGroup.id).where(CostGroup.project_id == data.project_id,
                                             CostGroup.code == data.code)).first():
        raise Conflict(f"A cost group with code {data.code} exists")
    g = CostGroup(**data.model_dump(exclude={"shares"}), created_by=ctx.user_id)
    db.add(g)
    db.flush()
    if data.shares:
        set_shares(db, ctx, g.id, data.shares)
    audit(db, ctx, "cost_group.created", "cost_group", g.id, project_id=g.project_id, changes={"code": g.code})
    return g


def set_shares(db: Session, ctx: AccessContext, group_id: uuid.UUID, shares: list[Any]) -> CostGroup:
    g = db.get(CostGroup, group_id)
    if g is None:
        raise NotFound()
    ctx.require("manage_deeds", project_id=g.project_id)
    total = sum((Decimal(str(s.share)) for s in shares), Decimal("0"))
    if abs(total - 1) > Decimal("0.0001"):
        raise ValidationFailed(f"Shares must add up to 1 (they add up to {total.normalize()})")
    unit_ids = [s.unit_id for s in shares]
    if len(set(unit_ids)) != len(unit_ids):
        raise ValidationFailed("A flat appears twice")
    found = set(db.execute(select(Unit.id).where(Unit.id.in_(unit_ids), Unit.project_id == g.project_id)).scalars())
    if found != set(unit_ids):
        raise ValidationFailed("Every flat must belong to this development")
    g.shares.clear()
    db.flush()
    for s in shares:
        g.shares.append(CostShare(unit_id=s.unit_id, share=Decimal(str(s.share))))
    db.flush()
    audit(db, ctx, "cost_group.shares_set", "cost_group", g.id, project_id=g.project_id,
          changes={"flats": len(shares)})
    return g


def apportion(db: Session, cost_group_id: uuid.UUID, amount: Decimal) -> list[tuple[uuid.UUID, Decimal]]:
    """Split `amount` over the group's flats by their deed shares. Pennies left by rounding go to the largest shares
    first, so the parts always add up to the amount exactly."""
    g = db.get(CostGroup, cost_group_id)
    if g is None or not g.shares:
        raise ValidationFailed("This cost group has no title-deed shares")
    amount = money(amount)
    parts = [(s.unit_id, s.share, (amount * s.share).quantize(Decimal("0.01"), rounding=ROUND_DOWN)) for s in g.shares]
    left = amount - sum(p[2] for p in parts)
    order = sorted(range(len(parts)), key=lambda i: (-parts[i][1], str(parts[i][0])))
    out = [[p[0], p[2]] for p in parts]
    i = 0
    while left > 0:
        out[order[i % len(order)]][1] += Decimal("0.01")
        left -= Decimal("0.01")
        i += 1
    return [(u, a) for u, a in out]


def add_responsibility(db: Session, ctx: AccessContext, data: Any) -> DeedResponsibility:
    ctx.require("manage_deeds", project_id=data.project_id)
    r = DeedResponsibility(**data.model_dump(), created_by=ctx.user_id)
    r.keywords = [k.strip().lower() for k in data.keywords if k.strip()]
    db.add(r)
    db.flush()
    audit(db, ctx, "deed_responsibility.created", "deed_responsibility", r.id, project_id=r.project_id,
          changes={"item": r.item, "responsibility": r.responsibility})
    return r


def responsibilities(db: Session, project_id: uuid.UUID) -> list[DeedResponsibility]:
    return list(db.execute(select(DeedResponsibility).where(DeedResponsibility.project_id == project_id)
                           .order_by(DeedResponsibility.responsibility, DeedResponsibility.item)).scalars())


def match_responsibility(db: Session, project_id: uuid.UUID, text: str) -> DeedResponsibility | None:
    """The deed item whose keywords best match `text` (most keyword hits, then longest keyword)."""
    t = text.lower()
    best, score = None, (0, 0)
    for r in responsibilities(db, project_id):
        hits = [k for k in r.keywords if k and k in t]
        s = (len(hits), max((len(k) for k in hits), default=0))
        if s > score:
            best, score = r, s
    return best


def cost_groups(db: Session, project_id: uuid.UUID) -> list[CostGroup]:
    return list(db.execute(select(CostGroup).where(CostGroup.project_id == project_id, CostGroup.is_active.is_(True))
                           .order_by(CostGroup.code)).scalars())


def group_for_unit(db: Session, project_id: uuid.UUID, unit_id: uuid.UUID | None) -> CostGroup | None:
    """The narrowest cost group containing the flat (a block before the whole development)."""
    groups = cost_groups(db, project_id)
    if unit_id is not None:
        mine = [g for g in groups if any(s.unit_id == unit_id for s in g.shares)]
        if mine:
            return min(mine, key=lambda g: len(g.shares))
    return max(groups, key=lambda g: len(g.shares), default=None)


# ======================================================================================= written statement of services


def current_statement(db: Session, project_id: uuid.UUID) -> ServiceStatement | None:
    return db.execute(select(ServiceStatement).where(ServiceStatement.project_id == project_id,
                                                     ServiceStatement.status == "published")
                      .order_by(ServiceStatement.version.desc()).limit(1)).scalar_one_or_none()


def statement_or_default(db: Session, project_id: uuid.UUID) -> ServiceStatement:
    """The published statement, or the platform defaults (unsaved) when none is published yet."""
    s = current_statement(db, project_id)
    if s is not None:
        return s
    return ServiceStatement(project_id=project_id, version=0, status="draft", effective_from=date.today(),
                            delegated_authority_limit=Decimal("500"), emergency_spend_limit=Decimal("1000"),
                            quotes_required_above=Decimal("1000"), quotes_required=2,
                            consultation_required_above=Decimal("5000"), emergency_response_hours=4,
                            urgent_response_days=3, routine_response_days=20, complaint_ack_days=5,
                            complaint_stage1_days=20, complaint_stage2_days=20,
                            invoice_tolerance_percent=Decimal("5"), debt_steps=DEFAULT_DEBT_STEPS,
                            management_fee=Decimal("0"), fee_frequency="quarterly", services_text="")


def publish_statement(db: Session, ctx: AccessContext, data: Any) -> ServiceStatement:
    """Publish a new version of the statement; the old one is kept as superseded and homeowners are told."""
    ctx.require("manage_deeds", project_id=data.project_id)
    fields = data.model_dump()
    if not fields.get("debt_steps"):
        fields["debt_steps"] = DEFAULT_DEBT_STEPS
    _check_debt_steps(fields["debt_steps"])
    if fields["quotes_required_above"] > fields["consultation_required_above"]:
        raise ValidationFailed("Quotes must be required at or below the homeowner consultation level")
    old = current_statement(db, data.project_id)
    version = (db.execute(select(func.max(ServiceStatement.version)).where(
        ServiceStatement.project_id == data.project_id)).scalar() or 0) + 1
    if old is not None:
        old.status = "superseded"
    s = ServiceStatement(**fields, version=version, status="published", published_at=utcnow(),
                         created_by=ctx.user_id)
    db.add(s)
    db.flush()
    audit(db, ctx, "statement.published", "service_statement", s.id, project_id=s.project_id,
          changes={"version": version, "delegated_authority_limit": s.delegated_authority_limit})
    notify(db, all_homeowners(db, s.project_id), title=f"Written Statement of Services updated (version {version})",
           body="The statement of the services we provide and how we charge for them has changed. You can read it "
                "under Development.", category="factoring", project_id=s.project_id, link="/development")
    return s


def _check_debt_steps(steps: list[dict[str, Any]]) -> None:
    days = [int(st["days_overdue"]) for st in steps]
    if days != sorted(days) or len(set(days)) != len(days):
        raise ValidationFailed("Debt recovery steps must be in order of days overdue")
    legal = [st for st in steps if st["step"] == "legal_referral"]
    if legal and not all(st.get("needs_person") for st in legal):
        raise ValidationFailed("A referral for legal action always needs a person's decision")


# ============================================================================================================ funds


def create_fund(db: Session, ctx: AccessContext, data: Any) -> MaintenanceFund:
    ctx.require("manage_funds", project_id=data.project_id)
    f = MaintenanceFund(**data.model_dump(), balance=Decimal("0"), created_by=ctx.user_id)
    db.add(f)
    db.flush()
    audit(db, ctx, "fund.created", "maintenance_fund", f.id, project_id=f.project_id, changes={"name": f.name})
    return f


def move_fund(db: Session, fund_id: uuid.UUID, *, kind: str, direction: str, amount: Decimal, description: str,
              actor_id: uuid.UUID | None, reference_type: str | None = None,
              reference_id: uuid.UUID | None = None) -> FundTransaction:
    f = db.execute(select(MaintenanceFund).where(MaintenanceFund.id == fund_id).with_for_update()).scalar_one_or_none()
    if f is None:
        raise NotFound()
    amount = money(amount)
    if amount <= 0:
        raise ValidationFailed("Amount must be positive")
    new_balance = f.balance + amount if direction == "in" else f.balance - amount
    if new_balance < 0 and f.kind != "float":
        raise ValidationFailed(f"{f.name} holds {f.balance}; it cannot pay {amount}")
    f.balance = new_balance
    t = FundTransaction(fund_id=f.id, project_id=f.project_id, kind=kind, direction=direction, amount=amount,
                        balance_after=new_balance, description=description[:300], created_by=actor_id,
                        reference_type=reference_type, reference_id=reference_id)
    db.add(t)
    db.flush()
    return t


def record_fund_movement(db: Session, ctx: AccessContext, fund_id: uuid.UUID, data: Any) -> FundTransaction:
    f = db.get(MaintenanceFund, fund_id)
    if f is None:
        raise NotFound()
    ctx.require("manage_funds", project_id=f.project_id)
    t = move_fund(db, fund_id, kind=data.kind, direction=data.direction, amount=data.amount,
                  description=data.description, actor_id=ctx.user_id)
    audit(db, ctx, "fund.moved", "maintenance_fund", f.id, project_id=f.project_id,
          changes={"kind": data.kind, "direction": data.direction, "amount": t.amount})
    return t


def funds(db: Session, project_id: uuid.UUID) -> list[MaintenanceFund]:
    return list(db.execute(select(MaintenanceFund).where(MaintenanceFund.project_id == project_id,
                                                         MaintenanceFund.is_active.is_(True))
                           .order_by(MaintenanceFund.kind, MaintenanceFund.name)).scalars())


def fund_for(db: Session, project_id: uuid.UUID, cost_group_id: uuid.UUID | None) -> MaintenanceFund | None:
    """The float paying day-to-day costs of a group (the development's float if the group has none)."""
    fs = [f for f in funds(db, project_id) if f.kind == "float"]
    return next((f for f in fs if f.cost_group_id == cost_group_id), None) or next(
        (f for f in fs if f.cost_group_id is None), None) or (fs[0] if fs else None)


# ========================================================================================================== budgets


def create_budget(db: Session, ctx: AccessContext, data: Any) -> Budget:
    ctx.require("manage_funds", project_id=data.project_id)
    if data.period_end <= data.period_start:
        raise ValidationFailed("The budget must end after it starts")
    b = Budget(project_id=data.project_id, label=data.label, period_start=data.period_start,
               period_end=data.period_end, explanation=data.explanation, created_by=ctx.user_id)
    for ln in data.lines:
        b.lines.append(BudgetLine(project_id=data.project_id, category=ln.category, cost_group_id=ln.cost_group_id,
                                  amount=money(ln.amount), explanation=ln.explanation))
    db.add(b)
    db.flush()
    audit(db, ctx, "budget.created", "budget", b.id, project_id=b.project_id, changes={"label": b.label})
    return b


def set_budget_status(db: Session, ctx: AccessContext, budget_id: uuid.UUID, status: str) -> Budget:
    b = db.get(Budget, budget_id)
    if b is None:
        raise NotFound()
    ctx.require("manage_funds", project_id=b.project_id)
    allowed = {"draft": {"proposed"}, "proposed": {"approved", "draft"}, "approved": set()}
    if status not in allowed[b.status]:
        raise InvalidTransition(f"A {b.status} budget cannot become {status}")
    b.status = status
    if status == "approved":
        b.approved_at, b.approved_by = utcnow(), ctx.user_id
    if status == "proposed":
        notify(db, all_homeowners(db, b.project_id),
               title=f"Proposed budget: {b.label}", body="See how the money will be spent and why under Development.",
               category="factoring", project_id=b.project_id, link="/development")
    audit(db, ctx, f"budget.{status}", "budget", b.id, project_id=b.project_id)
    return b


def budget_report(db: Session, b: Budget) -> dict[str, Any]:
    """Budget against spending: approved or paid contractor invoices received within the budget period, by the
    trade of the job they were for (falls back to "repairs")."""
    rows = db.execute(select(ContractorInvoice, WorkOrder.title).outerjoin(
        WorkOrder, WorkOrder.id == ContractorInvoice.work_order_id).where(
        ContractorInvoice.project_id == b.project_id, ContractorInvoice.status.in_(("approved", "paid")),
        ContractorInvoice.received_on >= b.period_start, ContractorInvoice.received_on <= b.period_end)).all()
    spent: dict[str, Decimal] = {}
    cats = {ln.category for ln in b.lines}
    for inv, _title in rows:
        cat = _invoice_category(db, inv)
        cat = cat if cat in cats else "repairs"
        spent[cat] = spent.get(cat, Decimal("0")) + inv.total
    lines = [{"category": ln.category, "cost_group_id": str(ln.cost_group_id) if ln.cost_group_id else None,
              "budget": str(ln.amount), "spent": str(money(spent.get(ln.category, 0))),
              "explanation": ln.explanation} for ln in b.lines]
    total_budget = sum((ln.amount for ln in b.lines), Decimal("0"))
    total_spent = sum(spent.values(), Decimal("0"))
    return {"id": str(b.id), "label": b.label, "status": b.status, "period_start": b.period_start.isoformat(),
            "period_end": b.period_end.isoformat(), "explanation": b.explanation, "lines": lines,
            "total_budget": str(money(total_budget)), "total_spent": str(money(total_spent))}


def _invoice_category(db: Session, inv: ContractorInvoice) -> str:
    if inv.work_order_id:
        q = db.execute(select(QuoteRequest.category).where(QuoteRequest.work_order_id == inv.work_order_id)).scalar()
        if q:
            return q
        wo = db.get(WorkOrder, inv.work_order_id)
        if wo is not None and wo.service_request_id:
            from app.modules.property.models import ServiceRequest

            sr = db.get(ServiceRequest, wo.service_request_id)
            if sr is not None:
                return sr.category.code
    return "repairs"


# ======================================================================================================= contractors


def contractor_vendor_ids(db: Session, ctx: AccessContext) -> list[uuid.UUID]:
    return list(db.execute(select(StaffProfile.vendor_id).where(
        StaffProfile.user_id == ctx.user_id, StaffProfile.vendor_id.is_not(None),
        StaffProfile.is_active.is_(True))).scalars())


def eligible_contractors(db: Session, project_id: uuid.UUID, trade: str | None, on: date) -> list[Vendor]:
    """Approved, active contractors with in-date insurance, matching the trade (any trade if none match)."""
    vs = list(db.execute(select(Vendor).where(Vendor.is_active.is_(True), Vendor.is_approved.is_(True))).scalars())
    vs = [v for v in vs if v.insurance_expiry is None or v.insurance_expiry >= on]
    if trade:
        matching = [v for v in vs if trade in (v.services or []) or "general" in (v.services or [])]
        vs = matching
    return vs


def contractor_scores(db: Session, vendor_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """Average review scores, share of jobs to standard and open jobs per contractor."""
    out: dict[uuid.UUID, dict[str, Any]] = {v: {"reviews": 0, "quality": None, "timeliness": None,
                                                "to_standard": None, "open_jobs": 0} for v in vendor_ids}
    if not vendor_ids:
        return out
    reviews = db.execute(select(ContractorReview).where(ContractorReview.vendor_id.in_(vendor_ids))).scalars().all()
    for r in reviews:
        o = out[r.vendor_id]
        o.setdefault("_q", []).append(r.quality)
        o.setdefault("_t", []).append(r.timeliness)
        o.setdefault("_s", []).append(1 if r.to_standard else 0)
    for o in out.values():
        qs, ts, ss = o.pop("_q", []), o.pop("_t", []), o.pop("_s", [])
        o["reviews"] = len(qs)
        if qs:
            o["quality"] = round(sum(qs) / len(qs), 2)
            o["timeliness"] = round(sum(ts) / len(ts), 2)
            o["to_standard"] = round(sum(ss) / len(ss), 2)
    for vid, n in db.execute(select(WorkOrder.vendor_id, func.count()).where(
            WorkOrder.vendor_id.in_(vendor_ids),
            WorkOrder.status.in_(("open", "assigned", "scheduled", "in_progress", "on_hold"))).group_by(
            WorkOrder.vendor_id)).all():
        out[vid]["open_jobs"] = int(n)
    return out


def score_value(s: dict[str, Any]) -> float:
    """0..1 performance score; contractors without reviews start at a neutral 0.6."""
    if not s["reviews"]:
        return 0.6
    return round(0.4 * (s["quality"] / 5) + 0.3 * (s["timeliness"] / 5) + 0.3 * s["to_standard"], 3)


def create_quote_request(db: Session, *, project_id: uuid.UUID, title: str, scope: str, category: str,
                         quotes_needed: int, vendor_ids: list[uuid.UUID], due_date: date, actor_id: uuid.UUID | None,
                         tower_id: uuid.UUID | None = None, service_request_id: uuid.UUID | None = None,
                         cost_group_id: uuid.UUID | None = None,
                         estimated_cost: Decimal | None = None) -> QuoteRequest:
    if not vendor_ids:
        raise ValidationFailed("Invite at least one approved contractor")
    qr = QuoteRequest(number=next_number(db, "quote_request", "QR"), project_id=project_id, tower_id=tower_id,
                      service_request_id=service_request_id, cost_group_id=cost_group_id, category=category,
                      title=title[:200], scope=scope, estimated_cost=estimated_cost, quotes_needed=quotes_needed,
                      invited_vendor_ids=list(vendor_ids), due_date=due_date, created_by=actor_id)
    db.add(qr)
    db.flush()
    contractors = list(db.execute(select(StaffProfile.user_id).where(StaffProfile.vendor_id.in_(vendor_ids),
                                                                     StaffProfile.is_active.is_(True))).scalars())
    notify(db, contractors, title=f"Quotation requested: {qr.title}", body=f"Please quote by {due_date:%d %b %Y}.",
           category="quote", project_id=project_id, link="/quotes", entity_type="quote_request", entity_id=qr.id)
    return qr


def request_quotes(db: Session, ctx: AccessContext, data: Any) -> QuoteRequest:
    ctx.require("manage_quotes", project_id=data.project_id)
    today = today_for(db, data.project_id)
    ok = {v.id for v in eligible_contractors(db, data.project_id, None, today)}
    bad = [v for v in data.vendor_ids if v not in ok]
    if bad:
        raise ValidationFailed("Only approved contractors with in-date insurance can be invited")
    qr = create_quote_request(db, project_id=data.project_id, title=data.title, scope=data.scope,
                              category=data.category, quotes_needed=data.quotes_needed, vendor_ids=data.vendor_ids,
                              due_date=data.due_date, actor_id=ctx.user_id, cost_group_id=data.cost_group_id,
                              estimated_cost=data.estimated_cost)
    audit(db, ctx, "quote_request.created", "quote_request", qr.id, project_id=qr.project_id,
          changes={"invited": len(data.vendor_ids)})
    return qr


def submit_quote(db: Session, ctx: AccessContext, qr_id: uuid.UUID, data: Any) -> Quote:
    qr = db.execute(select(QuoteRequest).where(QuoteRequest.id == qr_id).with_for_update()).scalar_one_or_none()
    if qr is None:
        raise NotFound()
    mine = [v for v in contractor_vendor_ids(db, ctx) if v in qr.invited_vendor_ids]
    if not mine or not ctx.can("submit_quote", project_id=qr.project_id):
        raise NotFound()
    if qr.status != "open":
        raise InvalidTransition("This quotation request is closed")
    if db.execute(select(Quote.id).where(Quote.quote_request_id == qr.id, Quote.vendor_id == mine[0])).first():
        raise Conflict("You have already quoted for this work")
    q = Quote(quote_request_id=qr.id, project_id=qr.project_id, vendor_id=mine[0], amount=money(data.amount),
              vat=money(data.vat), timescale_days=data.timescale_days, valid_until=data.valid_until,
              notes=data.notes, submitted_by=ctx.user_id)
    db.add(q)
    db.flush()
    db.refresh(qr)
    audit(db, ctx, "quote.submitted", "quote", q.id, project_id=qr.project_id, changes={"amount": q.amount})
    from app.decisions.hooks import after_quote

    after_quote(db, qr)
    return q


def visible_quote_requests(db: Session, ctx: AccessContext, project_id: uuid.UUID | None = None,
                           status: str | None = None) -> list[QuoteRequest]:
    stmt = select(QuoteRequest)
    if ctx.has_permission_anywhere("manage_quotes") or ctx.has_permission_anywhere("view_ai_decisions"):
        stmt = stmt.where(ctx.clause(QuoteRequest, "manage_quotes") | ctx.clause(QuoteRequest, "view_ai_decisions"))
    else:
        mine = contractor_vendor_ids(db, ctx)
        if not mine:
            return []
        stmt = stmt.where(QuoteRequest.invited_vendor_ids.overlap(mine))
    if project_id:
        stmt = stmt.where(QuoteRequest.project_id == project_id)
    if status:
        stmt = stmt.where(QuoteRequest.status == status)
    return list(db.execute(stmt.order_by(QuoteRequest.created_at.desc()).limit(200)).scalars())


def quote_request_out(db: Session, ctx: AccessContext, qr: QuoteRequest) -> dict[str, Any]:
    staff = ctx.can("manage_quotes", project_id=qr.project_id) or ctx.can("view_ai_decisions",
                                                                          project_id=qr.project_id)
    mine = set(contractor_vendor_ids(db, ctx))
    names = dict(db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(qr.invited_vendor_ids))).all())
    quotes = [{"id": str(q.id), "vendor_id": str(q.vendor_id), "vendor": names.get(q.vendor_id),
               "amount": str(q.amount), "vat": str(q.vat), "timescale_days": q.timescale_days,
               "valid_until": q.valid_until.isoformat() if q.valid_until else None, "notes": q.notes,
               "status": q.status} for q in qr.quotes if staff or q.vendor_id in mine]
    return {"id": str(qr.id), "number": qr.number, "project_id": str(qr.project_id), "title": qr.title,
            "scope": qr.scope, "category": qr.category, "status": qr.status, "due_date": qr.due_date.isoformat(),
            "quotes_needed": qr.quotes_needed, "quotes_received": len(qr.quotes),
            "estimated_cost": str(qr.estimated_cost) if staff and qr.estimated_cost is not None else None,
            "invited": [names.get(v) for v in qr.invited_vendor_ids] if staff else None,
            "awarded_quote_id": str(qr.awarded_quote_id) if qr.awarded_quote_id else None,
            "work_order_id": str(qr.work_order_id) if qr.work_order_id else None,
            "service_request_id": str(qr.service_request_id) if qr.service_request_id else None,
            "quoted": bool(mine & {q.vendor_id for q in qr.quotes}), "quotes": quotes,
            "created_at": qr.created_at.isoformat() if qr.created_at else None}


def award_quote(db: Session, qr: QuoteRequest, quote: Quote, *, actor_id: uuid.UUID | None,
                note: str | None = None) -> WorkOrder:
    """Accept one quote, decline the others and instruct the contractor with a work order at the quoted price."""
    if qr.status not in ("open", "consulting"):
        raise InvalidTransition(f"This quotation request is {qr.status}")
    for q in qr.quotes:
        q.status = "accepted" if q.id == quote.id else "declined"
    wo = instruct(db, project_id=qr.project_id, vendor_id=quote.vendor_id, title=qr.title, scope=qr.scope,
                  estimated_cost=quote.amount + quote.vat, service_request_id=qr.service_request_id,
                  tower_id=qr.tower_id, actor_id=actor_id, note=note or f"Quote {qr.number} accepted",
                  priority="medium")
    qr.status, qr.awarded_quote_id, qr.work_order_id = "awarded", quote.id, wo.id
    db.flush()
    return wo


def instruct(db: Session, *, project_id: uuid.UUID, vendor_id: uuid.UUID, title: str, scope: str | None,
             estimated_cost: Decimal, actor_id: uuid.UUID | None, service_request_id: uuid.UUID | None = None,
             tower_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None, priority: str = "medium",
             note: str | None = None) -> WorkOrder:
    """Instruct a contractor: a work order assigned to them. Used by the AI within its limits and after approvals."""
    from app.modules.property import service as ps
    from app.modules.property.models import ServiceRequest, WorkOrderEvent

    project = _project(db, project_id)
    sr = None
    if service_request_id:
        sr = db.get(ServiceRequest, service_request_id)
        if sr is not None:
            # common repairs are done to the common parts, not inside the reporter's flat
            tower_id = tower_id or sr.tower_id
    wo = WorkOrder(number=next_number(db, f"wo:{project.code}", f"WO-{project.code}"), project_id=project_id,
                   tower_id=tower_id, unit_id=unit_id, service_request_id=service_request_id,
                   source="request" if sr is not None else "factor", title=title[:200], scope=scope,
                   checklist=[], status="open", priority=priority, estimated_cost=money(estimated_cost),
                   created_by=actor_id)
    db.add(wo)
    db.flush()
    db.add(WorkOrderEvent(work_order_id=wo.id, project_id=project_id, to_status="open", actor_id=actor_id, note=note))
    ps._assign(db, None, wo, None, vendor_id, None)
    if sr is not None:
        sr.responded_at = sr.responded_at or utcnow()
        if sr.status in ("open", "acknowledged", "reopened"):
            ps._event(db, sr, "assigned", actor_id, f"Contractor instructed ({wo.number})")
    return wo


def submit_invoice(db: Session, ctx: AccessContext, data: Any) -> ContractorInvoice:
    """A contractor (or the office for them) records an invoice for an instructed job."""
    wo = db.get(WorkOrder, data.work_order_id)
    if wo is None:
        raise NotFound()
    staff = ctx.can("manage_funds", project_id=wo.project_id) or ctx.can("pay_contractors", project_id=wo.project_id)
    if not staff:
        if wo.vendor_id not in contractor_vendor_ids(db, ctx) or not ctx.can("submit_quote", project_id=wo.project_id):
            raise NotFound()
    if wo.vendor_id is None:
        raise ValidationFailed("This job has no contractor")
    if wo.status not in ("completed", "closed"):
        raise InvalidTransition("Invoice the job once the work is completed")
    if db.execute(select(ContractorInvoice.id).where(ContractorInvoice.vendor_id == wo.vendor_id,
                                                     ContractorInvoice.supplier_reference == data.supplier_reference)
                  ).first():
        raise Conflict(f"Invoice {data.supplier_reference} has already been received")
    sr_unit = None
    if wo.service_request_id:
        from app.modules.property.models import ServiceRequest

        sr = db.get(ServiceRequest, wo.service_request_id)
        sr_unit = sr.unit_id if sr else None
    group = db.execute(select(QuoteRequest.cost_group_id).where(QuoteRequest.work_order_id == wo.id)).scalar()
    if group is None:
        g = group_for_unit(db, wo.project_id, sr_unit or wo.unit_id)
        group = g.id if g else None
    inv = ContractorInvoice(project_id=wo.project_id, vendor_id=wo.vendor_id, work_order_id=wo.id,
                            cost_group_id=group, fund_id=(f.id if (f := fund_for(db, wo.project_id, group)) else None),
                            supplier_reference=data.supplier_reference, description=data.description or wo.title,
                            amount=money(data.amount), vat=money(data.vat), total=money(data.amount + data.vat),
                            received_on=today_for(db, wo.project_id), created_by=ctx.user_id)
    db.add(inv)
    db.flush()
    audit(db, ctx, "contractor_invoice.received", "contractor_invoice", inv.id, project_id=inv.project_id,
          changes={"total": inv.total, "reference": inv.supplier_reference})
    from app.decisions.hooks import after_invoice

    after_invoice(db, inv)
    return inv


def approve_invoice(db: Session, inv: ContractorInvoice, *, actor_id: uuid.UUID | None) -> dict[str, Any]:
    """Approve for payment and recharge the cost to the homeowners of the cost group by their deed shares."""
    if inv.status not in ("received", "held"):
        raise InvalidTransition(f"This invoice is {inv.status}")
    inv.status, inv.approved_at, inv.held_reason = "approved", utcnow(), None
    recharged = recharge(db, inv, actor_id=actor_id)
    return {"invoice_id": str(inv.id), "recharged_flats": recharged}


def recharge(db: Session, inv: ContractorInvoice, *, actor_id: uuid.UUID | None) -> int:
    if inv.recharged or inv.cost_group_id is None:
        return 0
    vendor = db.get(Vendor, inv.vendor_id)
    parts = apportion(db, inv.cost_group_id, inv.total)
    group = db.get(CostGroup, inv.cost_group_id)
    for unit_id, amount in parts:
        if amount <= 0:
            continue
        post_charges(db, unit_id=unit_id, charge_code="common_repairs", actor_id=actor_id, lines=[{
            "description": f"{inv.description} ({vendor.name if vendor else 'contractor'}, invoice "
                           f"{inv.supplier_reference}) - your share of {group.name if group else 'common costs'}",
            "amount": amount, "tax_rate": 0, "source_type": "contractor_invoice_share",
            "source_id": uuid.uuid5(inv.id, str(unit_id))}])
    inv.recharged = True
    return len(parts)


def hold_invoice(db: Session, inv: ContractorInvoice, reason: str) -> None:
    if inv.status not in ("received", "held"):
        raise InvalidTransition(f"This invoice is {inv.status}")
    inv.status, inv.held_reason = "held", reason


def pay_invoice(db: Session, ctx: AccessContext, inv_id: uuid.UUID, reference: str) -> ContractorInvoice:
    inv = db.execute(select(ContractorInvoice).where(ContractorInvoice.id == inv_id).with_for_update()
                     ).scalar_one_or_none()
    if inv is None:
        raise NotFound()
    ctx.require("pay_contractors", project_id=inv.project_id)
    if inv.status != "approved":
        raise InvalidTransition("Only approved invoices can be paid")
    inv.status, inv.paid_at, inv.payment_reference = "paid", utcnow(), reference
    if inv.fund_id:
        move_fund(db, inv.fund_id, kind="expenditure", direction="out", amount=inv.total, actor_id=ctx.user_id,
                  description=f"Paid {inv.supplier_reference}: {inv.description}",
                  reference_type="contractor_invoice", reference_id=inv.id)
    audit(db, ctx, "contractor_invoice.paid", "contractor_invoice", inv.id, project_id=inv.project_id,
          changes={"reference": reference, "total": inv.total})
    return inv


def invoice_out(db: Session, inv: ContractorInvoice) -> dict[str, Any]:
    v = db.get(Vendor, inv.vendor_id)
    wo = db.get(WorkOrder, inv.work_order_id) if inv.work_order_id else None
    g = db.get(CostGroup, inv.cost_group_id) if inv.cost_group_id else None
    return {"id": str(inv.id), "project_id": str(inv.project_id), "vendor": v.name if v else None,
            "vendor_id": str(inv.vendor_id), "work_order": wo.number if wo else None,
            "work_order_id": str(inv.work_order_id) if inv.work_order_id else None,
            "supplier_reference": inv.supplier_reference, "description": inv.description, "amount": str(inv.amount),
            "vat": str(inv.vat), "total": str(inv.total), "received_on": inv.received_on.isoformat(),
            "status": inv.status, "held_reason": inv.held_reason, "cost_group": g.name if g else None,
            "recharged": inv.recharged, "payment_reference": inv.payment_reference,
            "paid_at": inv.paid_at.isoformat() if inv.paid_at else None}


def review_contractor(db: Session, wo: WorkOrder, *, quality: int, timeliness: int, to_standard: bool,
                      notes: str | None, source: str, actor_id: uuid.UUID | None) -> ContractorReview:
    r = db.execute(select(ContractorReview).where(ContractorReview.work_order_id == wo.id)).scalar_one_or_none()
    if r is None:
        r = ContractorReview(project_id=wo.project_id, vendor_id=wo.vendor_id, work_order_id=wo.id)
        db.add(r)
    r.quality, r.timeliness, r.to_standard, r.notes = quality, timeliness, to_standard, notes
    r.source, r.reviewed_by = source, actor_id
    db.flush()
    s = contractor_scores(db, [wo.vendor_id])[wo.vendor_id]
    v = db.get(Vendor, wo.vendor_id)
    if v is not None and s["quality"] is not None:
        v.rating = Decimal(str(round((s["quality"] + s["timeliness"]) / 2, 2)))
    return r


# ========================================================================================================= insurance


def create_policy(db: Session, ctx: AccessContext, data: Any) -> InsurancePolicy:
    ctx.require("manage_insurance", project_id=data.project_id)
    if data.end_date <= data.start_date:
        raise ValidationFailed("The policy must end after it starts")
    p = InsurancePolicy(**data.model_dump(), created_by=ctx.user_id)
    db.add(p)
    db.flush()
    audit(db, ctx, "insurance_policy.created", "insurance_policy", p.id, project_id=p.project_id,
          changes={"insurer": p.insurer, "end_date": p.end_date})
    return p


def renew_policy(db: Session, ctx: AccessContext, policy_id: uuid.UUID, data: Any) -> InsurancePolicy:
    old = db.get(InsurancePolicy, policy_id)
    if old is None:
        raise NotFound()
    ctx.require("manage_insurance", project_id=old.project_id)
    if old.status not in ("active", "renewing"):
        raise InvalidTransition(f"This policy is {old.status}")
    new = InsurancePolicy(project_id=old.project_id, cost_group_id=old.cost_group_id, insurer=data.insurer,
                          broker=data.broker, policy_number=data.policy_number, cover=old.cover,
                          sum_insured=data.sum_insured, premium=data.premium, excess=data.excess,
                          start_date=old.end_date, end_date=data.end_date, valuation_date=data.valuation_date,
                          created_by=ctx.user_id)
    old.status = "renewed"
    db.add(new)
    db.flush()
    notify(db, all_homeowners(db, old.project_id),
           title="Buildings insurance renewed", body=f"{new.insurer}, policy {new.policy_number}, to "
                                                     f"{new.end_date:%d %b %Y}. Premium {new.premium}.",
           category="factoring", project_id=old.project_id, link="/development")
    audit(db, ctx, "insurance_policy.renewed", "insurance_policy", new.id, project_id=new.project_id,
          changes={"from": str(old.id), "premium": new.premium})
    return new


def active_policy(db: Session, project_id: uuid.UUID, on: date) -> InsurancePolicy | None:
    return db.execute(select(InsurancePolicy).where(
        InsurancePolicy.project_id == project_id, InsurancePolicy.status.in_(("active", "renewing")),
        InsurancePolicy.start_date <= on, InsurancePolicy.end_date >= on).order_by(
        InsurancePolicy.end_date.desc()).limit(1)).scalar_one_or_none()


CLAIM_FLOW = {"reported": {"notified", "withdrawn"}, "notified": {"loss_adjuster", "approved", "declined", "withdrawn"},
              "loss_adjuster": {"approved", "declined", "withdrawn"}, "approved": {"repairs", "settled"},
              "repairs": {"settled"}, "settled": set(), "declined": set(), "withdrawn": set()}


def open_claim(db: Session, *, project_id: uuid.UUID, peril: str, description: str, incident_date: date,
               actor_id: uuid.UUID | None, unit_id: uuid.UUID | None = None,
               service_request_id: uuid.UUID | None = None, estimated_cost: Decimal | None = None,
               note: str | None = None) -> InsuranceClaim:
    pol = active_policy(db, project_id, incident_date)
    c = InsuranceClaim(number=next_number(db, "insurance_claim", "CLM"), project_id=project_id,
                       policy_id=pol.id if pol else None, unit_id=unit_id, service_request_id=service_request_id,
                       raised_by=actor_id, incident_date=incident_date, peril=peril, description=description,
                       estimated_cost=estimated_cost, excess=pol.excess if pol else None, created_by=actor_id)
    db.add(c)
    db.flush()
    db.add(ClaimEvent(claim_id=c.id, to_status="reported", note=note, actor_id=actor_id))
    notify(db, managers(db, project_id, "manage_insurance"), title=f"Possible insurance claim {c.number}",
           body=description[:200], category="insurance", project_id=project_id, link="/insurance",
           entity_type="insurance_claim", entity_id=c.id, priority="high")
    return c


def report_claim(db: Session, ctx: AccessContext, data: Any) -> InsuranceClaim:
    unit = db.get(Unit, data.unit_id) if data.unit_id else None
    project_id = unit.project_id if unit else data.project_id
    ctx.require("report_insurance_claim", project_id=project_id, unit_id=unit.id if unit else None)
    c = open_claim(db, project_id=project_id, peril=data.peril, description=data.description,
                   incident_date=data.incident_date, actor_id=ctx.user_id, unit_id=unit.id if unit else None)
    audit(db, ctx, "insurance_claim.reported", "insurance_claim", c.id, project_id=project_id)
    return c


def move_claim(db: Session, ctx: AccessContext, claim_id: uuid.UUID, data: Any) -> InsuranceClaim:
    c = db.get(InsuranceClaim, claim_id)
    if c is None:
        raise NotFound()
    ctx.require("manage_insurance", project_id=c.project_id)
    if data.status not in CLAIM_FLOW[c.status]:
        raise InvalidTransition(f"A {c.status} claim cannot become {data.status}")
    c.status = data.status
    for f in ("insurer_reference", "loss_adjuster", "settlement_amount"):
        if getattr(data, f) is not None:
            setattr(c, f, getattr(data, f))
    db.add(ClaimEvent(claim_id=c.id, to_status=data.status, note=data.note, actor_id=ctx.user_id))
    if c.raised_by:
        notify(db, [c.raised_by], title=f"Insurance claim {c.number}: {data.status.replace('_', ' ')}",
               body=data.note, category="insurance", project_id=c.project_id, link="/development")
    audit(db, ctx, "insurance_claim.moved", "insurance_claim", c.id, project_id=c.project_id,
          changes={"status": data.status})
    return c


def claim_out(c: InsuranceClaim) -> dict[str, Any]:
    return {"id": str(c.id), "number": c.number, "project_id": str(c.project_id), "peril": c.peril,
            "description": c.description, "incident_date": c.incident_date.isoformat(), "status": c.status,
            "estimated_cost": str(c.estimated_cost) if c.estimated_cost is not None else None,
            "excess": str(c.excess) if c.excess is not None else None, "insurer_reference": c.insurer_reference,
            "loss_adjuster": c.loss_adjuster,
            "settlement_amount": str(c.settlement_amount) if c.settlement_amount is not None else None,
            "unit_id": str(c.unit_id) if c.unit_id else None,
            "service_request_id": str(c.service_request_id) if c.service_request_id else None,
            "events": [{"status": e.to_status, "note": e.note, "at": e.created_at.isoformat() if e.created_at else None}
                       for e in c.events]}


# ======================================================================================================== complaints


def _add_days(d: date, days: int) -> date:
    """Working days (Monday to Friday)."""
    out = d
    while days > 0:
        out += timedelta(days=1)
        if out.weekday() < 5:
            days -= 1
    return out


def raise_complaint(db: Session, ctx: AccessContext, data: Any) -> Complaint:
    unit = db.get(Unit, data.unit_id) if data.unit_id else None
    project_id = unit.project_id if unit else data.project_id
    ctx.require("raise_complaint", project_id=project_id, unit_id=unit.id if unit else None)
    st = statement_or_default(db, project_id)
    today = today_for(db, project_id)
    c = Complaint(number=next_number(db, "complaint", "CMP"), project_id=project_id,
                  unit_id=unit.id if unit else None, raised_by=ctx.user_id, subject=data.subject[:200],
                  description=data.description, category=data.category, stage=1, status="open",
                  ack_due=_add_days(today, st.complaint_ack_days),
                  response_due=_add_days(today, st.complaint_stage1_days))
    db.add(c)
    db.flush()
    db.add(ComplaintEvent(complaint_id=c.id, to_status="open", stage=1, note=None, actor_id=ctx.user_id))
    audit(db, ctx, "complaint.raised", "complaint", c.id, project_id=project_id, changes={"category": c.category})
    from app.decisions.hooks import after_complaint

    after_complaint(db, c)
    return c


def acknowledge_complaint(db: Session, c: Complaint, *, actor_id: uuid.UUID | None, note: str) -> None:
    if c.status not in ("open", "escalated"):
        return
    c.status, c.acknowledged_at = "acknowledged", utcnow()
    db.add(ComplaintEvent(complaint_id=c.id, to_status="acknowledged", stage=c.stage, note=note, actor_id=actor_id))
    if c.raised_by:
        notify(db, [c.raised_by], title=f"Complaint {c.number} received (stage {c.stage})", body=note,
               category="complaint", project_id=c.project_id, link="/complaints")


def respond_complaint(db: Session, ctx: AccessContext, complaint_id: uuid.UUID, response: str) -> Complaint:
    c = db.get(Complaint, complaint_id)
    if c is None:
        raise NotFound()
    ctx.require("manage_complaints", project_id=c.project_id)
    if c.status not in ("open", "acknowledged", "escalated"):
        raise InvalidTransition(f"This complaint is {c.status}")
    c.status, c.responded_at, c.response, c.responded_by = "responded", utcnow(), response, ctx.user_id
    if c.stage == 2:
        c.status, c.closed_at = "closed", utcnow()
    db.add(ComplaintEvent(complaint_id=c.id, to_status=c.status, stage=c.stage, note=response, actor_id=ctx.user_id))
    tail = (" This is our final response. If you are not satisfied you can apply to the First-tier Tribunal for "
            "Scotland (Housing and Property Chamber).") if c.stage == 2 else (
        " If you are not satisfied, you can take your complaint to stage 2 from the Complaints page.")
    if c.raised_by:
        notify(db, [c.raised_by], title=f"Response to complaint {c.number} (stage {c.stage})",
               body=response[:400] + tail, category="complaint", project_id=c.project_id, link="/complaints")
    audit(db, ctx, "complaint.responded", "complaint", c.id, project_id=c.project_id, changes={"stage": c.stage})
    return c


def escalate_complaint(db: Session, ctx: AccessContext, complaint_id: uuid.UUID, reason: str) -> Complaint:
    c = db.get(Complaint, complaint_id)
    if c is None or c.raised_by != ctx.user_id:
        raise NotFound()
    if c.stage != 1 or c.status != "responded":
        raise InvalidTransition("A complaint can go to stage 2 once the stage 1 response has been given")
    st = statement_or_default(db, c.project_id)
    today = today_for(db, c.project_id)
    c.stage, c.status, c.response_due = 2, "escalated", _add_days(today, st.complaint_stage2_days)
    c.ack_due = _add_days(today, st.complaint_ack_days)
    db.add(ComplaintEvent(complaint_id=c.id, to_status="escalated", stage=2, note=reason, actor_id=ctx.user_id))
    notify(db, managers(db, c.project_id, "manage_complaints"), title=f"Complaint {c.number} taken to stage 2",
           body=reason[:200], category="complaint", project_id=c.project_id, link="/complaints", priority="high")
    audit(db, ctx, "complaint.escalated", "complaint", c.id, project_id=c.project_id)
    return c


def complaint_out(c: Complaint) -> dict[str, Any]:
    return {"id": str(c.id), "number": c.number, "project_id": str(c.project_id),
            "unit_id": str(c.unit_id) if c.unit_id else None, "raised_by": str(c.raised_by) if c.raised_by else None,
            "subject": c.subject, "description": c.description,
            "category": c.category, "stage": c.stage, "status": c.status,
            "received_at": c.received_at.isoformat() if c.received_at else None,
            "ack_due": c.ack_due.isoformat() if c.ack_due else None,
            "response_due": c.response_due.isoformat() if c.response_due else None,
            "response": c.response, "responded_at": c.responded_at.isoformat() if c.responded_at else None,
            "events": [{"status": e.to_status, "stage": e.stage, "note": e.note,
                        "at": e.created_at.isoformat() if e.created_at else None} for e in c.events]}


# ========================================================================================================== arrears


def overdue_by_unit(db: Session, project_id: uuid.UUID, as_of: date) -> list[dict[str, Any]]:
    rows = db.execute(select(Invoice.unit_id, func.min(Invoice.due_date),
                             func.sum(Invoice.total - Invoice.amount_paid - Invoice.amount_waived)).where(
        Invoice.project_id == project_id, Invoice.status.in_(OPEN_STATES), Invoice.due_date < as_of).group_by(
        Invoice.unit_id)).all()
    return [{"unit_id": u, "oldest_due_date": d, "amount": money(a), "days_overdue": (as_of - d).days}
            for u, d, a in rows if a and a > 0]


def owner_names(db: Session, unit_id: uuid.UUID) -> list[str]:
    from app.modules.platform_core.models import User

    return list(db.execute(select(User.full_name).join(UnitOwnership, UnitOwnership.user_id == User.id).where(
        UnitOwnership.unit_id == unit_id, UnitOwnership.to_date.is_(None))).scalars())


# ====================================================================================================== AI decisions


def decision_out(db: Session, d: AiDecision) -> dict[str, Any]:
    return {"id": str(d.id), "project_id": str(d.project_id), "agent": d.agent_key, "type": d.decision_type,
            "subject_type": d.subject_type, "subject_id": str(d.subject_id) if d.subject_id else None,
            "summary": d.summary, "outcome": d.outcome, "reasons": d.reasons, "rules": d.rules,
            "confidence": float(d.confidence) if d.confidence is not None else None, "source": d.source,
            "model": d.model, "amount": str(d.amount) if d.amount is not None else None, "status": d.status,
            "compliance": d.compliance, "approval_id": str(d.approval_id) if d.approval_id else None,
            "result": d.result, "applied_at": d.applied_at.isoformat() if d.applied_at else None,
            "override_note": d.override_note, "created_at": d.created_at.isoformat() if d.created_at else None}


def parse_date(v: Any) -> date | None:
    if v is None or isinstance(v, date):
        return v
    return datetime.fromisoformat(str(v)).date()
