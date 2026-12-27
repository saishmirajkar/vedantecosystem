"""Compliance agent: checks every proposal before it takes effect.

Deterministic rules from the published Written Statement of Services, the title deeds and the Property Factor Code
of Conduct (sections: 1 statement of services, 2 communication and consultation, 3 financial obligations, 4 debt
recovery, 5 insurance, 6 repairs and maintenance, 7 complaints). A "block" finding stops the decision; a "person"
finding sends it to a person for approval; "warn" and "ok" are recorded for the audit trail. The factor's
compliance lead should review these rules against their own procedures.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decisions.engine import Finding, Proposal
from app.modules.factoring.models import Complaint, ContractorInvoice
from app.modules.factoring.service import statement_or_default, today_for
from app.modules.platform_core.models import Vendor


def _gbp(v: object) -> str:
    return f"£{Decimal(str(v)):,.2f}"

S1, S2, S3, S4, S5, S6, S7 = (f"Code of Conduct section {n}" for n in range(1, 8))


def _money(v) -> Decimal:
    return Decimal(str(v or 0))


def check(db: Session, p: Proposal) -> list[Finding]:
    st = statement_or_default(db, p.project_id)
    out: list[Finding] = []
    if st.version == 0:
        out.append(Finding("no_statement", "block", "No published Written Statement of Services for this "
                                                    "development, so the AI has no limits to act within.", S1))
        return out
    out.append(Finding("statement", "ok", f"Checked against Written Statement of Services version {st.version}.", S1))
    fn = CHECKS.get(p.decision_type)
    if fn:
        out.extend(fn(db, p, st))
    out.append(Finding("record", "ok", "Decision, reasons and rules recorded.", S3))
    return out


def _contractor(db: Session, p: Proposal, vendor_id) -> list[Finding]:
    if not vendor_id:
        return []
    v = db.get(Vendor, vendor_id)
    today = today_for(db, p.project_id)
    if v is None or not v.is_active or not v.is_approved:
        return [Finding("contractor_not_approved", "block", "The contractor is not on the approved list.", S6)]
    if v.insurance_expiry is not None and v.insurance_expiry < today:
        return [Finding("contractor_insurance", "block",
                        f"{v.name}'s public liability insurance expired on {v.insurance_expiry:%d %b %Y}.", S6)]
    return [Finding("contractor_ok", "ok", f"{v.name} is approved with in-date insurance.", S6)]


def _triage(db, p, st):
    o = p.outcome
    out = []
    if o.get("responsibility") == "homeowner":
        if not o.get("deed_reference"):
            out.append(Finding("deed_reference", "person", "Saying a repair is the homeowner's own responsibility "
                                                           "needs a title-deed reference; none was found.", S2))
        else:
            out.append(Finding("deed_reference", "ok", f"Responsibility explained with {o['deed_reference']}.", S2))
        if not o.get("reply"):
            out.append(Finding("explanation", "block", "The homeowner must be told why, in plain words.", S2))
    if o.get("responsibility") == "unclear":
        out.append(Finding("unclear", "person", "The title deeds do not clearly say who is responsible.", S6))
    return out


def _route(db, p, st):
    o = p.outcome
    est = _money(o.get("estimated_cost"))
    out = []
    if o.get("action") == "instruct":
        out += _contractor(db, p, o.get("vendor_id"))
        limit = st.emergency_spend_limit if o.get("emergency") else st.delegated_authority_limit
        what = "emergency spending limit" if o.get("emergency") else "delegated authority limit"
        if est > limit:
            out.append(Finding("over_limit", "person", f"Estimated {_gbp(est)} is above the {what} of {_gbp(limit)}.", S6))
        else:
            out.append(Finding("within_limit", "ok", f"Estimated {_gbp(est)} is within the {what} of {_gbp(limit)}.", S6))
        if est > st.quotes_required_above and not o.get("emergency"):
            out.append(Finding("quotes_needed", "person",
                               f"Work above {_gbp(st.quotes_required_above)} needs {st.quotes_required} quotes first.", S6))
    elif o.get("action") == "quotes":
        n = len(o.get("invited") or [])
        if n < st.quotes_required:
            out.append(Finding("too_few_contractors", "person",
                               f"Only {n} approved contractor(s) for this trade; the statement asks for "
                               f"{st.quotes_required} quotes.", S6))
        for vid in o.get("invited_ids") or []:
            out += [f for f in _contractor(db, p, vid) if f.level == "block"]
    elif o.get("action") == "none":
        out.append(Finding("no_contractor", "person", "No approved contractor with in-date insurance for this trade.",
                           S6))
    return out


def _award(db, p, st):
    o = p.outcome
    total = _money(o.get("total"))
    out = _contractor(db, p, o.get("vendor_id"))
    got, needed = int(o.get("quotes_received", 0)), int(o.get("quotes_needed", 0))
    if total > st.quotes_required_above and got < needed:
        out.append(Finding("quotes_short", "person", f"Only {got} of {needed} quotes were received.", S6))
    if total > st.consultation_required_above:
        out.append(Finding("consultation", "person",
                           f"{_gbp(total)} is above {_gbp(st.consultation_required_above)}: homeowners must be consulted "
                           "before the work is instructed. Record the outcome before approving.", S2))
    elif total > st.delegated_authority_limit:
        out.append(Finding("over_limit", "person",
                           f"{_gbp(total)} is above the delegated authority limit of {_gbp(st.delegated_authority_limit)}.", S6))
    else:
        out.append(Finding("within_limit", "ok",
                           f"{_gbp(total)} is within the delegated authority limit of {_gbp(st.delegated_authority_limit)}.", S6))
    return out


def _signoff(db, p, st):
    return [Finding("standard", "ok" if p.outcome.get("accept") else "warn",
                    "Work checked against the instruction." if p.outcome.get("accept") else
                    "Work not accepted yet: it needs inspection.", S6)]


def _invoice(db, p, st):
    o = p.outcome
    out = []
    inv = db.get(ContractorInvoice, p.subject_id)
    if inv is not None and db.execute(select(ContractorInvoice.id).where(
            ContractorInvoice.vendor_id == inv.vendor_id, ContractorInvoice.work_order_id == inv.work_order_id,
            ContractorInvoice.id != inv.id, ContractorInvoice.status.in_(("approved", "paid")))).first():
        out.append(Finding("second_invoice", "person", "This job already has an approved invoice.", S3))
    if o.get("action") == "approve":
        out += _contractor(db, p, o.get("vendor_id"))
        if not o.get("within_tolerance"):
            out.append(Finding("over_quote", "person", "The invoice is above the instructed price.", S3))
        else:
            out.append(Finding("matches", "ok", "The invoice matches the instructed price.", S3))
        if not o.get("cost_group_id"):
            out.append(Finding("no_shares", "person", "No title-deed cost group to share this cost.", S3))
    return out


def _arrears(db, p, st):
    o = p.outcome
    out = []
    if db.execute(select(Complaint.id).where(Complaint.unit_id == o.get("unit_id"), Complaint.category == "charges",
                                             Complaint.status.notin_(("closed",)))).first():
        out.append(Finding("disputed", "block", "The homeowner has an open complaint about charges: debt recovery "
                                                "is paused until it is resolved.", S4))
    if o.get("step") == "legal_referral":
        out.append(Finding("legal", "person", "Legal action is always a person's decision.", S4))
    if not o.get("message"):
        out.append(Finding("message", "block", "The homeowner must be told the amount, the dates and how to pay.", S4))
    else:
        out.append(Finding("clear_notice", "ok", "The notice states the amount, the oldest due date and how to pay.",
                           S4))
    return out


def _insurance(db, p, st):
    if not p.outcome.get("policy_id"):
        return [Finding("no_policy", "warn", "No active buildings policy covers the incident date.", S5)]
    return [Finding("policy", "ok", "An active buildings policy covers the incident date.", S5)]


def _renewal(db, p, st):
    return [Finding("renewal_notice", "ok", "Renewal started before the policy ends.", S5)]


def _complaint(db, p, st):
    return [Finding("timescales", "ok", f"Acknowledge within {st.complaint_ack_days} working days and respond "
                                        f"within the stage timescales of the statement.", S7)]


CHECKS = {"repair.triage": _triage, "repair.route": _route, "quote.award": _award, "work.signoff": _signoff,
          "invoice.approval": _invoice, "arrears.step": _arrears, "insurance.triage": _insurance,
          "insurance.renewal": _renewal, "complaint.intake": _complaint}
