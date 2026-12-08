"""Billing core toolset: dues, invoices, payment history and collections. The AI never takes payment: confirming a
payment-link draft creates a sandbox checkout link that the resident opens themselves."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from pydantic import Field
from sqlalchemy import select

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolError, ToolKind, ToolResult, metric_card, record_card, table_card
from app.ai_tools.common import NoInput, StrictIn, pick, resolve_ref, today_for
from app.core.errors import NotFound
from app.core.scope import AccessContext
from app.modules.billing import service as svc
from app.modules.billing.models import Invoice, Payment
from app.modules.billing.schemas import PaymentLinkIn
from app.modules.platform_core.models import Unit

INV_COLS = ["number", "invoice_type", "issue_date", "due_date", "total", "outstanding", "status", "is_overdue"]


def get_my_dues(tctx: ToolContext, a: NoInput) -> ToolResult:
    unit = tctx.maybe_unit("view_dues")
    dues = [svc.unit_dues(tctx.db, tctx.access, unit.id)] if unit else svc.my_dues(tctx.db, tctx.access)
    if not dues:
        raise ToolError("No unit with dues is linked to this account.")
    data = [{"unit_number": d["unit_number"], "outstanding": d["outstanding"], "overdue": d["overdue"],
             "advance_credit": d["advance_credit"], "next_due_date": d["next_due_date"],
             "open_invoices": [pick(i, INV_COLS) for i in d["open_invoices"]],
             "last_payment": d["last_payment"], "can_pay": d["can_pay"]} for d in dues]
    return ToolResult(ok=True, summary="; ".join(f"{d['unit_number']}: outstanding {d['outstanding']}, overdue "
                                                 f"{d['overdue']}" for d in data), data=data,
                      cards=[metric_card(f"Dues · {d['unit_number']}", pick(d, ["outstanding", "overdue",
                                                                              "next_due_date", "advance_credit"]),
                                         label="verified", link="/billing") for d in data])


class HistoryIn(StrictIn):
    months: int = Field(6, ge=1, le=36)


def get_my_payment_history(tctx: ToolContext, a: HistoryIn) -> ToolResult:
    unit = tctx.unit("view_dues")
    since = today_for(tctx, unit.project_id) - timedelta(days=31 * a.months)
    rows = [pick(svc.payment_out(tctx.db, p), ["number", "amount", "method", "status", "paid_at", "receipt_id"])
            for p in tctx.db.execute(select(Payment).where(
                Payment.unit_id == unit.id, Payment.status.in_(("succeeded", "reversed")),
                Payment.paid_at >= since).order_by(Payment.paid_at.desc()).limit(36)).scalars()]
    return ToolResult(ok=True, summary=f"{len(rows)} payments in the last {a.months} months for {unit.unit_number}",
                      data=rows, cards=[table_card("Payment history", rows, ["number", "amount", "method", "status",
                                                                             "paid_at"], link="/billing/payments")])


class InvoiceIn(StrictIn):
    reference: str = Field(description="Invoice number or id")


def get_invoice_details(tctx: ToolContext, a: InvoiceIn) -> ToolResult:
    inv_id = resolve_ref(tctx.db, Invoice, a.reference, number_col=Invoice.number)
    inv = tctx.db.get(Invoice, inv_id)
    if inv is None or not tctx.access.can_on("view_dues", inv):
        raise NotFound()
    out = svc.invoice_out(tctx.db, inv)
    data = pick(out, INV_COLS + ["subtotal", "tax_amount", "amount_paid", "amount_waived", "unit_number"]) | {
        "lines": [pick(line, ["description", "amount", "tax_amount", "total"]) for line in out.get("lines") or []]}
    return ToolResult(ok=True, summary=f"Invoice {inv.number}: total {inv.total}, outstanding {out['outstanding']}",
                      data=data, cards=[record_card(f"Invoice {inv.number}", pick(out, INV_COLS[1:]),
                                                    link=f"/billing/invoices/{inv.id}", entity_type="invoice",
                                                    entity_id=inv.id)])


class CollectionsIn(StrictIn):
    start: date | None = Field(None, description="Defaults to the first day of the current month")
    end: date | None = Field(None, description="Defaults to today")


def get_collections_summary(tctx: ToolContext, a: CollectionsIn) -> ToolResult:
    today = today_for(tctx)
    start, end = a.start or today.replace(day=1), a.end or today
    s = svc.collections_summary(tctx.db, tctx.access, project_id=tctx.project_filter("view_collections"),
                                start=start, end=end)
    return ToolResult(ok=True, label="calculated",
                      summary=f"Billed {s['billed']}, collected {s['collected']} ({s['collection_rate']}%), "
                              f"outstanding {s['outstanding']}, {s['units_overdue']} units overdue",
                      data=s, cards=[metric_card(f"Collections {start} to {end}",
                                                 pick(s, ["billed", "collected", "collection_rate", "outstanding",
                                                          "overdue", "units_overdue"]), link="/billing/collections")])


class PayLinkIn(StrictIn):
    amount: Decimal | None = Field(None, gt=0, description="Omit to pay the full outstanding amount")


def _prepare_link(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = PaymentLinkIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    if unit is None or not ctx.can("pay_dues", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id):
        raise NotFound()
    due = svc.unit_outstanding(db, unit.id)
    if due <= 0:
        raise ToolError("Nothing is due on this unit.")
    amount = data.amount or due
    if amount > due:
        raise ToolError(f"The amount exceeds the outstanding {due}.")
    return Prepared(params={"unit_id": str(unit.id), "amount": str(amount)},
                    summary=f"Create a payment link for {amount} for {unit.unit_number} (you complete the payment on "
                            f"the checkout page)",
                    preview={"unit": unit.unit_number, "amount": amount, "outstanding": due, "gateway": "sandbox"})


def _execute_link(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    out = svc.create_payment_link(db, ctx, PaymentLinkIn.model_validate(p))
    return Executed("payment", out["payment_id"], {"number": out["number"], "amount": str(out["amount"]),
                                                   "checkout_url": out["checkout_url"], "sandbox": out["sandbox"]},
                    message="Payment link ready — open it to pay")


def create_payment_link_draft(tctx: ToolContext, a: PayLinkIn) -> ToolResult:
    unit = tctx.unit("pay_dues")
    return create_draft(tctx, "billing.payment_link", {"unit_id": str(unit.id),
                                                       "amount": str(a.amount) if a.amount else None})


register_action(ActionSpec("billing.payment_link", "billing", "pay_dues", "Payment link", _prepare_link,
                           _execute_link, link="/billing"))

R, D = ToolKind.READ, ToolKind.DRAFT
TOOLS: list[AITool] = [
    AITool("get_my_dues", "Outstanding and overdue amounts, open invoices and last payment for the user's unit(s).",
           R, "view_dues", NoInput, get_my_dues, ("due", "dues", "outstanding", "owe", "maintenance bill", "pay",
                                                  "balance", "invoice")),
    AITool("get_my_payment_history", "Payments made for the user's unit over N months.", R, "view_dues", HistoryIn,
           get_my_payment_history, ("payment history", "receipt", "paid")),
    AITool("get_invoice_details", "Lines, tax and payment state of one invoice.", R, "view_dues", InvoiceIn,
           get_invoice_details),
    AITool("get_collections_summary", "Billed vs collected, collection rate, ageing and overdue units for a period.",
           R, "view_collections", CollectionsIn, get_collections_summary, ("collection", "defaulter", "ageing",
                                                                           "aging", "arrears")),
    AITool("create_payment_link_draft", "Prepare a payment link for the unit's dues. DRAFT only; the resident pays on "
           "the checkout page themselves.", D, "pay_dues", PayLinkIn, create_payment_link_draft),
]
