"""The decisions each agent takes, and how each is applied.

| Agent | Decisions |
|---|---|
| Maintenance & Repairs | `repair.triage` (responsibility under the title deeds, urgency, trade, estimate) |
| Contractors | `repair.route` (instruct or ask for quotes), `quote.award`, `work.signoff` |
| Finance | `invoice.approval`, `arrears.step` |
| Insurance | `insurance.triage`, `insurance.renewal` |
| Homeowner Communication | the plain-words reply in every decision a homeowner sees; `complaint.intake` |
| Compliance | checks every decision before it takes effect (`app.decisions.compliance`) |

Judgement calls (responsibility, urgency, trade, estimate, complaint category) ask the model when one is configured
and fall back to deterministic rules otherwise; limits, contractor choice and money always follow the rules.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.utils import money
from app.decisions.engine import Proposal, applier, has_statement, on_reject, take
from app.decisions.judge import judge
from app.modules.factoring import service as fs
from app.modules.factoring.models import (
    AiDecision,
    ArrearsAction,
    Complaint,
    ContractorInvoice,
    InsurancePolicy,
    QuoteRequest,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Unit, Vendor
from app.modules.property.models import ServiceRequest, ServiceRequestComment, TicketCategory, WorkOrder

MAINTENANCE, CONTRACTORS, FINANCE, INSURANCE, COMMUNICATION, COMPLIANCE = (
    "maintenance", "contractors", "finance", "insurance", "communication", "compliance")

PRIORITIES = ("low", "medium", "high", "urgent")
PERILS = ("escape_of_water", "storm", "fire", "impact", "vandalism", "subsidence", "none")
PERIL_WORDS = {"escape_of_water": ["leak from above", "water coming through", "burst pipe", "water pouring",
                                   "flooding", "flood", "ceiling is wet", "water through the ceiling"],
               "storm": ["storm", "high winds", "blown off", "wind damage", "fallen tree"],
               "fire": ["fire", "smoke damage", "burnt"],
               "impact": ["car hit", "vehicle hit", "crashed into"],
               "vandalism": ["vandal", "smashed", "broken into", "graffiti"],
               "subsidence": ["subsidence", "sinking", "large crack"]}
EMERGENCY_WORDS = ["water pouring", "flood", "burst", "fire", "smoke", "sparks", "gas", "trapped", "stuck in lift",
                   "collapse", "dangerous", "unsafe", "no lights in the stair", "door will not lock",
                   "main door will not close", "fallen"]
#: Days between two debt recovery notices, so a homeowner always has time to respond.
MIN_DAYS_BETWEEN_STEPS = 7
#: Typical cost of a first visit by trade (GBP incl. VAT), used when no model estimate is available.
TYPICAL_COST = {"roofing": 650, "gutters": 300, "stairwell": 250, "door_entry": 400, "common_lighting": 120,
                "grounds": 150, "cleaning": 100, "lift": 450, "plumbing": 250, "electrical": 200, "civil": 400,
                "waterproofing": 600, "carpentry": 180, "painting": 300, "pest_control": 150, "security": 300,
                "intercom": 200, "housekeeping": 100, "hvac": 250, "other": 250}


def _gbp(v: Any) -> str:
    return f"£{money(v):,.2f}"


def _comment(db: Session, sr: ServiceRequest, body: str) -> None:
    db.add(ServiceRequestComment(service_request_id=sr.id, project_id=sr.project_id, author_id=None, body=body,
                                 is_internal=False))


# =============================================================================== Maintenance & Repairs: triage


TRIAGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["responsibility", "deed_item", "priority", "trade", "estimated_cost", "insurance_peril", "reasons",
                 "confidence", "reply_to_homeowner"],
    "properties": {
        "responsibility": {"type": "string", "enum": ["communal", "homeowner", "unclear"]},
        "deed_item": {"type": ["string", "null"], "description": "The matching item from deed_items, exactly"},
        "priority": {"type": "string", "enum": list(PRIORITIES)},
        "trade": {"type": "string", "description": "One of the trades given"},
        "estimated_cost": {"type": "number", "description": "Likely cost in GBP including VAT"},
        "insurance_peril": {"type": "string", "enum": list(PERILS)},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
        "reply_to_homeowner": {"type": "string", "description": "2-4 plain sentences: what happens next and why"},
    },
}


def _rules_triage(db: Session, sr: ServiceRequest, text: str) -> dict[str, Any]:
    r = fs.match_responsibility(db, sr.project_id, text)
    lowered = text.lower()
    peril = next((k for k, ws in PERIL_WORDS.items() if any(w in lowered for w in ws)), "none")
    emergency = any(w in lowered for w in EMERGENCY_WORDS)
    trade = sr.category.code
    reasons = []
    if r is not None:
        responsibility = r.responsibility
        whose = "a communal" if r.responsibility == "communal" else "the homeowner's own"
        reasons.append(f"The title deeds list \"{r.item}\" as {whose} responsibility ({r.deed_reference}).")
    elif sr.unit_id is None or sr.common_area_id is not None:
        responsibility = "communal"
        reasons.append("Reported for a common area.")
    else:
        responsibility = "unclear"
        reasons.append("No title-deed item matches the description.")
    priority = "urgent" if emergency else (sr.category.default_priority if sr.category.default_priority in PRIORITIES
                                           else "medium")
    reasons.append("Words in the report suggest an emergency." if emergency else
                   f"Normal priority for {sr.category.name.lower()}.")
    if peril != "none":
        reasons.append(f"Looks like {peril.replace('_', ' ')}: possibly covered by the buildings insurance.")
    return {"responsibility": responsibility, "deed": r, "priority": priority, "trade": trade,
            "estimated_cost": TYPICAL_COST.get(trade, 250), "insurance_peril": peril, "reasons": reasons,
            "confidence": 0.8 if r is not None else 0.5, "reply": None}


def _reply(outcome: dict[str, Any], st: Any) -> str:
    if outcome["responsibility"] == "homeowner":
        return (f"Thank you for reporting this. Under your title deeds ({outcome['deed_reference']}), "
                f"{outcome['deed_item'].lower()} is the homeowner's own responsibility, so it is not a common repair "
                "we arrange or share between owners. You may wish to contact a tradesperson directly. If you think "
                "this is wrong, reply here or raise a complaint and a person will review it.")
    if outcome["responsibility"] == "unclear":
        return ("Thank you for reporting this. We are checking the title deeds to confirm whether this is a common "
                "repair, and a member of the team will update you shortly.")
    when = {"urgent": f"as an emergency (target response within {st.emergency_response_hours} hours)",
            "high": f"as urgent (target response within {st.urgent_response_days} working days)"}.get(
        outcome["priority"], f"as a routine repair (target response within {st.routine_response_days} working days)")
    shared = f" The cost will be shared by the owners in {outcome['cost_group']}." if outcome.get("cost_group") else ""
    return (f"Thank you for reporting this. It is a common repair under your title deeds, and we have logged it "
            f"{when}. We will update you here when a contractor is instructed.{shared}")


def triage(db: Session, sr: ServiceRequest) -> AiDecision | None:
    if not has_statement(db, sr.project_id):
        return None
    st = fs.statement_or_default(db, sr.project_id)
    text = f"{sr.title}. {sr.description}"
    rules = _rules_triage(db, sr, text)
    deed_items = fs.responsibilities(db, sr.project_id)
    trades = [c for c in db.execute(select(TicketCategory.code).where(TicketCategory.is_active.is_(True))).scalars()]
    model_out, model = judge(
        "Decide who is responsible for this repair under the title deeds, how urgent it is, which trade is needed, "
        "a likely cost, whether it may be an insured incident, and write the reply to the homeowner.",
        {"report": {"title": sr.title, "description": sr.description, "reported_for": "common area" if (
            sr.unit_id is None or sr.common_area_id) else "a flat", "homeowner_urgency": sr.resident_urgency},
         "deed_items": [{"item": r.item, "responsibility": r.responsibility, "deed_reference": r.deed_reference,
                         "explanation": r.explanation} for r in deed_items],
         "trades": trades, "response_targets": {"emergency_hours": st.emergency_response_hours,
                                                "urgent_days": st.urgent_response_days,
                                                "routine_days": st.routine_response_days}},
        TRIAGE_SCHEMA)
    deed = rules["deed"]
    if model_out and model_out.get("responsibility") in ("communal", "homeowner", "unclear") and \
            model_out.get("priority") in PRIORITIES:
        by_item = {r.item.lower(): r for r in deed_items}
        deed = by_item.get(str(model_out.get("deed_item") or "").lower())
        trade = model_out["trade"] if model_out.get("trade") in trades else rules["trade"]
        outcome = {"responsibility": model_out["responsibility"], "priority": model_out["priority"], "trade": trade,
                   "estimated_cost": money(max(0, float(model_out.get("estimated_cost") or 0)) or
                                           TYPICAL_COST.get(trade, 250)),
                   "insurance_peril": model_out.get("insurance_peril") if model_out.get("insurance_peril") in PERILS
                   else "none"}
        reasons = [str(r) for r in model_out.get("reasons") or []][:6]
        confidence = max(0.0, min(1.0, float(model_out.get("confidence") or 0)))
        reply, source = str(model_out.get("reply_to_homeowner") or "").strip() or None, "model"
    else:
        outcome = {k: rules[k] for k in ("responsibility", "priority", "trade", "insurance_peril")}
        outcome["estimated_cost"] = money(rules["estimated_cost"])
        reasons, confidence, reply, source, model = rules["reasons"], rules["confidence"], None, "rules", None
    if outcome["responsibility"] == "homeowner" and deed is None:
        outcome["responsibility"] = "unclear"
        reasons.append("No title-deed clause found to support owner responsibility.")
    group = (db.get(fs.CostGroup, deed.cost_group_id) if deed is not None and deed.cost_group_id else
             fs.group_for_unit(db, sr.project_id, sr.unit_id))
    outcome.update(deed_item=deed.item if deed else None, deed_reference=deed.deed_reference if deed else None,
                   cost_group=group.name if group else None, cost_group_id=str(group.id) if group else None)
    outcome["reply"] = reply or _reply(outcome, st)
    needs = None
    if outcome["responsibility"] == "homeowner" and confidence < 0.75:
        needs = "The AI is not confident enough to tell the homeowner this is their own responsibility."
    rule_text = [f"Response targets: emergency {st.emergency_response_hours}h, urgent {st.urgent_response_days} "
                 f"days, routine {st.routine_response_days} days (statement v{st.version})"]
    if deed is not None:
        rule_text.insert(0, f"Title deeds: {deed.item} - {deed.responsibility} ({deed.deed_reference})")
    label = {"communal": "Common repair", "homeowner": "Owner's own repair", "unclear": "Responsibility unclear"}[
        outcome["responsibility"]]
    return take(db, Proposal(
        decision_type="repair.triage", agent_key=MAINTENANCE, project_id=sr.project_id, subject_type="service_request",
        subject_id=sr.id, summary=f"{sr.number}: {label}, {outcome['priority']} priority ({outcome['trade']})",
        outcome=outcome, reasons=reasons, rules=rule_text, confidence=confidence, source=source, model=model,
        needs_person=needs))


@applier("repair.triage")
def _apply_triage(db: Session, d: AiDecision) -> dict[str, Any]:
    from app.modules.property import service as ps

    sr = db.get(ServiceRequest, d.subject_id)
    if sr is None or sr.status in ps.SR_DONE:
        return {"skipped": "request already closed"}
    o = d.outcome
    if sr.priority != o["priority"]:
        sr.priority, sr.priority_source = o["priority"], "ai"
        ps._apply_sla(db, sr)
    _comment(db, sr, o["reply"])
    notify(db, [sr.raised_by] if sr.raised_by else [], title=f"{sr.number}: update on your repair report",
           body=o["reply"][:300], category="ticket", project_id=sr.project_id, link=f"/tickets/{sr.id}")
    if o["responsibility"] == "homeowner":
        sr.cancel_reason = f"Owner's own responsibility under the title deeds ({o['deed_reference']})"
        ps._event(db, sr, "cancelled", None, sr.cancel_reason)
        return {"closed": True}
    if o["responsibility"] == "unclear":
        return {"waiting_for": "a person to check the title deeds"}
    if sr.status == "open":
        ps._event(db, sr, "acknowledged", None, "Common repair: logged by the AI")
    follow = {"route": str(route(db, sr, d).id)}
    if o.get("insurance_peril") not in (None, "none"):
        c = insurance_triage(db, sr, d)
        if c is not None:
            follow["insurance"] = str(c.id)
    return follow


# ===================================================================================== Contractors: route


def _ranked(db: Session, project_id: uuid.UUID, trade: str) -> list[tuple[Vendor, dict[str, Any]]]:
    vs = fs.eligible_contractors(db, project_id, trade, fs.today_for(db, project_id))
    scores = fs.contractor_scores(db, [v.id for v in vs])
    return sorted(((v, scores[v.id]) for v in vs), key=lambda t: (-fs.score_value(t[1]), t[1]["open_jobs"], t[0].name))


def route(db: Session, sr: ServiceRequest, triage_decision: AiDecision) -> AiDecision:
    st = fs.statement_or_default(db, sr.project_id)
    o = triage_decision.outcome
    est = money(o["estimated_cost"])
    emergency = o["priority"] == "urgent"
    ranked = _ranked(db, sr.project_id, o["trade"])
    rules = [f"Delegated authority {_gbp(st.delegated_authority_limit)}; emergency limit {_gbp(st.emergency_spend_limit)}; "
             f"{st.quotes_required} quotes above {_gbp(st.quotes_required_above)} (statement v{st.version})",
             "Contractors: approved, insurance in date, ranked by quality, timeliness, work to standard, then "
             "fewest open jobs"]
    base = {"trade": o["trade"], "estimated_cost": str(est), "emergency": emergency,
            "cost_group_id": o.get("cost_group_id"), "priority": o["priority"]}
    if not ranked:
        return take(db, Proposal("repair.route", CONTRACTORS, sr.project_id, "service_request", sr.id,
                                 f"{sr.number}: no approved {o['trade']} contractor available",
                                 {**base, "action": "none"}, ["No approved contractor with in-date insurance does "
                                                              "this trade."], rules, amount=est))
    best, score = ranked[0]
    why = (f"{best.name} has the best record for {o['trade']} ({score['reviews']} reviews, "
           f"{score['open_jobs']} open jobs)." if score["reviews"] else
           f"{best.name} is approved for {o['trade']} with {score['open_jobs']} open jobs (no reviews yet).")
    if emergency or est <= st.quotes_required_above:
        reasons = [f"Estimated cost {_gbp(est)}" + (" (emergency)." if emergency else
                                                     f" is within the quotes threshold of {_gbp(st.quotes_required_above)}."),
                   why]
        return take(db, Proposal(
            "repair.route", CONTRACTORS, sr.project_id, "service_request", sr.id,
            f"{sr.number}: instruct {best.name} (est. {_gbp(est)})",
            {**base, "action": "instruct", "vendor_id": str(best.id), "vendor": best.name}, reasons, rules,
            amount=est, approval_permission="approve_work_order"))
    invite = ranked[:max(st.quotes_required + 1, st.quotes_required)]
    due = fs.today_for(db, sr.project_id) + timedelta(days=10)
    return take(db, Proposal(
        "repair.route", CONTRACTORS, sr.project_id, "service_request", sr.id,
        f"{sr.number}: ask {len(invite)} contractors to quote (est. {_gbp(est)})",
        {**base, "action": "quotes", "invited": [v.name for v, _ in invite],
         "invited_ids": [str(v.id) for v, _ in invite], "quotes_needed": st.quotes_required,
         "due_date": due.isoformat()},
        [f"Estimated cost {_gbp(est)} is above {_gbp(st.quotes_required_above)}, so the statement asks for "
         f"{st.quotes_required} quotes.", f"Invited the {len(invite)} best-rated approved contractors."],
        rules, amount=est, approval_permission="manage_quotes"))


@applier("repair.route")
def _apply_route(db: Session, d: AiDecision) -> dict[str, Any]:
    sr = db.get(ServiceRequest, d.subject_id)
    o = d.outcome
    if o["action"] == "instruct":
        wo = fs.instruct(db, project_id=sr.project_id, vendor_id=uuid.UUID(o["vendor_id"]), title=sr.title,
                         scope=sr.description, estimated_cost=Decimal(o["estimated_cost"]), actor_id=None,
                         service_request_id=sr.id, priority=o["priority"],
                         note=f"Instructed by the AI within the statement limits (decision {str(d.id)[:8]})")
        _comment(db, sr, f"We have instructed {o['vendor']} to carry out this repair. We will update you when the "
                         "work is done.")
        return {"work_order_id": str(wo.id), "work_order": wo.number}
    if o["action"] == "quotes":
        qr = fs.create_quote_request(
            db, project_id=sr.project_id, title=sr.title, scope=sr.description, category=o["trade"],
            quotes_needed=int(o["quotes_needed"]), vendor_ids=[uuid.UUID(v) for v in o["invited_ids"]],
            due_date=fs.parse_date(o["due_date"]), actor_id=None, tower_id=sr.tower_id, service_request_id=sr.id,
            cost_group_id=uuid.UUID(o["cost_group_id"]) if o.get("cost_group_id") else None,
            estimated_cost=Decimal(o["estimated_cost"]))
        _comment(db, sr, f"This repair is likely to cost more than {_gbp(fs.statement_or_default(db, sr.project_id).quotes_required_above)}, "
                         f"so we have asked {len(o['invited_ids'])} approved contractors to quote. We will update you "
                         "when a contractor is chosen.")
        return {"quote_request_id": str(qr.id), "quote_request": qr.number}
    return {"waiting_for": "an approved contractor"}


# ===================================================================================== Contractors: award


def award(db: Session, qr: QuoteRequest, *, deadline_passed: bool = False) -> AiDecision | None:
    if qr.status != "open" or not qr.quotes or not has_statement(db, qr.project_id):
        return None
    if len(qr.quotes) < qr.quotes_needed and not deadline_passed:
        return None
    if db.execute(select(AiDecision.id).where(AiDecision.decision_type == "quote.award",
                                              AiDecision.subject_id == qr.id,
                                              AiDecision.status == "awaiting_approval")).first():
        return None
    st = fs.statement_or_default(db, qr.project_id)
    scores = fs.contractor_scores(db, [q.vendor_id for q in qr.quotes])
    cheapest = min(q.amount + q.vat for q in qr.quotes)
    names = dict(db.execute(select(Vendor.id, Vendor.name).where(
        Vendor.id.in_([q.vendor_id for q in qr.quotes]))).tuples().all())

    def value(q):
        return round(0.6 * float(cheapest / (q.amount + q.vat)) + 0.4 * fs.score_value(scores[q.vendor_id]), 4)

    ranked = sorted(qr.quotes, key=lambda q: (-value(q), q.amount + q.vat))
    best = ranked[0]
    total = best.amount + best.vat
    table = [f"{names.get(q.vendor_id)}: {_gbp(q.amount + q.vat)}, value score {value(q)}" for q in ranked]
    reasons = [f"Best value: {names.get(best.vendor_id)} at {_gbp(total)} (price counts 60%, past performance 40%)."]
    if best.amount + best.vat > cheapest:
        reasons.append(f"Not the cheapest ({_gbp(cheapest)}), but a better record of quality and timeliness.")
    d = take(db, Proposal(
        "quote.award", CONTRACTORS, qr.project_id, "quote_request", qr.id,
        f"{qr.number}: award to {names.get(best.vendor_id)} for {_gbp(total)}",
        {"quote_id": str(best.id), "vendor_id": str(best.vendor_id), "vendor": names.get(best.vendor_id),
         "total": str(total), "quotes_received": len(qr.quotes), "quotes_needed": qr.quotes_needed,
         "comparison": table}, reasons + table,
        [f"Delegated authority {_gbp(st.delegated_authority_limit)}; homeowner consultation above "
         f"{_gbp(st.consultation_required_above)} (statement v{st.version})"],
        amount=total, approval_permission="manage_quotes"))
    if d.status == "awaiting_approval" and any(f["code"] == "consultation" for f in d.compliance["findings"]):
        qr.status = "consulting"
    return d


@applier("quote.award")
def _apply_award(db: Session, d: AiDecision) -> dict[str, Any]:
    qr = db.get(QuoteRequest, d.subject_id)
    quote = next(q for q in qr.quotes if str(q.id) == d.outcome["quote_id"])
    wo = fs.award_quote(db, qr, quote, actor_id=None, note=f"Quote accepted ({_gbp(d.outcome['total'])})")
    if qr.service_request_id:
        sr = db.get(ServiceRequest, qr.service_request_id)
        if sr is not None:
            _comment(db, sr, f"We compared {len(qr.quotes)} quotes and instructed {d.outcome['vendor']} for "
                             f"{_gbp(d.outcome['total'])}. We will update you when the work is done.")
    return {"work_order_id": str(wo.id), "work_order": wo.number}


@on_reject("quote.award")
def _reject_award(db: Session, d: AiDecision) -> None:
    qr = db.get(QuoteRequest, d.subject_id)
    if qr is not None and qr.status == "consulting":
        qr.status = "open"


# ================================================================================== Contractors: sign-off


def signoff(db: Session, wo: WorkOrder) -> AiDecision | None:
    if wo.vendor_id is None or not has_statement(db, wo.project_id):
        return None
    st = fs.statement_or_default(db, wo.project_id)
    issues, reasons = [], []
    if not (wo.completion_notes or "").strip() or len((wo.completion_notes or "").strip()) < 15:
        issues.append("The completion notes do not say what was done.")
    if not wo.after_photo_ids:
        issues.append("No photo of the finished work.")
    tolerance = Decimal("1") + st.invoice_tolerance_percent / 100
    if wo.actual_cost and wo.estimated_cost and wo.actual_cost > wo.estimated_cost * tolerance:
        issues.append(f"Reported cost {_gbp(wo.actual_cost)} is above the instructed {_gbp(wo.estimated_cost)}.")
    sr = db.get(ServiceRequest, wo.service_request_id) if wo.service_request_id else None
    late = bool(sr and sr.resolution_due_at and wo.completed_at and wo.completed_at > sr.resolution_due_at)
    timeliness = 2 if late else 5
    quality = 3 if issues else (5 if wo.after_photo_ids else 4)
    reasons.append("Completed after the target date." if late else "Completed within the target date.")
    reasons += issues or ["Completion notes and evidence are in order."]
    accept = not issues
    return take(db, Proposal(
        "work.signoff", CONTRACTORS, wo.project_id, "work_order", wo.id,
        f"{wo.number}: {'accept' if accept else 'inspect'} the completed work",
        {"accept": accept, "issues": issues, "quality": quality, "timeliness": timeliness, "late": late,
         "vendor_id": str(wo.vendor_id)}, reasons,
        ["Accept when notes describe the work, a photo shows it (flats), and the cost is within "
         f"{st.invoice_tolerance_percent}% of the instruction"]))


@applier("work.signoff")
def _apply_signoff(db: Session, d: AiDecision) -> dict[str, Any]:
    from app.modules.property import service as ps

    wo = db.get(WorkOrder, d.subject_id)
    o = d.outcome
    fs.review_contractor(db, wo, quality=int(o["quality"]), timeliness=int(o["timeliness"]),
                         to_standard=bool(o["accept"]), notes="; ".join(o["issues"]) or None, source="ai",
                         actor_id=None)
    if o["accept"] and wo.status == "completed":
        wo.closed_at = fs.utcnow()
        ps._wo_event(db, wo, "closed", None, "Checked and accepted by the AI")
        return {"closed": True}
    notify(db, fs.managers(db, wo.project_id, "close_work_order"), title=f"{wo.number}: inspect before accepting",
           body="; ".join(o["issues"]), category="work_order", project_id=wo.project_id,
           link=f"/work-orders/{wo.id}", priority="high")
    return {"closed": False}


# ============================================================================ Finance: contractor invoices


def invoice_approval(db: Session, inv: ContractorInvoice) -> AiDecision | None:
    if not has_statement(db, inv.project_id):
        return None
    st = fs.statement_or_default(db, inv.project_id)
    wo = db.get(WorkOrder, inv.work_order_id) if inv.work_order_id else None
    instructed = wo.estimated_cost if wo is not None else Decimal("0")
    tolerance = (Decimal("1") + st.invoice_tolerance_percent / 100)
    within = bool(instructed) and inv.total <= (instructed * tolerance).quantize(Decimal("0.01"))
    accepted = wo is not None and wo.status == "closed"
    reasons = [f"Invoice {_gbp(inv.total)} against the instructed {_gbp(instructed)}"
               f" ({'within' if within else 'outside'} the {st.invoice_tolerance_percent}% tolerance)."]
    reasons.append("The work was checked and accepted." if accepted else "The work has not been accepted yet.")
    # Above the instructed price: propose payment, which the compliance check sends to a person.
    action = "hold" if within and not accepted else "approve"
    hold_reason = "The work has not been accepted yet." if action == "hold" else None
    group = db.get(fs.CostGroup, inv.cost_group_id) if inv.cost_group_id else None
    if action == "approve" and group:
        reasons.append(f"The cost will be shared by the {len(group.shares)} owners in {group.name} by their "
                       "title-deed shares.")
    return take(db, Proposal(
        "invoice.approval", FINANCE, inv.project_id, "contractor_invoice", inv.id,
        f"Invoice {inv.supplier_reference}: {'approve for payment' if action == 'approve' else 'hold'} "
        f"({_gbp(inv.total)})",
        {"action": action, "within_tolerance": within, "accepted": accepted, "instructed": str(instructed),
         "vendor_id": str(inv.vendor_id), "cost_group_id": str(inv.cost_group_id) if inv.cost_group_id else None,
         "hold_reason": hold_reason}, reasons,
        [f"Pay when the invoice is within {st.invoice_tolerance_percent}% of the instructed price and the work was "
         "accepted; recharge by title-deed shares"],
        amount=inv.total, approval_permission="approve_contractor_invoice"))


@applier("invoice.approval")
def _apply_invoice(db: Session, d: AiDecision) -> dict[str, Any]:
    inv = db.get(ContractorInvoice, d.subject_id)
    if d.outcome["action"] == "approve":
        return fs.approve_invoice(db, inv, actor_id=None)
    fs.hold_invoice(db, inv, d.outcome["hold_reason"])
    notify(db, fs.managers(db, inv.project_id, "approve_contractor_invoice"),
           title=f"Invoice {inv.supplier_reference} held", body=d.outcome["hold_reason"], category="finance",
           project_id=inv.project_id, link="/finance")
    return {"held": True}


@on_reject("invoice.approval")
def _reject_invoice(db: Session, d: AiDecision) -> None:
    inv = db.get(ContractorInvoice, d.subject_id)
    if inv is not None and inv.status in ("received", "held"):
        fs.hold_invoice(db, inv, "Payment was not approved: check the invoice with the contractor.")


# ============================================================================================ Finance: arrears


def arrears_for_project(db: Session, project_id: uuid.UUID) -> list[AiDecision]:
    if not has_statement(db, project_id):
        return []
    st = fs.statement_or_default(db, project_id)
    steps = st.debt_steps or fs.DEFAULT_DEBT_STEPS
    today = fs.today_for(db, project_id)
    out = []
    for row in fs.overdue_by_unit(db, project_id, today):
        taken = set(db.execute(select(ArrearsAction.step).where(
            ArrearsAction.unit_id == row["unit_id"], ArrearsAction.oldest_due_date == row["oldest_due_date"])).scalars())
        pending = set(db.execute(select(AiDecision.outcome["step"].astext).where(
            AiDecision.decision_type == "arrears.step", AiDecision.subject_id == row["unit_id"],
            AiDecision.status.in_(("awaiting_approval", "blocked")))).scalars())
        nxt = next((s for s in steps if s["step"] not in taken), None)
        if nxt is None or row["days_overdue"] < int(nxt["days_overdue"]) or nxt["step"] in pending:
            continue
        last = db.execute(select(ArrearsAction.created_at).where(
            ArrearsAction.unit_id == row["unit_id"], ArrearsAction.oldest_due_date == row["oldest_due_date"]).order_by(
            ArrearsAction.created_at.desc()).limit(1)).scalar()
        if last is not None and (fs.utcnow() - last).days < MIN_DAYS_BETWEEN_STEPS:
            continue  # give the homeowner time to respond to the last notice
        unit = db.get(Unit, row["unit_id"])
        msg = (f"Our records show {_gbp(row['amount'])} overdue on your factoring account for {unit.unit_number}, "
               f"the oldest amount due on {row['oldest_due_date']:%d %B %Y}. Please pay from the Dues page, or contact "
               "us to agree a payment plan if you are having difficulty. If you think this is wrong, please tell us "
               "and we will look into it before taking any further step.")
        if nxt["step"] == "legal_referral":
            msg = (f"{_gbp(row['amount'])} has been overdue since {row['oldest_due_date']:%d %B %Y} despite our "
                   "reminders and final notice. We are considering referring the debt for legal action. Please pay "
                   "or contact us now to agree a payment plan.")
        out.append(take(db, Proposal(
            "arrears.step", FINANCE, project_id, "unit", unit.id,
            f"{unit.unit_number}: {nxt['label'].lower()} ({_gbp(row['amount'])}, {row['days_overdue']} days)",
            {"unit_id": str(unit.id), "unit": unit.unit_number, "step": nxt["step"], "label": nxt["label"],
             "amount": str(row["amount"]), "oldest_due_date": row["oldest_due_date"].isoformat(),
             "days_overdue": row["days_overdue"], "message": msg},
            [f"{row['days_overdue']} days overdue; the next step of the debt recovery procedure is "
             f"\"{nxt['label']}\" (from {nxt['days_overdue']} days).",
             "Earlier steps were taken in order." if taken else "First step for this debt."],
            [f"Debt recovery procedure in the statement v{st.version}: " +
             ", ".join(f"{s['label']} at {s['days_overdue']} days" for s in steps)],
            amount=row["amount"], needs_person="Legal action needs a person's decision." if nxt.get("needs_person")
            else None, approval_permission="override_ai_decision")))
    return out


@applier("arrears.step")
def _apply_arrears(db: Session, d: AiDecision) -> dict[str, Any]:
    o = d.outcome
    unit_id = uuid.UUID(o["unit_id"])
    db.add(ArrearsAction(project_id=d.project_id, unit_id=unit_id, step=o["step"], amount_overdue=Decimal(o["amount"]),
                         oldest_due_date=fs.parse_date(o["oldest_due_date"]), decision_id=d.id))
    notify(db, fs.homeowners(db, unit_id), title=o["label"], body=o["message"], category="billing",
           project_id=d.project_id, link="/billing", priority="high" if o["step"] != "reminder" else "normal")
    if o["step"] == "legal_referral":
        notify(db, fs.managers(db, d.project_id, "manage_funds"), title=f"{o['unit']}: refer for legal action",
               body=f"Approved: {_gbp(o['amount'])} overdue.", category="finance", project_id=d.project_id,
               link="/finance")
    return {"step": o["step"]}


# ================================================================================================= Insurance


def insurance_triage(db: Session, sr: ServiceRequest, triage_decision: AiDecision) -> AiDecision | None:
    o = triage_decision.outcome
    pol = fs.active_policy(db, sr.project_id, fs.today_for(db, sr.project_id))
    reasons = [f"The report looks like {o['insurance_peril'].replace('_', ' ')}, an insured peril under most common "
               "buildings policies."]
    if pol is not None:
        reasons.append(f"{pol.insurer} policy {pol.policy_number} is active; excess {_gbp(pol.excess)}.")
        est = money(o["estimated_cost"])
        if est <= pol.excess:
            reasons.append(f"The estimate {_gbp(est)} is below the excess, so a claim may not be worthwhile.")
    return take(db, Proposal(
        "insurance.triage", INSURANCE, sr.project_id, "service_request", sr.id,
        f"{sr.number}: open a possible insurance claim ({o['insurance_peril'].replace('_', ' ')})",
        {"peril": o["insurance_peril"], "policy_id": str(pol.id) if pol else None,
         "excess": str(pol.excess) if pol else None, "estimated_cost": o["estimated_cost"]}, reasons,
        ["Insured perils: escape of water, storm, fire, impact, vandalism, subsidence; claims are notified to the "
         "insurer by a person"]))


@applier("insurance.triage")
def _apply_insurance(db: Session, d: AiDecision) -> dict[str, Any]:
    sr = db.get(ServiceRequest, d.subject_id)
    c = fs.open_claim(db, project_id=sr.project_id, peril=d.outcome["peril"], description=sr.description,
                      incident_date=fs.today_for(db, sr.project_id), actor_id=sr.raised_by, unit_id=sr.unit_id,
                      service_request_id=sr.id, estimated_cost=Decimal(d.outcome["estimated_cost"]),
                      note="Opened by the AI from a repair report")
    _comment(db, sr, f"This may be covered by the development's buildings insurance. We have opened claim {c.number} "
                     "and will tell you whether the insurer accepts it. Please keep any photos and receipts.")
    return {"claim_id": str(c.id), "claim": c.number}


def renewals(db: Session, project_id: uuid.UUID, days_ahead: int = 60) -> list[AiDecision]:
    if not has_statement(db, project_id):
        return []
    today = fs.today_for(db, project_id)
    out = []
    for pol in db.execute(select(InsurancePolicy).where(
            InsurancePolicy.project_id == project_id, InsurancePolicy.status == "active",
            InsurancePolicy.end_date <= today + timedelta(days=days_ahead))).scalars():
        reasons = [f"Policy {pol.policy_number} with {pol.insurer} ends on {pol.end_date:%d %b %Y} "
                   f"({(pol.end_date - today).days} days)."]
        if pol.valuation_date is None or (today - pol.valuation_date).days > 3 * 365:
            reasons.append("The last reinstatement valuation is over three years old: ask for a new valuation so "
                           "the sum insured is right.")
        out.append(take(db, Proposal(
            "insurance.renewal", INSURANCE, project_id, "insurance_policy", pol.id,
            f"Start renewal of {pol.insurer} policy {pol.policy_number}",
            {"policy_id": str(pol.id), "end_date": pol.end_date.isoformat(), "revaluation": len(reasons) > 1},
            reasons, [f"Renewals start {days_ahead} days before the end date"])))
    return out


@applier("insurance.renewal")
def _apply_renewal(db: Session, d: AiDecision) -> dict[str, Any]:
    pol = db.get(InsurancePolicy, d.subject_id)
    pol.status = "renewing"
    notify(db, fs.managers(db, d.project_id, "manage_insurance"), title=f"Renew insurance: {pol.policy_number}",
           body=" ".join(d.reasons), category="insurance", project_id=d.project_id, link="/insurance",
           priority="high")
    return {"status": "renewing"}


# ============================================================================== Communication: complaints

COMPLAINT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["category", "summary", "points_to_address", "acknowledgement", "confidence"],
    "properties": {
        "category": {"type": "string", "enum": ["service", "charges", "repairs", "contractor", "communication"]},
        "summary": {"type": "string"},
        "points_to_address": {"type": "array", "items": {"type": "string"}},
        "acknowledgement": {"type": "string", "description": "Plain acknowledgement to the homeowner, 2-3 sentences"},
        "confidence": {"type": "number"},
    },
}
COMPLAINT_WORDS = {"charges": ["charge", "invoice", "bill", "fee", "overcharged", "share", "apportion"],
                   "contractor": ["contractor", "workman", "workmen", "builder", "roofer"],
                   "communication": ["no reply", "not responded", "ignored", "no update", "nobody has replied",
                                     "rude"],
                   "repairs": ["repair", "not fixed", "still broken", "leak", "waiting"]}


def complaint_intake(db: Session, c: Complaint) -> AiDecision | None:
    if not has_statement(db, c.project_id):
        return None
    st = fs.statement_or_default(db, c.project_id)
    out, model = judge("Categorise this complaint, list the points a full response must address, and write a short "
                       "acknowledgement. Do not promise any outcome.",
                       {"subject": c.subject, "description": c.description, "stage": c.stage}, COMPLAINT_SCHEMA)
    if out and out.get("category") in COMPLAINT_SCHEMA["properties"]["category"]["enum"]:
        category, points, source = out["category"], [str(p) for p in out.get("points_to_address") or []][:8], "model"
        ack, confidence = str(out.get("acknowledgement") or ""), float(out.get("confidence") or 0.7)
    else:
        text = f"{c.subject} {c.description}".lower()
        category = next((k for k, ws in COMPLAINT_WORDS.items() if any(w in text for w in ws)), c.category)
        points, ack, confidence, source, model = [c.subject], "", 0.6, "rules", None
    ack = ack.strip() or (f"Thank you. We have received your complaint ({c.number}) under stage {c.stage} of our "
                          f"complaints procedure. We will respond in full by {c.response_due:%d %B %Y}.")
    return take(db, Proposal(
        "complaint.intake", COMMUNICATION, c.project_id, "complaint", c.id,
        f"{c.number}: acknowledge ({category}, stage {c.stage})",
        {"category": category, "acknowledgement": ack, "points_to_address": points,
         "response_due": c.response_due.isoformat() if c.response_due else None},
        [f"Categorised as {category}.", f"Full response due by {c.response_due:%d %b %Y}."],
        [f"Complaints: acknowledge within {st.complaint_ack_days} working days; stage 1 response within "
         f"{st.complaint_stage1_days}, stage 2 within {st.complaint_stage2_days} working days (statement "
         f"v{st.version})"], confidence=confidence, source=source, model=model))


@applier("complaint.intake")
def _apply_complaint(db: Session, d: AiDecision) -> dict[str, Any]:
    c = db.get(Complaint, d.subject_id)
    c.category = d.outcome["category"]
    fs.acknowledge_complaint(db, c, actor_id=None, note=d.outcome["acknowledgement"])
    notify(db, fs.managers(db, c.project_id, "manage_complaints"),
           title=f"Complaint {c.number} (stage {c.stage}) to answer by {c.response_due:%d %b}",
           body="Points to address: " + "; ".join(d.outcome["points_to_address"])[:400], category="complaint",
           project_id=c.project_id, link="/complaints", priority="high")
    return {"acknowledged": True}


# ============================================================================================ scheduled runs


def quote_deadlines(db: Session, project_id: uuid.UUID) -> list[AiDecision]:
    today = fs.today_for(db, project_id)
    out = []
    for qr in db.execute(select(QuoteRequest).where(QuoteRequest.project_id == project_id,
                                                    QuoteRequest.status == "open",
                                                    QuoteRequest.due_date < today)).scalars():
        d = award(db, qr, deadline_passed=True)
        if d is not None:
            out.append(d)
    return out
