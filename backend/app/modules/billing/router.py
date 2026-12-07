"""Billing API: dues, invoices, ledger, cycles, charge rules, payments (mock gateway), receipts, waivers."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import Forbidden, ValidationFailed
from app.core.idempotency import run_idempotent
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import PageParams, paginate
from app.modules.billing import service
from app.modules.billing.models import (
    BillingCycle,
    ChargeRule,
    ChargeType,
    Invoice,
    LedgerEntry,
    Payment,
    Waiver,
)
from app.modules.billing.schemas import (
    ChargeRuleIn,
    ChargeRuleOut,
    ChargeRuleUpdate,
    ChargeTypeIn,
    ChargeTypeOut,
    CycleIn,
    CycleOut,
    LateFeeRunIn,
    LedgerEntryOut,
    MockCompleteIn,
    OfflinePaymentIn,
    OpeningBalancesIn,
    PaymentLinkIn,
    PaymentLinkOut,
    PaymentReverseIn,
    WaiverIn,
    WaiverOut,
)

router = APIRouter(prefix="/billing", tags=["billing"])


STAFF_PERMS = ("generate_invoices", "view_collections", "manage_charge_rules", "record_offline_payment",
               "waive_charges", "approve_waiver")


def _require_billing_staff(ctx: AccessContext) -> None:
    if not any(ctx.has_permission_anywhere(p) for p in STAFF_PERMS):
        raise Forbidden()


def _rule_out(r: ChargeRule) -> ChargeRuleOut:
    out = ChargeRuleOut.model_validate(r)
    out.charge_type_code = r.charge_type.code if r.charge_type else None
    return out


# ------------------------------------------------------------------ dues & invoices
@router.get("/dues")
def dues(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """Without unit_id: the caller's own units. Staff pass unit_id."""
    if unit_id:
        return service.unit_dues(db, ctx, unit_id)
    return service.my_dues(db, ctx)


@router.get("/invoices")
def list_invoices(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None, status: str | None = None,
                  cycle_id: uuid.UUID | None = None, overdue: bool = False, page: PageParams = Depends(),
                  ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(Invoice), Invoice, "view_dues")
    if project_id:
        stmt = stmt.where(Invoice.project_id == project_id)
    if unit_id:
        stmt = stmt.where(Invoice.unit_id == unit_id)
    if status:
        stmt = stmt.where(Invoice.status == status)
    if cycle_id:
        stmt = stmt.where(Invoice.billing_cycle_id == cycle_id)
    if overdue:
        stmt = stmt.where(Invoice.status.in_(service.OPEN_STATES), Invoice.due_date < date.today())
    stmt = stmt.order_by(Invoice.issue_date.desc(), Invoice.number.desc())
    return paginate(db, stmt, page, lambda i: service.invoice_out(db, i))


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.invoice_out(db, get_scoped_or_404(db, ctx, Invoice, invoice_id, "view_dues"))


@router.get("/ledger")
def ledger(unit_id: uuid.UUID, page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx),
           db: Session = Depends(get_db)):
    service.unit_dues(db, ctx, unit_id)  # scope check (404 when not visible)
    stmt = (select(LedgerEntry).where(LedgerEntry.unit_id == unit_id)
            .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id))
    result = paginate(db, stmt, page, lambda e: LedgerEntryOut.model_validate(e))
    result["balance"] = service.account_balance(db, unit_id)
    return result


