"""Property factoring API: development records (title deeds, statement, funds, budgets, insurance), quotations,
contractor invoices, insurance claims, complaints, arrears and the AI decision log."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.decisions.policies  # noqa: F401 - registers the decision appliers and the ai.decision approval handler
from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import Forbidden, InvalidTransition, NotFound
from app.core.scope import AccessContext
from app.core.utils import utcnow
from app.decisions import engine
from app.modules.factoring import service as fs
from app.modules.factoring.models import (
    AiDecision,
    ArrearsAction,
    Budget,
    Complaint,
    ContractorInvoice,
    CostGroup,
    DeedResponsibility,
    FundTransaction,
    InsuranceClaim,
    InsurancePolicy,
    MaintenanceFund,
    QuoteRequest,
    ServiceStatement,
)
from app.modules.factoring.schemas import (
    AwardIn,
    BudgetIn,
    BudgetStatusIn,
    ClaimIn,
    ClaimMoveIn,
    ComplaintIn,
    CostGroupIn,
    EscalateIn,
    FundIn,
    FundMovementIn,
    InvoiceIn,
    OverrideIn,
    PayIn,
    PolicyIn,
    QuoteIn,
    QuoteRequestIn,
    RenewIn,
    RespondIn,
    ResponsibilityIn,
    SharesIn,
    StatementIn,
)
from app.modules.platform_core.models import Unit, Vendor

router = APIRouter(tags=["factoring"])


def _need(ctx: AccessContext, perm: str, project_id: uuid.UUID) -> None:
    ctx.require(perm, project_id=project_id)


def _statement_out(s: ServiceStatement) -> dict:
    return {k: (str(v) if hasattr(v, "quantize") else v.isoformat() if hasattr(v, "isoformat") else v)
            for k, v in s.to_dict().items() if k not in ("created_by", "updated_by")} | {"id": str(s.id),
                                                                                       "project_id": str(s.project_id)}


def _group_out(g: CostGroup, mine: set[uuid.UUID] | None = None) -> dict:
    out = {"id": str(g.id), "code": g.code, "name": g.name, "deed_reference": g.deed_reference,
           "description": g.description, "tower_id": str(g.tower_id) if g.tower_id else None, "flats": len(g.shares)}
    if mine is None:
        out["shares"] = [{"unit_id": str(s.unit_id), "share": str(s.share)} for s in g.shares]
    else:
        out["my_share"] = next((str(s.share) for s in g.shares if s.unit_id in mine), None)
    return out


# ===================================================================================================== development


@router.get("/projects/{project_id}/development")
def development(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """Everything a homeowner may read about the development, in one place (Code of Conduct: clear information)."""
    if not ctx.can("view_factor_info", project_id=project_id):
        raise NotFound()
    staff = ctx.can("manage_deeds", project_id=project_id) or ctx.can("manage_funds", project_id=project_id)
    mine = None if staff else (ctx.unit_ids_for("view_factor_info") or set())
    st = fs.current_statement(db, project_id)
    today = fs.today_for(db, project_id)
    budgets = db.execute(select(Budget).where(Budget.project_id == project_id, Budget.status.in_(
        ("proposed", "approved") if not staff else ("draft", "proposed", "approved"))).order_by(
        Budget.period_start.desc()).limit(4)).scalars().all()
    policies = db.execute(select(InsurancePolicy).where(InsurancePolicy.project_id == project_id).order_by(
        InsurancePolicy.end_date.desc()).limit(4)).scalars().all()
    return {
        "statement": _statement_out(st) if st else None,
        "responsibilities": [{"id": str(r.id), "item": r.item, "responsibility": r.responsibility,
                              "deed_reference": r.deed_reference, "explanation": r.explanation,
                              "keywords": r.keywords if staff else None,
                              "cost_group_id": str(r.cost_group_id) if r.cost_group_id else None}
                             for r in fs.responsibilities(db, project_id)],
        "cost_groups": [_group_out(g, mine) for g in fs.cost_groups(db, project_id)],
        "funds": [{"id": str(f.id), "name": f.name, "kind": f.kind, "balance": str(f.balance),
                   "target_balance": str(f.target_balance) if f.target_balance is not None else None}
                  for f in fs.funds(db, project_id)],
        "budgets": [fs.budget_report(db, b) for b in budgets],
        "insurance": [{"id": str(p.id), "insurer": p.insurer, "policy_number": p.policy_number, "cover": p.cover,
                       "sum_insured": str(p.sum_insured), "premium": str(p.premium), "excess": str(p.excess),
                       "start_date": p.start_date.isoformat(), "end_date": p.end_date.isoformat(), "status": p.status,
                       "valuation_date": p.valuation_date.isoformat() if p.valuation_date else None,
                       "current": p.start_date <= today <= p.end_date} for p in policies],
        "can_manage": staff,
    }


@router.get("/service-statements")
def statements(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not ctx.can("view_factor_info", project_id=project_id):
        raise NotFound()
    rows = db.execute(select(ServiceStatement).where(ServiceStatement.project_id == project_id).order_by(
        ServiceStatement.version.desc())).scalars()
    return [_statement_out(s) for s in rows]


@router.post("/service-statements", status_code=201)
def publish_statement(data: StatementIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _statement_out(fs.publish_statement(db, ctx, data))


@router.post("/cost-groups", status_code=201)
def create_cost_group(data: CostGroupIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _group_out(fs.create_cost_group(db, ctx, data))


@router.put("/cost-groups/{group_id}/shares")
def put_shares(group_id: uuid.UUID, data: SharesIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return _group_out(fs.set_shares(db, ctx, group_id, data.shares))


@router.post("/deed-responsibilities", status_code=201)
def add_responsibility(data: ResponsibilityIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    r = fs.add_responsibility(db, ctx, data)
    return {"id": str(r.id), "item": r.item, "responsibility": r.responsibility, "deed_reference": r.deed_reference}


@router.delete("/deed-responsibilities/{rid}", status_code=204)
def delete_responsibility(rid: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    r = db.get(DeedResponsibility, rid)
    if r is None:
        raise NotFound()
    _need(ctx, "manage_deeds", r.project_id)
    db.delete(r)


# ============================================================================================================ funds


@router.post("/funds", status_code=201)
def create_fund(data: FundIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    f = fs.create_fund(db, ctx, data)
    return {"id": str(f.id), "name": f.name, "kind": f.kind, "balance": str(f.balance)}


@router.post("/funds/{fund_id}/movements", status_code=201)
def fund_movement(fund_id: uuid.UUID, data: FundMovementIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    t = fs.record_fund_movement(db, ctx, fund_id, data)
    return {"id": str(t.id), "balance_after": str(t.balance_after)}


@router.get("/funds/{fund_id}/movements")
def fund_movements(fund_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    f = db.get(MaintenanceFund, fund_id)
    if f is None or not ctx.can("view_factor_info", project_id=f.project_id):
        raise NotFound()
    rows = db.execute(select(FundTransaction).where(FundTransaction.fund_id == fund_id).order_by(
        FundTransaction.created_at.desc()).limit(200)).scalars()
    return [{"id": str(t.id), "at": t.created_at.isoformat(), "kind": t.kind, "direction": t.direction,
             "amount": str(t.amount), "balance_after": str(t.balance_after), "description": t.description}
            for t in rows]


@router.post("/budgets", status_code=201)
def create_budget(data: BudgetIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.budget_report(db, fs.create_budget(db, ctx, data))


@router.post("/budgets/{budget_id}/status")
def budget_status(budget_id: uuid.UUID, data: BudgetStatusIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return fs.budget_report(db, fs.set_budget_status(db, ctx, budget_id, data.status))


# ======================================================================================================= contractors


@router.get("/contractors")
def contractors(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not (ctx.can("manage_quotes", project_id=project_id) or ctx.can("view_ai_decisions", project_id=project_id)):
        raise NotFound()
    vs = db.execute(select(Vendor).where(Vendor.is_active.is_(True)).order_by(Vendor.name)).scalars().all()
    scores = fs.contractor_scores(db, [v.id for v in vs])
    today = fs.today_for(db, project_id)
    return [{"id": str(v.id), "name": v.name, "services": v.services, "is_approved": v.is_approved,
             "insurance_expiry": v.insurance_expiry.isoformat() if v.insurance_expiry else None,
             "insurance_ok": v.insurance_expiry is None or v.insurance_expiry >= today,
             "rating": str(v.rating) if v.rating is not None else None, **scores[v.id],
             "score": fs.score_value(scores[v.id])} for v in vs]


@router.get("/quote-requests")
def quote_requests(project_id: uuid.UUID | None = None, status: str | None = None,
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return [fs.quote_request_out(db, ctx, q) for q in fs.visible_quote_requests(db, ctx, project_id, status)]


@router.post("/quote-requests", status_code=201)
def create_quote_request(data: QuoteRequestIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.quote_request_out(db, ctx, fs.request_quotes(db, ctx, data))


@router.post("/quote-requests/{qr_id}/quotes", status_code=201)
def submit_quote(qr_id: uuid.UUID, data: QuoteIn, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    fs.submit_quote(db, ctx, qr_id, data)
    return fs.quote_request_out(db, ctx, db.get(QuoteRequest, qr_id))


@router.post("/quote-requests/{qr_id}/award")
def award(qr_id: uuid.UUID, data: AwardIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """A manager awards a quote themselves (e.g. after consulting homeowners)."""
    qr = db.execute(select(QuoteRequest).where(QuoteRequest.id == qr_id).with_for_update()).scalar_one_or_none()
    if qr is None:
        raise NotFound()
    _need(ctx, "manage_quotes", qr.project_id)
    quote = next((q for q in qr.quotes if q.id == data.quote_id), None)
    if quote is None:
        raise NotFound()
    for d in db.execute(select(AiDecision).where(AiDecision.subject_id == qr.id,
                                                 AiDecision.status == "awaiting_approval")).scalars():
        d.status, d.overridden_by, d.override_note = "overridden", ctx.user_id, "Awarded by a person"
    wo = fs.award_quote(db, qr, quote, actor_id=ctx.user_id, note=data.note)
    fs.audit(db, ctx, "quote_request.awarded", "quote_request", qr.id, project_id=qr.project_id,
             changes={"quote_id": str(quote.id)})
    return {"work_order_id": str(wo.id), "work_order": wo.number}


@router.get("/contractor-invoices")
def contractor_invoices(project_id: uuid.UUID | None = None, status: str | None = None,
                        ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(ContractorInvoice)
    if ctx.has_permission_anywhere("manage_funds") or ctx.has_permission_anywhere("approve_contractor_invoice") or \
            ctx.has_permission_anywhere("pay_contractors"):
        stmt = stmt.where(ctx.clause(ContractorInvoice, "approve_contractor_invoice") |
                          ctx.clause(ContractorInvoice, "manage_funds") | ctx.clause(ContractorInvoice,
                                                                                     "pay_contractors"))
    else:
        mine = fs.contractor_vendor_ids(db, ctx)
        if not mine:
            return []
        stmt = stmt.where(ContractorInvoice.vendor_id.in_(mine))
    if project_id:
        stmt = stmt.where(ContractorInvoice.project_id == project_id)
    if status:
        stmt = stmt.where(ContractorInvoice.status == status)
    rows = db.execute(stmt.order_by(ContractorInvoice.created_at.desc()).limit(200)).scalars()
    return [fs.invoice_out(db, i) for i in rows]


@router.post("/contractor-invoices", status_code=201)
def submit_invoice(data: InvoiceIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.invoice_out(db, fs.submit_invoice(db, ctx, data))


@router.post("/contractor-invoices/{inv_id}/approve")
def approve_invoice(inv_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    inv = db.get(ContractorInvoice, inv_id)
    if inv is None:
        raise NotFound()
    _need(ctx, "approve_contractor_invoice", inv.project_id)
    fs.approve_invoice(db, inv, actor_id=ctx.user_id)
    fs.audit(db, ctx, "contractor_invoice.approved", "contractor_invoice", inv.id, project_id=inv.project_id)
    return fs.invoice_out(db, inv)


@router.post("/contractor-invoices/{inv_id}/pay")
def pay_invoice(inv_id: uuid.UUID, data: PayIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.invoice_out(db, fs.pay_invoice(db, ctx, inv_id, data.reference))


# ========================================================================================================= insurance


@router.post("/insurance/policies", status_code=201)
def create_policy(data: PolicyIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = fs.create_policy(db, ctx, data)
    return {"id": str(p.id), "policy_number": p.policy_number, "status": p.status}


@router.post("/insurance/policies/{policy_id}/renew", status_code=201)
def renew_policy(policy_id: uuid.UUID, data: RenewIn, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    p = fs.renew_policy(db, ctx, policy_id, data)
    return {"id": str(p.id), "policy_number": p.policy_number, "status": p.status}


@router.get("/insurance/claims")
def claims(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(InsuranceClaim).where(ctx.clause(InsuranceClaim, "manage_insurance") |
                                        (InsuranceClaim.raised_by == ctx.user_id) |
                                        InsuranceClaim.unit_id.in_(ctx.unit_ids_for("view_factor_info") or [None]))
    if project_id:
        stmt = stmt.where(InsuranceClaim.project_id == project_id)
    return [fs.claim_out(c) for c in db.execute(stmt.order_by(InsuranceClaim.created_at.desc()).limit(200)).scalars()]


@router.post("/insurance/claims", status_code=201)
def report_claim(data: ClaimIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.claim_out(fs.report_claim(db, ctx, data))


@router.post("/insurance/claims/{claim_id}/move")
def move_claim(claim_id: uuid.UUID, data: ClaimMoveIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return fs.claim_out(fs.move_claim(db, ctx, claim_id, data))


# ======================================================================================================== complaints


@router.get("/complaints")
def complaints(project_id: uuid.UUID | None = None, status: str | None = None,
               ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(Complaint).where(ctx.clause(Complaint, "manage_complaints") | (Complaint.raised_by == ctx.user_id))
    if project_id:
        stmt = stmt.where(Complaint.project_id == project_id)
    if status:
        stmt = stmt.where(Complaint.status == status)
    return [fs.complaint_out(c) for c in db.execute(stmt.order_by(Complaint.received_at.desc()).limit(200)).scalars()]


@router.post("/complaints", status_code=201)
def raise_complaint(data: ComplaintIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.complaint_out(fs.raise_complaint(db, ctx, data))


@router.post("/complaints/{cid}/respond")
def respond(cid: uuid.UUID, data: RespondIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.complaint_out(fs.respond_complaint(db, ctx, cid, data.response))


@router.post("/complaints/{cid}/escalate")
def escalate(cid: uuid.UUID, data: EscalateIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return fs.complaint_out(fs.escalate_complaint(db, ctx, cid, data.reason))


# ========================================================================================================== arrears


@router.get("/arrears")
def arrears(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not (ctx.can("view_collections", project_id=project_id) or ctx.can("manage_funds", project_id=project_id)):
        raise NotFound()
    today = fs.today_for(db, project_id)
    out = []
    for row in fs.overdue_by_unit(db, project_id, today):
        unit = db.get(Unit, row["unit_id"])
        steps = db.execute(select(ArrearsAction).where(ArrearsAction.unit_id == unit.id,
                                                       ArrearsAction.oldest_due_date == row["oldest_due_date"])
                           .order_by(ArrearsAction.created_at)).scalars().all()
        out.append({"unit_id": str(unit.id), "unit": unit.unit_number, "owners": fs.owner_names(db, unit.id),
                    "amount": str(row["amount"]), "oldest_due_date": row["oldest_due_date"].isoformat(),
                    "days_overdue": row["days_overdue"], "steps": [s.step for s in steps]})
    return sorted(out, key=lambda r: -r["days_overdue"])


# ====================================================================================================== AI decisions


@router.get("/ai-decisions")
def decisions(project_id: uuid.UUID | None = None, status: str | None = None, decision_type: str | None = None,
              agent: str | None = None, subject_id: uuid.UUID | None = None, limit: int = 100,
              ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not ctx.has_permission_anywhere("view_ai_decisions"):
        raise Forbidden()
    stmt = select(AiDecision).where(ctx.clause(AiDecision, "view_ai_decisions"))
    for col, v in ((AiDecision.project_id, project_id), (AiDecision.status, status),
                   (AiDecision.decision_type, decision_type), (AiDecision.agent_key, agent),
                   (AiDecision.subject_id, subject_id)):
        if v is not None:
            stmt = stmt.where(col == v)
    rows = db.execute(stmt.order_by(AiDecision.created_at.desc()).limit(min(max(limit, 1), 500))).scalars()
    return [fs.decision_out(db, d) for d in rows]


@router.get("/ai-decisions/summary")
def decisions_summary(project_id: uuid.UUID, days: int = 30, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    if not ctx.can("view_ai_decisions", project_id=project_id):
        raise NotFound()
    since = utcnow() - timedelta(days=days)
    rows = db.execute(select(AiDecision.agent_key, AiDecision.status, func.count()).where(
        AiDecision.project_id == project_id, AiDecision.created_at >= since).group_by(
        AiDecision.agent_key, AiDecision.status)).all()
    by_agent: dict[str, dict[str, int]] = {}
    for agent, st, n in rows:
        by_agent.setdefault(agent, {})[st] = int(n)
    total = sum(n for _, _, n in rows)
    auto = sum(n for _, st, n in rows if st == "applied")
    st = fs.current_statement(db, project_id)
    return {"days": days, "total": total, "automatic": auto,
            "waiting": sum(n for _, s, n in rows if s == "awaiting_approval"),
            "blocked": sum(n for _, s, n in rows if s == "blocked"), "by_agent": by_agent,
            "limits": None if st is None else {
                "statement_version": st.version, "delegated_authority_limit": str(st.delegated_authority_limit),
                "emergency_spend_limit": str(st.emergency_spend_limit),
                "quotes_required_above": str(st.quotes_required_above), "quotes_required": st.quotes_required,
                "consultation_required_above": str(st.consultation_required_above)}}


@router.get("/ai-decisions/{decision_id}")
def decision(decision_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    d = db.get(AiDecision, decision_id)
    if d is None or not ctx.can("view_ai_decisions", project_id=d.project_id):
        raise NotFound()
    return fs.decision_out(db, d)


@router.post("/ai-decisions/{decision_id}/override")
def override(decision_id: uuid.UUID, data: OverrideIn, ctx: AccessContext = Depends(get_ctx),
             db: Session = Depends(get_db)):
    return fs.decision_out(db, engine.override(db, ctx, decision_id, data.note))


@router.post("/ai-decisions/run/{job}")
def run_job(job: str, project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """Run one of the daily agent checks now for a development (managers)."""
    from app.decisions import policies

    _need(ctx, "override_ai_decision", project_id)
    fns = {"arrears": policies.arrears_for_project, "renewals": policies.renewals,
           "quote_deadlines": policies.quote_deadlines}
    if job not in fns:
        raise InvalidTransition(f"Unknown check {job}")
    return [fs.decision_out(db, d) for d in fns[job](db, project_id)]
