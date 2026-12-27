"""Property factoring toolset: the development's title deeds, statement, funds, budgets, insurance, quotations,
contractor invoices, arrears, complaints and the AI decision log."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import func, select

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolError, ToolKind, ToolResult, metric_card, record_card, table_card
from app.ai_tools.common import NoInput, StrictIn, pick
from app.core.scope import AccessContext
from app.core.utils import utcnow
from app.modules.factoring import service as fs
from app.modules.factoring.models import (
    AiDecision,
    Budget,
    Complaint,
    ContractorInvoice,
    InsuranceClaim,
    InsurancePolicy,
)
from app.modules.factoring.schemas import ClaimIn, ComplaintIn
from app.modules.platform_core.models import Unit, Vendor


def _project_id(tctx: ToolContext, perm: str) -> uuid.UUID:
    unit = tctx.maybe_unit(perm)
    return unit.project_id if unit and not tctx.project_id else tctx.project(perm).id


def _money(v: Any) -> str | None:
    return None if v is None else f"{v:,.2f}"


# ===================================================================================================== READ


def get_development_info(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = _project_id(tctx, "view_factor_info")
    db = tctx.db
    st = fs.current_statement(db, pid)
    unit = tctx.maybe_unit("view_factor_info")
    shares = []
    for g in fs.cost_groups(db, pid):
        s = next((x.share for x in g.shares if unit and x.unit_id == unit.id), None)
        if s is not None:
            shares.append({"cost_group": g.name, "share_percent": f"{s * 100:.2f}", "deed_reference": g.deed_reference})
    pol = fs.active_policy(db, pid, fs.today_for(db, pid))
    data: dict[str, Any] = {
        "statement": None if st is None else {
            "version": st.version, "effective_from": st.effective_from, "services": st.services_text[:1500],
            "management_fee": _money(st.management_fee), "fee_frequency": st.fee_frequency,
            "delegated_authority_limit": _money(st.delegated_authority_limit),
            "emergency_spend_limit": _money(st.emergency_spend_limit),
            "quotes": f"{st.quotes_required} quotes above {_money(st.quotes_required_above)}",
            "homeowner_consultation_above": _money(st.consultation_required_above),
            "response_targets": {"emergency_hours": st.emergency_response_hours,
                                 "urgent_working_days": st.urgent_response_days,
                                 "routine_working_days": st.routine_response_days},
            "complaints": {"acknowledge_working_days": st.complaint_ack_days,
                           "stage1_working_days": st.complaint_stage1_days,
                           "stage2_working_days": st.complaint_stage2_days},
            "debt_recovery": [pick(s, ["label", "days_overdue"]) for s in (st.debt_steps or [])]},
        "my_shares": shares,
        "funds": [{"name": f.name, "kind": f.kind, "balance": _money(f.balance)} for f in fs.funds(db, pid)],
        "insurance": None if pol is None else {"insurer": pol.insurer, "policy_number": pol.policy_number,
                                               "ends": pol.end_date, "excess": _money(pol.excess)},
    }
    if st is None:
        summary = "No Written Statement of Services has been published for this development yet"
    else:
        summary = (f"Statement v{st.version}: fee {_money(st.management_fee)} {st.fee_frequency}; the factor may "
                   f"spend up to {_money(st.delegated_authority_limit)} per repair without asking owners")
    fields = {"statement_version": st.version if st else None, "management_fee": data["statement"] and
              data["statement"]["management_fee"], "delegated_limit": data["statement"] and
              data["statement"]["delegated_authority_limit"], "my_share": shares[0]["share_percent"] + "%" if shares
              else None, "insurer": pol.insurer if pol else None}
    return ToolResult(ok=True, summary=summary, data=data,
                      cards=[record_card("Your development", fields, link="/development")])


class ExplainIn(StrictIn):
    description: str = Field(min_length=3, max_length=500, description="What needs repaired, in the user's words")


def explain_repair_responsibility(tctx: ToolContext, a: ExplainIn) -> ToolResult:
    pid = _project_id(tctx, "view_factor_info")
    r = fs.match_responsibility(tctx.db, pid, a.description)
    if r is None:
        return ToolResult(ok=True, summary="No title-deed item matches; a person must check the deeds",
                          data={"match": None, "note": "Say the factor will check the title deeds; do not guess."})
    data = {"item": r.item, "responsibility": r.responsibility, "deed_reference": r.deed_reference,
            "explanation": r.explanation,
            "meaning": "a common repair, arranged by the factor and shared between the owners in the cost group"
            if r.responsibility == "communal" else "the homeowner's own responsibility, not a common repair"}
    return ToolResult(ok=True, summary=f"{r.item}: {r.responsibility} ({r.deed_reference})", data=data,
                      cards=[record_card(f"Title deeds · {r.item}", pick(data, ["responsibility", "deed_reference",
                                                                               "explanation"]), link="/development")])


def get_funds_and_budget(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = _project_id(tctx, "view_factor_info")
    db = tctx.db
    staff = tctx.access.can("manage_funds", project_id=pid)
    states = ("draft", "proposed", "approved") if staff else ("proposed", "approved")
    b = db.execute(select(Budget).where(Budget.project_id == pid, Budget.status.in_(states)).order_by(
        Budget.period_start.desc()).limit(1)).scalar_one_or_none()
    report = fs.budget_report(db, b) if b else None
    funds = [{"name": f.name, "kind": f.kind, "balance": f.balance, "target_balance": f.target_balance}
             for f in fs.funds(db, pid)]
    summary = f"{len(funds)} funds" + (f"; budget {report['label']}: spent {report['total_spent']} of "
                                        f"{report['total_budget']}" if report else "; no budget published")
    cards = [table_card("Maintenance funds", funds, ["name", "kind", "balance", "target_balance"],
                        link="/development")]
    if report:
        cards.append(table_card(f"Budget {report['label']} ({report['status']})", report["lines"],
                                ["category", "budget", "spent", "explanation"], label="calculated",
                                link="/development"))
    return ToolResult(ok=True, label="calculated", summary=summary, data={"funds": funds, "budget": report},
                      cards=cards)


class InvoiceFilterIn(StrictIn):
    status: Literal["received", "held", "approved", "paid", "all"] = "all"


def get_contractor_invoices(tctx: ToolContext, a: InvoiceFilterIn) -> ToolResult:
    stmt = select(ContractorInvoice).where(tctx.access.clause(ContractorInvoice, "approve_contractor_invoice"))
    if tctx.project_filter("approve_contractor_invoice"):
        stmt = stmt.where(ContractorInvoice.project_id == tctx.project_id)
    if a.status != "all":
        stmt = stmt.where(ContractorInvoice.status == a.status)
    rows = [pick(fs.invoice_out(tctx.db, i), ["id", "vendor", "supplier_reference", "total", "status",
                                              "held_reason", "received_on"])
            for i in tctx.db.execute(stmt.order_by(ContractorInvoice.created_at.desc()).limit(25)).scalars()]
    return ToolResult(ok=True, summary=f"{len(rows)} contractor invoices", data=rows, cards=[table_card(
        "Contractor invoices", rows, ["vendor", "supplier_reference", "total", "status", "held_reason"],
        link="/finance")])


def get_arrears(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = tctx.project("view_collections").id
    rows = []
    for r in fs.overdue_by_unit(tctx.db, pid, fs.today_for(tctx.db, pid)):
        unit = tctx.db.get(Unit, r["unit_id"])
        rows.append({"unit": unit.unit_number, "amount": r["amount"], "oldest_due_date": r["oldest_due_date"],
                     "days_overdue": r["days_overdue"]})
    rows.sort(key=lambda r: -r["days_overdue"])
    total = sum((r["amount"] for r in rows), 0)
    return ToolResult(ok=True, label="calculated", summary=f"{len(rows)} flats in arrears, {_money(total)} overdue",
                      data=rows, cards=[table_card("Arrears", rows, ["unit", "amount", "oldest_due_date",
                                                                     "days_overdue"], label="calculated",
                                                   link="/finance")])


class QuoteFilterIn(StrictIn):
    status: Literal["open", "consulting", "awarded", "all"] = "open"


def _quotes(tctx: ToolContext, a: QuoteFilterIn, title: str) -> ToolResult:
    status = None if a.status == "all" else a.status
    rows = []
    for qr in fs.visible_quote_requests(tctx.db, tctx.access, tctx.project_id, status)[:25]:
        o = fs.quote_request_out(tctx.db, tctx.access, qr)
        rows.append({"id": o["id"], "number": o["number"], "title": o["title"], "status": o["status"],
                     "due_date": o.get("due_date"), "quotes_received": len(o.get("quotes") or []),
                     "quotes_needed": o.get("quotes_needed")})
    return ToolResult(ok=True, summary=f"{len(rows)} quotation requests", data=rows, cards=[table_card(
        title, rows, ["number", "title", "status", "due_date", "quotes_received"], link="/quotes")])


def get_quote_requests(tctx: ToolContext, a: QuoteFilterIn) -> ToolResult:
    return _quotes(tctx, a, "Quotation requests")


def get_my_quote_invitations(tctx: ToolContext, a: QuoteFilterIn) -> ToolResult:
    return _quotes(tctx, a, "Invitations to quote")


def get_contractor_performance(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = tctx.project("manage_quotes").id
    vs = tctx.db.execute(select(Vendor).where(Vendor.is_active.is_(True)).order_by(Vendor.name)).scalars().all()
    scores = fs.contractor_scores(tctx.db, [v.id for v in vs])
    today = fs.today_for(tctx.db, pid)
    rows = [{"name": v.name, "trades": ", ".join(v.services or []), "approved": v.is_approved,
             "insurance_in_date": v.insurance_expiry is None or v.insurance_expiry >= today,
             "reviews": scores[v.id]["reviews"], "to_standard_percent": scores[v.id].get("to_standard"),
             "open_jobs": scores[v.id]["open_jobs"], "score": round(fs.score_value(scores[v.id]), 2)} for v in vs]
    rows.sort(key=lambda r: -r["score"])
    return ToolResult(ok=True, label="calculated", summary=f"{len(rows)} contractors", data=rows, cards=[table_card(
        "Contractor performance", rows, ["name", "trades", "approved", "insurance_in_date", "reviews", "score",
                                         "open_jobs"], label="calculated", link="/contractors")])


def get_insurance_cover(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = _project_id(tctx, "view_factor_info")
    db = tctx.db
    pol = fs.active_policy(db, pid, fs.today_for(db, pid))
    st = fs.current_statement(db, pid)
    if pol is None:
        return ToolResult(ok=True, summary="No active common buildings insurance policy is recorded",
                          data={"policy": None})
    data = {"insurer": pol.insurer, "broker": pol.broker, "policy_number": pol.policy_number, "cover": pol.cover,
            "sum_insured": pol.sum_insured, "premium": pol.premium, "excess": pol.excess, "start_date": pol.start_date,
            "end_date": pol.end_date, "valuation_date": pol.valuation_date,
            "statement_summary": st.insurance_summary if st else None}
    return ToolResult(ok=True, summary=f"{pol.insurer} policy {pol.policy_number} until {pol.end_date:%d %b %Y}, "
                                       f"excess {_money(pol.excess)}", data=data,
                      cards=[record_card("Buildings insurance", pick(data, ["insurer", "policy_number", "sum_insured",
                                                                            "excess", "end_date"]),
                                         link="/development")])


def get_insurance_claims(tctx: ToolContext, a: NoInput) -> ToolResult:
    ids = tctx.access.unit_ids_for("view_factor_info") or set()
    stmt = select(InsuranceClaim).where(tctx.access.clause(InsuranceClaim, "manage_insurance") |
                                        (InsuranceClaim.raised_by == tctx.access.user_id) |
                                        InsuranceClaim.unit_id.in_(list(ids) or [None]))
    rows = [pick(fs.claim_out(c), ["id", "number", "peril", "status", "incident_date", "estimated_cost", "excess",
                                   "insurer_reference"])
            for c in tctx.db.execute(stmt.order_by(InsuranceClaim.created_at.desc()).limit(25)).scalars()]
    return ToolResult(ok=True, summary=f"{len(rows)} insurance claims", data=rows, cards=[table_card(
        "Insurance claims", rows, ["number", "peril", "status", "incident_date", "estimated_cost"],
        link="/insurance")])


def _complaint_rows(tctx: ToolContext, stmt) -> list[dict[str, Any]]:
    return [pick(fs.complaint_out(c), ["id", "number", "subject", "category", "stage", "status", "ack_due",
                                       "response_due"])
            for c in tctx.db.execute(stmt.order_by(Complaint.received_at.desc()).limit(25)).scalars()]


def get_my_complaints(tctx: ToolContext, a: NoInput) -> ToolResult:
    rows = _complaint_rows(tctx, select(Complaint).where(Complaint.raised_by == tctx.access.user_id))
    return ToolResult(ok=True, summary=f"{len(rows)} complaints", data=rows, cards=[table_card(
        "Your complaints", rows, ["number", "subject", "stage", "status", "response_due"], link="/complaints")])


def get_open_complaints(tctx: ToolContext, a: NoInput) -> ToolResult:
    stmt = select(Complaint).where(tctx.access.clause(Complaint, "manage_complaints"),
                                   Complaint.status != "closed")
    rows = _complaint_rows(tctx, stmt)
    today = date.today().isoformat()
    for r in rows:
        r["overdue"] = bool(r.get("response_due") and r["response_due"] < today and r["status"] != "responded")
    return ToolResult(ok=True, summary=f"{len(rows)} open complaints, {sum(r['overdue'] for r in rows)} overdue",
                      data=rows, cards=[table_card("Open complaints", rows, ["number", "subject", "stage", "status",
                                                                             "response_due", "overdue"],
                                                   link="/complaints")])


class DecisionFilterIn(StrictIn):
    status: Literal["awaiting_approval", "blocked", "applied", "failed", "all"] = "all"
    agent: Literal["maintenance", "contractors", "finance", "insurance", "communication", "all"] = "all"


def get_ai_decisions(tctx: ToolContext, a: DecisionFilterIn) -> ToolResult:
    stmt = select(AiDecision).where(tctx.access.clause(AiDecision, "view_ai_decisions"))
    if tctx.project_filter("view_ai_decisions"):
        stmt = stmt.where(AiDecision.project_id == tctx.project_id)
    if a.status != "all":
        stmt = stmt.where(AiDecision.status == a.status)
    if a.agent != "all":
        stmt = stmt.where(AiDecision.agent_key == a.agent)
    rows = []
    for d in tctx.db.execute(stmt.order_by(AiDecision.created_at.desc()).limit(25)).scalars():
        rows.append({"id": str(d.id), "agent": d.agent_key, "type": d.decision_type, "summary": d.summary,
                     "status": d.status, "amount": d.amount, "source": d.source, "reasons": d.reasons[:3],
                     "created_at": d.created_at})
    return ToolResult(ok=True, summary=f"{len(rows)} AI decisions", data=rows, cards=[table_card(
        "AI decisions", rows, ["agent", "summary", "status", "amount", "created_at"], link="/ai-decisions")])


def get_compliance_overview(tctx: ToolContext, a: NoInput) -> ToolResult:
    pid = tctx.project("view_ai_decisions").id
    db = tctx.db
    today = fs.today_for(db, pid)
    st = fs.current_statement(db, pid)
    since = utcnow() - timedelta(days=30)

    def count(stmt) -> int:
        return db.execute(stmt).scalar_one()

    dec = select(func.count()).select_from(AiDecision).where(AiDecision.project_id == pid)
    metrics = {
        "statement_version": st.version if st else "none published",
        "decisions_30d": count(dec.where(AiDecision.created_at >= since)),
        "automatic_30d": count(dec.where(AiDecision.created_at >= since, AiDecision.status == "applied")),
        "waiting_for_a_person": count(dec.where(AiDecision.status == "awaiting_approval")),
        "blocked_by_compliance": count(dec.where(AiDecision.status == "blocked", AiDecision.created_at >= since)),
        "complaints_not_acknowledged_in_time": count(select(func.count()).select_from(Complaint).where(
            Complaint.project_id == pid, Complaint.acknowledged_at.is_(None), Complaint.ack_due < today)),
        "complaint_responses_overdue": count(select(func.count()).select_from(Complaint).where(
            Complaint.project_id == pid, Complaint.status.in_(("open", "acknowledged", "escalated")),
            Complaint.response_due < today)),
        "insurance_ending_60d": count(select(func.count()).select_from(InsurancePolicy).where(
            InsurancePolicy.project_id == pid, InsurancePolicy.status == "active",
            InsurancePolicy.end_date <= today + timedelta(days=60))),
        "contractors_insurance_expired": count(select(func.count()).select_from(Vendor).where(
            Vendor.is_approved.is_(True), Vendor.insurance_expiry < today)),
    }
    return ToolResult(ok=True, label="calculated",
                      summary=", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in metrics.items()), data=metrics,
                      cards=[metric_card("Compliance", metrics, link="/ai-decisions")])


# ===================================================================================================== DRAFTS


def _where(tctx: ToolContext, perm: str) -> dict[str, Any]:
    unit = tctx.maybe_unit(perm)
    if unit is not None:
        return {"unit_id": str(unit.id)}
    return {"project_id": str(tctx.project(perm).id)}


class ComplaintDraftIn(StrictIn):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=5000, description="What went wrong, in the user's words")
    category: Literal["service", "charges", "repairs", "contractor", "communication"] = "service"


def _prepare_complaint(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = ComplaintIn.model_validate(p)
    unit = db.get(Unit, data.unit_id) if data.unit_id else None
    pid = unit.project_id if unit else data.project_id
    ctx.require("raise_complaint", project_id=pid, unit_id=unit.id if unit else None)
    st = fs.statement_or_default(db, pid)
    return Prepared(params=data.model_dump(mode="json"), summary=f"Raise a stage 1 complaint: {data.subject}",
                    preview={"subject": data.subject, "category": data.category,
                             "description": data.description[:300],
                             "we_acknowledge_within": f"{st.complaint_ack_days} working days",
                             "full_response_within": f"{st.complaint_stage1_days} working days"})


def _execute_complaint(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    c = fs.raise_complaint(db, ctx, ComplaintIn.model_validate(p))
    return Executed("complaint", c.id, {"number": c.number, "status": c.status,
                                        "response_due": c.response_due.isoformat() if c.response_due else None},
                    message=f"Complaint {c.number} raised")


def raise_complaint_draft(tctx: ToolContext, a: ComplaintDraftIn) -> ToolResult:
    return create_draft(tctx, "factoring.raise_complaint", {**_where(tctx, "raise_complaint"), "subject": a.subject,
                                                            "description": a.description, "category": a.category})


class ClaimDraftIn(StrictIn):
    peril: Literal["escape_of_water", "storm", "fire", "impact", "vandalism", "subsidence", "other"]
    description: str = Field(min_length=10, max_length=5000)
    incident_date: date = Field(description="Date of the incident, YYYY-MM-DD")


def _prepare_claim(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = ClaimIn.model_validate(p)
    unit = db.get(Unit, data.unit_id) if data.unit_id else None
    pid = unit.project_id if unit else data.project_id
    ctx.require("report_insurance_claim", project_id=pid, unit_id=unit.id if unit else None)
    if data.incident_date > fs.today_for(db, pid):
        raise ToolError("The incident date cannot be in the future.")
    pol = fs.active_policy(db, pid, data.incident_date)
    return Prepared(params=data.model_dump(mode="json"),
                    summary=f"Report a possible {data.peril.replace('_', ' ')} claim on the buildings insurance",
                    preview={"peril": data.peril, "incident_date": data.incident_date,
                             "description": data.description[:300],
                             "policy": f"{pol.insurer} {pol.policy_number}" if pol else "no active policy recorded",
                             "excess": pol.excess if pol else None})


def _execute_claim(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    c = fs.report_claim(db, ctx, ClaimIn.model_validate(p))
    return Executed("insurance_claim", c.id, {"number": c.number, "status": c.status},
                    message=f"Claim {c.number} reported to the factor")


def report_insurance_claim_draft(tctx: ToolContext, a: ClaimDraftIn) -> ToolResult:
    return create_draft(tctx, "factoring.report_claim", {**_where(tctx, "report_insurance_claim"), "peril": a.peril,
                                                         "description": a.description,
                                                         "incident_date": a.incident_date.isoformat()})


register_action(ActionSpec("factoring.raise_complaint", "communication", "raise_complaint", "Raise complaint",
                           _prepare_complaint, _execute_complaint, link="/complaints"))
register_action(ActionSpec("factoring.report_claim", "insurance", "report_insurance_claim", "Report insurance claim",
                           _prepare_claim, _execute_claim, link="/insurance"))

R, D = ToolKind.READ, ToolKind.DRAFT
T = {t.name: t for t in [
    AITool("get_development_info", "The development's Written Statement of Services (fee, spending limits, quotes "
           "and consultation thresholds, response targets, complaint timescales, debt recovery steps), the user's "
           "title-deed shares, fund balances and current insurance.", R, "view_factor_info", NoInput,
           get_development_info, ("statement", "fee", "factor", "development", "share", "limit", "title deed",
                                  "deeds", "consult")),
    AITool("explain_repair_responsibility", "Who is responsible for a repair under the title deeds (communal or the "
           "homeowner's own), with the deed clause.", R, "view_factor_info", ExplainIn,
           explain_repair_responsibility),
    AITool("get_funds_and_budget", "Maintenance fund balances and the current budget with spending so far by "
           "category.", R, "view_factor_info", NoInput, get_funds_and_budget,
           ("fund", "budget", "spend", "spent", "expenditure", "sinking", "float", "reserve")),
    AITool("get_contractor_invoices", "Contractor invoices received, held, approved or paid.", R,
           "approve_contractor_invoice", InvoiceFilterIn, get_contractor_invoices,
           ("contractor invoice", "supplier", "pay contractor", "held invoice")),
    AITool("get_arrears", "Flats with overdue factoring charges, by days overdue.", R, "view_collections", NoInput,
           get_arrears, ("arrears", "overdue", "debt", "chase", "outstanding contribution")),
    AITool("get_quote_requests", "Quotation requests for common repairs and the quotes received.", R, "manage_quotes",
           QuoteFilterIn, get_quote_requests, ("quote", "quotation", "tender")),
    AITool("get_my_quote_invitations", "Quotation requests this contractor has been invited to.", R, "submit_quote",
           QuoteFilterIn, get_my_quote_invitations, ("quote", "quotation", "invited")),
    AITool("get_contractor_performance", "Contractors with approval, insurance, reviews, work to standard and open "
           "jobs, ranked by score.", R, "manage_quotes", NoInput, get_contractor_performance,
           ("contractor", "performance", "reliable", "approved list")),
    AITool("get_insurance_cover", "The common buildings insurance policy: insurer, cover, sum insured, excess and "
           "dates.", R, "view_factor_info", NoInput, get_insurance_cover,
           ("insurance", "insured", "policy", "excess", "cover")),
    AITool("get_insurance_claims", "Insurance claims the user raised, for their flat, or managed by them.", R,
           "report_insurance_claim", NoInput, get_insurance_claims, ("claim", "loss adjuster", "insurer")),
    AITool("get_my_complaints", "Complaints the user has raised, with stage and response due dates.", R,
           "raise_complaint", NoInput, get_my_complaints, ("my complaint", "complaint", "complain")),
    AITool("get_open_complaints", "Open complaints in the manager's scope with their deadlines.", R,
           "manage_complaints", NoInput, get_open_complaints, ("complaint", "complaints", "tribunal")),
    AITool("get_ai_decisions", "Recent decisions taken by the AI agents, with their status and reasons.", R,
           "view_ai_decisions", DecisionFilterIn, get_ai_decisions,
           ("decision", "decided", "approval", "waiting", "blocked", "ai did")),
    AITool("get_compliance_overview", "Compliance check: statement version, automatic vs referred decisions, "
           "complaints out of time, insurance renewals due, contractors with expired insurance.", R,
           "view_ai_decisions", NoInput, get_compliance_overview,
           ("compliance", "code of conduct", "act", "regulat", "attention", "summary", "briefing")),
    AITool("raise_complaint_draft", "Prepare a formal complaint under the complaints procedure. DRAFT only; the user "
           "must confirm.", D, "raise_complaint", ComplaintDraftIn, raise_complaint_draft),
    AITool("report_insurance_claim_draft", "Prepare a report of a possible insured incident to the common buildings "
           "insurance. DRAFT only.", D, "report_insurance_claim", ClaimDraftIn, report_insurance_claim_draft),
]}