# ------------------------------------------------------------------ charge configuration
@router.get("/charge-types", response_model=list[ChargeTypeOut])
def list_charge_types(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("view_dues")
    return db.execute(select(ChargeType).order_by(ChargeType.name)).scalars().all()


@router.post("/charge-types", response_model=ChargeTypeOut, status_code=201)
def create_charge_type(data: ChargeTypeIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_charge_type(db, ctx, data)


@router.get("/charge-rules", response_model=list[ChargeRuleOut])
def list_charge_rules(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    _require_billing_staff(ctx)
    stmt = ctx.apply(select(ChargeRule), ChargeRule, "view_dues")
    if project_id:
        stmt = stmt.where(ChargeRule.project_id == project_id)
    return [_rule_out(r) for r in db.execute(stmt.order_by(ChargeRule.effective_from.desc())).scalars()]


@router.post("/charge-rules", response_model=ChargeRuleOut, status_code=201)
def create_charge_rule(data: ChargeRuleIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _rule_out(service.create_charge_rule(db, ctx, data))


@router.patch("/charge-rules/{rule_id}", response_model=ChargeRuleOut)
def update_charge_rule(rule_id: uuid.UUID, data: ChargeRuleUpdate, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return _rule_out(service.update_charge_rule(db, ctx, rule_id, data))


# ------------------------------------------------------------------ cycles
@router.get("/cycles", response_model=list[CycleOut])
def list_cycles(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    _require_billing_staff(ctx)
    stmt = ctx.apply(select(BillingCycle), BillingCycle, "view_dues")
    if project_id:
        stmt = stmt.where(BillingCycle.project_id == project_id)
    return db.execute(stmt.order_by(BillingCycle.period_start.desc())).scalars().all()


@router.post("/cycles", response_model=CycleOut, status_code=201)
def create_cycle(data: CycleIn, request: Request, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: CycleOut.model_validate(service.create_cycle(db, ctx, data)))


@router.post("/cycles/{cycle_id}/generate")
def generate_cycle(cycle_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    get_scoped_or_404(db, ctx, BillingCycle, cycle_id, "view_dues")
    return service.generate_cycle(db, ctx, cycle_id)


@router.post("/cycles/{cycle_id}/close", response_model=CycleOut)
def close_cycle(cycle_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.close_cycle(db, ctx, cycle_id)


# ------------------------------------------------------------------ payments
@router.post("/payments/link", response_model=PaymentLinkOut, status_code=201)
def payment_link(data: PaymentLinkIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data, lambda: service.create_payment_link(db, ctx, data))


@router.post("/payments/offline", status_code=201)
def offline_payment(data: OfflinePaymentIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.payment_out(db, service.record_offline_payment(db, ctx, data)))


@router.post("/payments/{payment_id}/reverse")
def reverse_payment(payment_id: uuid.UUID, data: PaymentReverseIn, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return service.payment_out(db, service.reverse_payment(db, ctx, payment_id, data.reason))


@router.get("/payments")
def list_payments(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None, status: str | None = None,
                  page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(Payment), Payment, "view_dues")
    if project_id:
        stmt = stmt.where(Payment.project_id == project_id)
    if unit_id:
        stmt = stmt.where(Payment.unit_id == unit_id)
    if status:
        stmt = stmt.where(Payment.status == status)
    return paginate(db, stmt.order_by(Payment.created_at.desc()), page, lambda p: service.payment_out(db, p))


@router.get("/payments/{payment_id}")
def get_payment(payment_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.payment_out(db, get_scoped_or_404(db, ctx, Payment, payment_id, "view_dues"))


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.receipt_payload(db, ctx, receipt_id)


@router.post("/webhooks/{provider}")
async def webhook(provider: str, request: Request, db: Session = Depends(get_db)):
    """Public endpoint for the payment gateway. Authenticated by HMAC signature, de-duplicated by event id."""
    body = await request.body()
    if len(body) > 64 * 1024:
        raise ValidationFailed("Payload too large")
    return service.process_webhook(db, provider, body, dict(request.headers))


@router.get("/mock-checkout/{order_id}")
def mock_checkout(order_id: str, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.mock_checkout(db, ctx, order_id)


@router.post("/mock-checkout/{order_id}/complete")
def mock_complete(order_id: str, data: MockCompleteIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return service.payment_out(db, service.mock_complete(db, ctx, order_id, data.outcome == "success"))


# ------------------------------------------------------------------ waivers, late fees, opening balances
@router.post("/waivers", response_model=WaiverOut, status_code=201)
def create_waiver(data: WaiverIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: WaiverOut.model_validate(service.request_waiver(db, ctx, data)))


@router.get("/waivers")
def list_waivers(project_id: uuid.UUID | None = None, status: str | None = None, page: PageParams = Depends(),
                 ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    _require_billing_staff(ctx)
    stmt = ctx.apply(select(Waiver), Waiver, "view_dues")
    if project_id:
        stmt = stmt.where(Waiver.project_id == project_id)
    if status:
        stmt = stmt.where(Waiver.status == status)
    return paginate(db, stmt.order_by(Waiver.created_at.desc()), page, lambda w: WaiverOut.model_validate(w))


@router.post("/late-fees/apply")
def late_fees(data: LateFeeRunIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.apply_late_fees(db, ctx, data.project_id, data.as_of)


@router.post("/opening-balances")
def opening_balances(data: OpeningBalancesIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data, lambda: service.import_opening_balances(db, ctx, data),
                          status_code=200)


@router.get("/collections")
def collections(start: date, end: date, project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    if end < start:
        raise ValidationFailed("end must be on or after start")
    return service.collections_summary(db, ctx, project_id=project_id, start=start, end=end)
