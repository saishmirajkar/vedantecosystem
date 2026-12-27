"""Resident billing services.

Integrity rules (see docs/DATABASE_SCHEMA.md §3):
* Every balance change is a ledger entry; `unit_accounts.balance` is updated in the same transaction under a row lock.
* Ledger entries are append-only (DB trigger) and unique per (entry_type, reference_type, reference_id), so a business
  event can never be posted twice.
* Invoices are unique per (unit, cycle); ad-hoc charges are unique per source (e.g. one amenity booking -> one line).
* Payments settle only through a signature-verified, de-duplicated gateway event or an audited offline entry.
* Payments are allocated to open invoices oldest-first (FIFO). Unallocated payment credit is applied automatically
  to invoices issued later. Invariant: balance = Σ outstanding(open invoices) − unallocated payment credit.
* Waivers and debit adjustments execute only after approval by a second person with `approve_waiver`.
"""

from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import AppError, Conflict, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import local_dt, local_today, money, next_number, tax_of, utcnow
from app.integrations.payments import get_gateway
from app.modules.billing.models import (
    BillingCycle,
    ChargeRule,
    ChargeType,
    Invoice,
    InvoiceLine,
    LedgerEntry,
    Payment,
    PaymentAllocation,
    PaymentGatewayEvent,
    PendingCharge,
    Receipt,
    UnitAccount,
    Waiver,
)
from app.modules.billing.schemas import (
    ChargeRuleIn,
    ChargeRuleUpdate,
    ChargeTypeIn,
    CycleIn,
    OfflinePaymentIn,
    OpeningBalancesIn,
    PaymentLinkIn,
    WaiverIn,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.approvals import ApprovalHandler, register_handler, request_approval
from app.modules.platform_core.models import ActionApproval, Company, Project, Unit, UnitOwnership
from app.modules.platform_core.recipients import unit_residents, users_with_permission
from app.modules.platform_core.service import project_settings, project_timezone

DEFAULT_CHARGE_TYPES: list[tuple[str, str, str, str]] = [
    # code, name, category, default tax rate
    ("maintenance", "Maintenance charges", "maintenance", "18"),
    ("sinking_fund", "Sinking fund", "fund", "0"),
    ("water", "Water charges", "utility", "0"),
    ("electricity_common", "Common area electricity", "utility", "0"),
    ("amenity_booking", "Amenity booking", "amenity", "18"),
    ("service_order", "Essential services", "services", "0"),
    ("concierge", "Concierge services", "concierge", "18"),
    ("repair", "Chargeable repairs", "repair", "18"),
    ("late_fee", "Late payment charges", "penalty", "0"),
    ("opening_balance", "Opening balance", "opening", "0"),
    ("adjustment", "Account adjustment", "adjustment", "0"),
    ("misc", "Miscellaneous", "other", "0"),
    # property factoring: costs are recharged at their full cost (VAT is already in the contractor's total)
    ("management_fee", "Factoring (management) fee", "maintenance", "0"),
    ("common_repairs", "Common repairs and maintenance", "repair", "0"),
    ("buildings_insurance", "Buildings insurance", "insurance", "0"),
]
OPEN_STATES = ("issued", "partially_paid")
CYCLE_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}


class FeeChanged(AppError):
    status_code = 409
    code = "fee_mismatch"


def check_fee(expected: Decimal | None, actual: Decimal, what: str) -> None:
    """Cost-bearing actions require the caller to echo the exact amount they were shown (`expected_fee`)."""
    if actual > 0 and (expected is None or money(expected) != money(actual)):
        raise FeeChanged(f"{what} costs {money(actual)}; confirm by sending expected_fee", details={"fee": str(actual)})


class InvalidSignature(AppError):
    status_code = 400
    code = "invalid_signature"


# ===================================================================================================== charge types


def ensure_charge_types(db: Session) -> None:
    existing = set(db.execute(select(ChargeType.code)).scalars())
    for code, name, category, rate in DEFAULT_CHARGE_TYPES:
        if code not in existing:
            db.add(ChargeType(code=code, name=name, category=category, default_tax_rate=Decimal(rate)))
    db.flush()


def charge_type(db: Session, code: str) -> ChargeType:
    ct = db.execute(select(ChargeType).where(ChargeType.code == code)).scalar_one_or_none()
    if ct is None:
        if any(c[0] == code for c in DEFAULT_CHARGE_TYPES):
            ensure_charge_types(db)
            return charge_type(db, code)
        raise ValidationFailed(f"Unknown charge type '{code}'")
    return ct


def create_charge_type(db: Session, ctx: AccessContext, data: ChargeTypeIn) -> ChargeType:
    ctx.require_anywhere("manage_charge_rules")
    if not ctx.is_company_wide:
        # Charge types are shared by every project in the deployment.
        raise ValidationFailed("Charge types are deployment-wide; ask a company administrator")
    if db.execute(select(ChargeType.id).where(ChargeType.code == data.code)).first():
        raise Conflict("A charge type with this code exists")
    ct = ChargeType(**data.model_dump())
    db.add(ct)
    db.flush()
    audit(db, ctx, "charge_type.created", "charge_type", ct.id, changes=data.model_dump())
    return ct


# ===================================================================================================== charge rules


def create_charge_rule(db: Session, ctx: AccessContext, data: ChargeRuleIn) -> ChargeRule:
    ctx.require("manage_charge_rules", project_id=data.project_id, visible_perm="view_dues")
    ct = charge_type(db, data.charge_type_code)
    overlap = db.execute(select(ChargeRule.id).where(
        ChargeRule.project_id == data.project_id, ChargeRule.charge_type_id == ct.id, ChargeRule.is_active.is_(True),
        or_(ChargeRule.effective_to.is_(None), ChargeRule.effective_to >= data.effective_from),
        *([ChargeRule.effective_from <= data.effective_to] if data.effective_to else []),
    )).first()
    if overlap:
        raise Conflict("An active rule for this charge type overlaps these dates; end it first (set effective_to)")
    rule = ChargeRule(project_id=data.project_id, charge_type_id=ct.id, name=data.name, basis=data.basis,
                      rate=data.rate, unit_type_rates={k: str(v) for k, v in data.unit_type_rates.items()},
                      tax_rate=data.tax_rate, frequency=data.frequency, effective_from=data.effective_from,
                      effective_to=data.effective_to, created_by=ctx.user_id)
    db.add(rule)
    db.flush()
    audit(db, ctx, "charge_rule.created", "charge_rule", rule.id, project_id=data.project_id,
          changes=data.model_dump(mode="json"))
    return rule


def update_charge_rule(db: Session, ctx: AccessContext, rule_id: uuid.UUID, data: ChargeRuleUpdate) -> ChargeRule:
    rule = get_scoped_or_404(db, ctx, ChargeRule, rule_id, "view_dues")
    ctx.require("manage_charge_rules", project_id=rule.project_id)
    changes = data.model_dump(exclude_unset=True)
    if "effective_to" in changes and changes["effective_to"] and changes["effective_to"] < rule.effective_from:
        raise ValidationFailed("effective_to must be on or after effective_from")
    for k, v in changes.items():
        setattr(rule, k, v)
    audit(db, ctx, "charge_rule.updated", "charge_rule", rule.id, project_id=rule.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return rule


def rule_amount(rule: ChargeRule, unit: Unit, cycle_months: int) -> tuple[Decimal, Decimal] | None:
    """(quantity, rate) for one unit and one cycle, or None when the rule does not apply to the unit."""
    factor = Decimal(cycle_months) / Decimal(CYCLE_MONTHS.get(rule.frequency, 1))
    if rule.basis == "flat":
        return Decimal("1"), (rule.rate * factor).quantize(Decimal("0.0001"))
    if rule.basis in ("per_sqft_carpet", "per_sqft_super"):
        area = unit.carpet_area if rule.basis == "per_sqft_carpet" else unit.super_area
        if not area:
            return None
        return Decimal(area), (rule.rate * factor).quantize(Decimal("0.0001"))
    if rule.basis == "per_unit_type":
        amt = (rule.unit_type_rates or {}).get(str(unit.unit_type_id)) if unit.unit_type_id else None
        if amt is None:
            return None
        return Decimal("1"), (Decimal(str(amt)) * factor).quantize(Decimal("0.0001"))
    return None


# ===================================================================================================== ledger


def lock_account(db: Session, unit: Unit) -> UnitAccount:
    db.execute(pg_insert(UnitAccount).values(unit_id=unit.id, project_id=unit.project_id, balance=Decimal("0"))
               .on_conflict_do_nothing(index_elements=["unit_id"]))
    return db.execute(select(UnitAccount).where(UnitAccount.unit_id == unit.id).with_for_update()).scalar_one()


def post_ledger(db: Session, *, unit: Unit, entry_type: str, reference_type: str, reference_id: uuid.UUID,
                description: str, debit: Decimal = Decimal("0"), credit: Decimal = Decimal("0"),
                actor_id: uuid.UUID | None = None) -> LedgerEntry:
    debit, credit = money(debit), money(credit)
    if (debit > 0) == (credit > 0) or debit < 0 or credit < 0:
        raise ValueError("A ledger entry has exactly one positive side")
    acct = lock_account(db, unit)
    acct.balance = money(acct.balance + debit - credit)
    entry = LedgerEntry(project_id=unit.project_id, unit_id=unit.id, entry_type=entry_type, debit=debit, credit=credit,
                        balance_after=acct.balance, reference_type=reference_type, reference_id=reference_id,
                        description=description[:255], created_by=actor_id)
    db.add(entry)
    db.flush()
    return entry


def account_balance(db: Session, unit_id: uuid.UUID) -> Decimal:
    bal = db.execute(select(UnitAccount.balance).where(UnitAccount.unit_id == unit_id)).scalar_one_or_none()
    return money(bal or 0)


# ===================================================================================================== invoices


def refresh_status(inv: Invoice) -> None:
    if inv.status == "void":
        return
    if inv.outstanding <= 0:
        inv.status = "paid" if inv.amount_paid > 0 else "waived"
    elif inv.amount_paid > 0 or inv.amount_waived > 0:
        inv.status = "partially_paid"
    else:
        inv.status = "issued"


def _project(db: Session, project_id: uuid.UUID) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise NotFound()
    return p


def create_invoice(db: Session, *, unit: Unit, invoice_type: str, issue_date: date, due_date: date,
                   lines: list[dict[str, Any]], cycle: BillingCycle | None = None,
                   actor_id: uuid.UUID | None = None, notify_residents: bool = True) -> Invoice:
    """Create an invoice with lines, post its ledger debit and apply any unallocated credit."""
    if not lines:
        raise ValidationFailed("An invoice needs at least one line")
    project = _project(db, unit.project_id)
    inv = Invoice(number=next_number(db, f"invoice:{project.code}", f"INV-{project.code}"), project_id=unit.project_id,
                  tower_id=unit.tower_id, unit_id=unit.id, billing_cycle_id=cycle.id if cycle else None,
                  invoice_type=invoice_type, issue_date=issue_date, due_date=due_date, created_by=actor_id)
    db.add(inv)
    db.flush()
    subtotal = tax_total = Decimal("0")
    for ln in lines:
        qty = Decimal(ln.get("quantity", 1))
        rate = Decimal(ln["rate"])
        amount = money(qty * rate)
        tax = tax_of(amount, ln.get("tax_rate"))
        line = InvoiceLine(invoice_id=inv.id, project_id=unit.project_id, charge_type_id=ln["charge_type_id"],
                           description=ln["description"][:255], quantity=qty, rate=rate, amount=amount,
                           tax_rate=Decimal(ln.get("tax_rate") or 0), tax_amount=tax, total=amount + tax,
                           source_type=ln.get("source_type"), source_id=ln.get("source_id"))
        db.add(line)
        db.flush()
        if ln.get("pending_charge"):
            ln["pending_charge"].invoice_line_id = line.id
        subtotal += amount
        tax_total += tax
    inv.subtotal, inv.tax_amount, inv.total = money(subtotal), money(tax_total), money(subtotal + tax_total)
    if inv.total <= 0:
        raise ValidationFailed("Invoice total must be positive")
    post_ledger(db, unit=unit, entry_type="invoice", reference_type="invoice", reference_id=inv.id,
                description=f"Invoice {inv.number}", debit=inv.total, actor_id=actor_id)
    apply_unallocated_credit(db, unit)
    if notify_residents:
        notify(db, unit_residents(db, unit.id, "view_dues"), title=f"New bill {inv.number}",
               body=f"Amount {inv.total}, due {inv.due_date.isoformat()}", category="billing",
               project_id=unit.project_id, link=f"/billing/invoices/{inv.id}", entity_type="invoice",
               entity_id=inv.id)
    return inv


def open_invoices(db: Session, unit_id: uuid.UUID, *, lock: bool = False) -> list[Invoice]:
    stmt = (select(Invoice).where(Invoice.unit_id == unit_id, Invoice.status.in_(OPEN_STATES))
            .order_by(Invoice.due_date, Invoice.issue_date, Invoice.number))
    if lock:
        stmt = stmt.with_for_update()
    return list(db.execute(stmt).scalars())


def _allocated(db: Session, payment_id: uuid.UUID) -> Decimal:
    return money(db.execute(select(func.coalesce(func.sum(PaymentAllocation.amount), 0))
                            .where(PaymentAllocation.payment_id == payment_id)).scalar_one())


def allocate(db: Session, payment: Payment, available: Decimal) -> list[PaymentAllocation]:
    out: list[PaymentAllocation] = []
    remaining = money(available)
    for inv in open_invoices(db, payment.unit_id, lock=True):
        if remaining <= 0:
            break
        take = min(remaining, inv.outstanding)
        if take <= 0:
            continue
        inv.amount_paid = money(inv.amount_paid + take)
        refresh_status(inv)
        a = PaymentAllocation(payment_id=payment.id, invoice_id=inv.id, amount=take)
        db.add(a)
        out.append(a)
        remaining -= take
    db.flush()
    return out


def apply_unallocated_credit(db: Session, unit: Unit) -> None:
    payments = db.execute(select(Payment).where(Payment.unit_id == unit.id, Payment.status == "succeeded")
                          .order_by(Payment.paid_at, Payment.created_at)).scalars().all()
    for p in payments:
        free = money(p.amount - _allocated(db, p.id))
        if free > 0:
            allocate(db, p, free)


def _unallocate(db: Session, inv: Invoice, amount: Decimal) -> None:
    """Release `amount` of payment allocations from an invoice (newest first), returning it to payment credit."""
    remaining = money(amount)
    allocs = db.execute(select(PaymentAllocation).where(PaymentAllocation.invoice_id == inv.id)
                        .order_by(PaymentAllocation.created_at.desc())).scalars().all()
    for a in allocs:
        if remaining <= 0:
            break
        take = min(remaining, a.amount)
        a.amount = money(a.amount - take)
        inv.amount_paid = money(inv.amount_paid - take)
        remaining -= take
        if a.amount == 0:
            db.delete(a)
    db.flush()


def _invoice_out(db: Session, inv: Invoice, today: date | None = None) -> dict[str, Any]:
    from app.modules.billing.schemas import InvoiceOut

    out = InvoiceOut.model_validate(inv)
    unit = db.get(Unit, inv.unit_id)
    out.unit_number = unit.unit_number if unit else None
    today = today or local_today(project_timezone(db, inv.project_id))
    out.is_overdue = inv.status in OPEN_STATES and inv.due_date < today
    return out.model_dump(mode="json")


def invoice_out(db: Session, inv: Invoice) -> dict[str, Any]:
    return _invoice_out(db, inv)


# ===================================================================================================== cycles


def _label(start: date, end: date) -> str:
    if start.day == 1 and (end + timedelta(days=1)).day == 1 and start.month == end.month:
        return start.strftime("%b %Y")
    return f"{start.isoformat()} to {end.isoformat()}"


def create_cycle(db: Session, ctx: AccessContext, data: CycleIn) -> BillingCycle:
    ctx.require("generate_invoices", project_id=data.project_id, visible_perm="view_dues")
    s = project_settings(db, data.project_id)
    overlap = db.execute(select(BillingCycle.id).where(BillingCycle.project_id == data.project_id,
                                                       BillingCycle.period_start <= data.period_end,
                                                       BillingCycle.period_end >= data.period_start)).first()
    if overlap:
        raise Conflict("A billing cycle already covers part of this period")
    cycle = BillingCycle(project_id=data.project_id, label=data.label or _label(data.period_start, data.period_end),
                         period_start=data.period_start, period_end=data.period_end,
                         due_date=data.due_date or data.period_start + timedelta(days=s.billing.due_days),
                         created_by=ctx.user_id)
    db.add(cycle)
    db.flush()
    audit(db, ctx, "billing_cycle.created", "billing_cycle", cycle.id, project_id=data.project_id,
          changes=data.model_dump(mode="json"))
    return cycle


def billable_units(db: Session, project_id: uuid.UUID) -> list[Unit]:
    """Units with an active ownership (someone to bill). Unsold inventory is not billed by the platform."""
    owned = select(UnitOwnership.unit_id).where(UnitOwnership.to_date.is_(None))
    return list(db.execute(select(Unit).where(Unit.project_id == project_id, Unit.id.in_(owned))
                           .order_by(Unit.unit_number)).scalars())


def generate_cycle(db: Session, ctx: AccessContext | None, cycle_id: uuid.UUID) -> dict[str, Any]:
    """Idempotent: units that already have an invoice for the cycle are skipped; re-running only fills gaps."""
    cycle = db.execute(select(BillingCycle).where(BillingCycle.id == cycle_id).with_for_update()).scalar_one_or_none()
    if cycle is None:
        raise NotFound()
    if ctx is not None:
        ctx.require("generate_invoices", project_id=cycle.project_id, visible_perm="view_dues")
    if cycle.status == "closed":
        raise InvalidTransition("The cycle is closed")
    actor = getattr(ctx, "user_id", None)
    s = project_settings(db, cycle.project_id)
    months = max(1, round(((cycle.period_end - cycle.period_start).days + 1) / 30.4))
    rules = db.execute(select(ChargeRule).where(
        ChargeRule.project_id == cycle.project_id, ChargeRule.is_active.is_(True),
        ChargeRule.effective_from <= cycle.period_end,
        or_(ChargeRule.effective_to.is_(None), ChargeRule.effective_to >= cycle.period_start),
    ).order_by(ChargeRule.effective_from.desc())).scalars().all()
    by_type: dict[uuid.UUID, ChargeRule] = {}
    for r in rules:  # latest effective rule per charge type wins
        by_type.setdefault(r.charge_type_id, r)
    existing = set(db.execute(select(Invoice.unit_id).where(Invoice.billing_cycle_id == cycle.id)).scalars())
    created = skipped = 0
    total = Decimal("0")
    for unit in billable_units(db, cycle.project_id):
        if unit.id in existing:
            skipped += 1
            continue
        lines: list[dict[str, Any]] = []
        for rule in by_type.values():
            qr = rule_amount(rule, unit, months)
            if qr is None:
                continue
            qty, rate = qr
            lines.append({"charge_type_id": rule.charge_type_id, "description": f"{rule.name} ({cycle.label})",
                          "quantity": qty, "rate": rate,
                          "tax_rate": rule.tax_rate if rule.tax_rate is not None else rule.charge_type.default_tax_rate})
        if s.billing.adhoc_billing_mode == "consolidated":
            for pc in db.execute(select(PendingCharge).where(PendingCharge.unit_id == unit.id,
                                                             PendingCharge.invoice_line_id.is_(None))
                                 .with_for_update()).scalars():
                lines.append({"charge_type_id": pc.charge_type_id, "description": pc.description, "quantity": 1,
                              "rate": pc.amount, "tax_rate": pc.tax_rate, "source_type": pc.source_type,
                              "source_id": pc.source_id, "pending_charge": pc})
        lines = [ln for ln in lines if money(Decimal(ln["quantity"]) * Decimal(ln["rate"])) > 0]
        if not lines:
            skipped += 1
            continue
        try:
            with db.begin_nested():
                inv = create_invoice(db, unit=unit, invoice_type="cycle", issue_date=cycle.period_start,
                                     due_date=cycle.due_date, lines=lines, cycle=cycle, actor_id=actor)
        except IntegrityError:
            skipped += 1  # a concurrent run created it: the unique index keeps generation idempotent
            continue
        created += 1
        total += inv.total
    cycle.status = "generated"
    cycle.generated_at = utcnow()
    audit(db, ctx, "billing_cycle.generated", "billing_cycle", cycle.id, project_id=cycle.project_id,
          changes={"created": created, "skipped": skipped, "total": total},
          actor_type=None if ctx else "system")
    return {"cycle_id": cycle.id, "invoices_created": created, "units_skipped": skipped, "amount": money(total)}


def close_cycle(db: Session, ctx: AccessContext, cycle_id: uuid.UUID) -> BillingCycle:
    cycle = get_scoped_or_404(db, ctx, BillingCycle, cycle_id, "view_dues")
    ctx.require("generate_invoices", project_id=cycle.project_id)
    if cycle.status != "generated":
        raise InvalidTransition("Only generated cycles can be closed")
    cycle.status = "closed"
    audit(db, ctx, "billing_cycle.closed", "billing_cycle", cycle.id, project_id=cycle.project_id)
    return cycle


# ===================================================================================================== ad-hoc charges


def post_charge(db: Session, *, unit_id: uuid.UUID, charge_code: str, description: str, amount: Decimal,
                source_type: str, source_id: uuid.UUID, tax_rate: Decimal | None = None,
                actor_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Bill a pillar charge (amenity booking, service order, concierge request, chargeable repair, late fee).

    `amount` excludes tax. Idempotent per (source_type, source_id). Mode follows the project's
    `billing.adhoc_billing_mode`: per_order -> an ad-hoc invoice now; consolidated -> a pending charge that the next
    cycle invoice picks up."""
    return post_charges(db, unit_id=unit_id, charge_code=charge_code, actor_id=actor_id, lines=[
        {"description": description, "amount": amount, "tax_rate": tax_rate, "source_type": source_type,
         "source_id": source_id}])


def post_charges(db: Session, *, unit_id: uuid.UUID, charge_code: str, lines: list[dict[str, Any]],
                 actor_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Bill several lines of one pillar action (e.g. the items of a service order) together: one ad-hoc invoice in
    per_order mode, one pending charge per line in consolidated mode. Each line is
    {description, amount (excl. tax), tax_rate|None, source_type, source_id} and is idempotent per source, so each
    line can be reversed on its own with `reverse_charge`."""
    lines = [dict(ln, amount=money(ln["amount"])) for ln in lines if money(ln["amount"]) > 0]
    if not lines:
        return {"mode": "none"}
    first = lines[0]
    line = db.execute(select(InvoiceLine).where(InvoiceLine.source_type == first["source_type"],
                                                InvoiceLine.source_id == first["source_id"])).scalar_one_or_none()
    if line is not None:
        inv = db.get(Invoice, line.invoice_id)
        return {"mode": "per_order", "invoice_id": inv.id, "invoice_number": inv.number, "total": inv.total,
                "replayed": True}
    pending = db.execute(select(PendingCharge).where(PendingCharge.source_type == first["source_type"],
                                                     PendingCharge.source_id == first["source_id"])
                         ).scalar_one_or_none()
    if pending is not None:
        return {"mode": "consolidated", "pending_charge_id": pending.id, "total": pending.amount, "replayed": True}
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise NotFound()
    ct = charge_type(db, charge_code)
    for ln in lines:
        ln["tax_rate"] = ct.default_tax_rate if ln.get("tax_rate") is None else Decimal(ln["tax_rate"])
    s = project_settings(db, unit.project_id)
    if s.billing.adhoc_billing_mode == "consolidated" and charge_code != "late_fee":
        ids = []
        total = Decimal("0")
        for ln in lines:
            pc = PendingCharge(project_id=unit.project_id, unit_id=unit.id, charge_type_id=ct.id,
                               description=ln["description"][:255], amount=ln["amount"], tax_rate=ln["tax_rate"],
                               source_type=ln["source_type"], source_id=ln["source_id"])
            db.add(pc)
            db.flush()
            ids.append(pc.id)
            total += ln["amount"] + tax_of(ln["amount"], ln["tax_rate"])
        return {"mode": "consolidated", "pending_charge_id": ids[0], "pending_charge_ids": ids, "total": money(total)}
    today = local_today(project_timezone(db, unit.project_id))
    inv = create_invoice(db, unit=unit, invoice_type="adhoc", issue_date=today,
                         due_date=today + timedelta(days=s.billing.due_days), actor_id=actor_id,
                         lines=[{"charge_type_id": ct.id, "description": ln["description"], "quantity": 1,
                                 "rate": ln["amount"], "tax_rate": ln["tax_rate"], "source_type": ln["source_type"],
                                 "source_id": ln["source_id"]} for ln in lines])
    return {"mode": "per_order", "invoice_id": inv.id, "invoice_number": inv.number, "total": inv.total}


def reverse_charge(db: Session, *, source_type: str, source_id: uuid.UUID, reason: str,
                   actor_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Cancel a pillar charge (e.g. a cancelled booking). Pending charges are dropped; invoiced charges get a credit
    entry; if the invoice was already paid, the payment credit is released and re-applied to other open invoices."""
    pending = db.execute(select(PendingCharge).where(PendingCharge.source_type == source_type,
                                                     PendingCharge.source_id == source_id)
                         .with_for_update()).scalar_one_or_none()
    if pending is not None and pending.invoice_line_id is None:
        db.delete(pending)
        db.flush()
        return {"reversed": "pending_charge"}
    line = db.execute(select(InvoiceLine).where(InvoiceLine.source_type == source_type,
                                                InvoiceLine.source_id == source_id)).scalar_one_or_none()
    if line is None:
        return {"reversed": "nothing"}
    if db.execute(select(LedgerEntry.id).where(LedgerEntry.entry_type == "charge_reversal",
                                               LedgerEntry.reference_type == "invoice_line",
                                               LedgerEntry.reference_id == line.id)).first():
        return {"reversed": "invoice_line", "replayed": True}
    inv = db.execute(select(Invoice).where(Invoice.id == line.invoice_id).with_for_update()).scalar_one()
    unit = db.get(Unit, inv.unit_id)
    post_ledger(db, unit=unit, entry_type="charge_reversal", reference_type="invoice_line", reference_id=line.id,
                description=f"Reversal: {line.description} ({reason})"[:255], credit=line.total, actor_id=actor_id)
    inv.amount_waived = money(inv.amount_waived + line.total)
    excess = money(inv.amount_paid + inv.amount_waived - inv.total)
    if excess > 0:
        _unallocate(db, inv, excess)
    refresh_status(inv)
    apply_unallocated_credit(db, unit)
    return {"reversed": "invoice_line", "amount": line.total, "invoice_id": inv.id}


# ===================================================================================================== payments


def unit_outstanding(db: Session, unit_id: uuid.UUID) -> Decimal:
    return money(sum((i.outstanding for i in open_invoices(db, unit_id)), Decimal("0")))


def overdue_amount(db: Session, unit_id: uuid.UUID, as_of: date) -> Decimal:
    return money(sum((i.outstanding for i in open_invoices(db, unit_id) if i.due_date < as_of), Decimal("0")))


def _unit_for(db: Session, ctx: AccessContext, unit_id: uuid.UUID, perm: str) -> Unit:
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise NotFound()
    ctx.require(perm, project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id, visible_perm="view_dues")
    return unit


def create_payment_link(db: Session, ctx: AccessContext, data: PaymentLinkIn) -> dict[str, Any]:
    unit = _unit_for(db, ctx, data.unit_id, "pay_dues")
    due = unit_outstanding(db, unit.id)
    if due <= 0:
        raise ValidationFailed("Nothing is due on this unit")
    amount = money(data.amount or due)
    if amount > due:
        raise ValidationFailed(f"Amount exceeds the outstanding {due}; advance payments are not enabled")
    project = _project(db, unit.project_id)
    company = db.execute(select(Company)).scalars().first()
    p = Payment(number=next_number(db, f"payment:{project.code}", f"PAY-{project.code}"), project_id=unit.project_id,
                unit_id=unit.id, amount=amount, method="online", status="created", gateway=get_gateway().name,
                payer_user_id=ctx.user_id, created_by=ctx.user_id)
    db.add(p)
    db.flush()
    order = get_gateway().create_order(payment_id=p.id, amount=amount, currency=company.currency if company else "INR")
    p.gateway_order_id = order.order_id
    p.status = "pending"
    audit(db, ctx, "payment.link_created", "payment", p.id, project_id=unit.project_id, changes={"amount": amount})
    return {"payment_id": p.id, "number": p.number, "amount": amount, "order_id": order.order_id,
            "checkout_url": order.checkout_url, "sandbox": True}


def settle_payment(db: Session, p: Payment, *, actor_id: uuid.UUID | None, issue_receipt: bool = True,
                   gateway_payment_id: str | None = None) -> Receipt | None:
    unit = db.get(Unit, p.unit_id)
    p.status = "succeeded"
    p.paid_at = p.paid_at or utcnow()
    if gateway_payment_id:
        p.gateway_payment_id = gateway_payment_id
    entry_type = "opening_credit" if p.method == "opening_credit" else "payment"
    post_ledger(db, unit=unit, entry_type=entry_type, reference_type="payment", reference_id=p.id,
                description=f"Payment {p.number} ({p.method})", credit=p.amount, actor_id=actor_id)
    allocate(db, p, p.amount)
    receipt = None
    if issue_receipt:
        project = _project(db, p.project_id)
        receipt = Receipt(number=next_number(db, f"receipt:{project.code}", f"RCT-{project.code}"), payment_id=p.id,
                          project_id=p.project_id, unit_id=p.unit_id, amount=p.amount, issued_at=utcnow())
        db.add(receipt)
        db.flush()
        recipients = set(unit_residents(db, unit.id, "view_dues"))
        if p.payer_user_id:
            recipients.add(p.payer_user_id)
        notify(db, list(recipients), title=f"Payment received: {p.amount}", body=f"Receipt {receipt.number}",
               category="billing", project_id=p.project_id, link=f"/billing/receipts/{receipt.id}",
               entity_type="receipt", entity_id=receipt.id)
    audit(db, None, "payment.settled", "payment", p.id, project_id=p.project_id,
          changes={"amount": p.amount, "method": p.method}, actor_type="user" if actor_id else "system")
    return receipt


def record_offline_payment(db: Session, ctx: AccessContext, data: OfflinePaymentIn) -> Payment:
    unit = _unit_for(db, ctx, data.unit_id, "record_offline_payment")
    project = _project(db, unit.project_id)
    if data.reference and db.execute(select(Payment.id).where(
            Payment.unit_id == unit.id, Payment.method == data.method, Payment.reference == data.reference,
            Payment.status == "succeeded")).first():
        raise Conflict("A payment with this reference is already recorded for the unit")
    paid_at = utcnow()
    if data.paid_on:
        if data.paid_on > local_today(project_timezone(db, unit.project_id)):
            raise ValidationFailed("paid_on cannot be in the future")
        paid_at = local_dt(data.paid_on, time(12, 0), project_timezone(db, unit.project_id))
    p = Payment(number=next_number(db, f"payment:{project.code}", f"PAY-{project.code}"), project_id=unit.project_id,
                unit_id=unit.id, amount=money(data.amount), method=data.method, status="pending",
                reference=data.reference, attachment_id=data.attachment_id, notes=data.notes, paid_at=paid_at,
                created_by=ctx.user_id)
    db.add(p)
    db.flush()
    settle_payment(db, p, actor_id=ctx.user_id)
    audit(db, ctx, "payment.offline_recorded", "payment", p.id, project_id=unit.project_id,
          changes={"amount": p.amount, "method": p.method, "reference": p.reference})
    return p


def reverse_payment(db: Session, ctx: AccessContext, payment_id: uuid.UUID, reason: str) -> Payment:
    """Record a bounced cheque / reversed transfer. Online refunds go through the gateway and are out of scope."""
    p = db.execute(select(Payment).where(Payment.id == payment_id).with_for_update()).scalar_one_or_none()
    if p is None or not ctx.can_on("view_dues", p):
        raise NotFound()
    ctx.require_on("record_offline_payment", p)
    if p.status != "succeeded" or p.method not in ("cheque", "bank_transfer", "cash", "upi"):
        raise InvalidTransition("Only settled offline payments can be reversed")
    unit = db.get(Unit, p.unit_id)
    post_ledger(db, unit=unit, entry_type="payment_reversal", reference_type="payment", reference_id=p.id,
                description=f"Reversal of {p.number}: {reason}"[:255], debit=p.amount, actor_id=ctx.user_id)
    for a in db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == p.id)).scalars().all():
        inv = db.execute(select(Invoice).where(Invoice.id == a.invoice_id).with_for_update()).scalar_one()
        inv.amount_paid = money(inv.amount_paid - a.amount)
        refresh_status(inv)
        db.delete(a)
    p.status = "reversed"
    p.failure_reason = reason
    db.flush()
    notify(db, unit_residents(db, unit.id, "view_dues"), title=f"Payment {p.number} reversed",
           body=reason, category="billing", project_id=p.project_id, priority="high")
    audit(db, ctx, "payment.reversed", "payment", p.id, project_id=p.project_id, changes={"reason": reason})
    return p


def process_webhook(db: Session, provider: str, body: bytes, headers: dict[str, str]) -> dict[str, Any]:
    try:
        gw = get_gateway(provider)
    except ValueError as e:
        raise NotFound() from e
    if not gw.verify_webhook(body, headers):
        audit(db, None, "payment.webhook_invalid_signature", "payment_gateway", None, actor_type="system",
              changes={"provider": provider, "size": len(body)})
        raise InvalidSignature("Webhook signature verification failed")
    try:
        evt = gw.parse_event(body)
    except (KeyError, ValueError, TypeError) as e:
        raise ValidationFailed("Malformed webhook payload") from e
    if db.execute(select(PaymentGatewayEvent.id).where(PaymentGatewayEvent.provider == provider,
                                                       PaymentGatewayEvent.event_id == evt.event_id)).first():
        return {"status": "duplicate"}
    row = PaymentGatewayEvent(provider=provider, event_id=evt.event_id, event_type=evt.event_type, payload=evt.raw,
                              signature_valid=True)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        return {"status": "duplicate"}
    p = db.execute(select(Payment).where(Payment.gateway_order_id == evt.order_id).with_for_update()).scalar_one_or_none()
    if p is None:
        row.outcome = "unknown_order"
    else:
        row.payment_id = p.id
        if evt.event_type == "payment.succeeded":
            if p.status == "succeeded":
                row.outcome = "already_settled"
            elif money(evt.amount) != p.amount:
                row.outcome = "amount_mismatch"
                p.status = "review"
                p.failure_reason = f"Gateway amount {evt.amount} differs from {p.amount}"
                notify(db, users_with_permission(db, "record_offline_payment", project_id=p.project_id),
                       title=f"Payment {p.number} needs review", body=p.failure_reason, category="billing",
                       project_id=p.project_id, priority="high")
            elif p.status in ("created", "pending", "failed"):
                settle_payment(db, p, actor_id=None, gateway_payment_id=evt.gateway_payment_id)
                row.outcome = "settled"
            else:
                row.outcome = f"ignored_{p.status}"
        elif evt.event_type == "payment.failed":
            if p.status in ("created", "pending"):
                p.status = "failed"
                p.failure_reason = evt.failure_reason or "Payment failed"
                row.outcome = "marked_failed"
            else:
                row.outcome = f"ignored_{p.status}"
        else:
            row.outcome = "ignored_type"
    row.processed_at = utcnow()
    db.flush()
    return {"status": "processed", "outcome": row.outcome}


def _payment_for_order(db: Session, ctx: AccessContext, order_id: str) -> Payment:
    p = db.execute(select(Payment).where(Payment.gateway_order_id == order_id)).scalar_one_or_none()
    if p is None or not ctx.can_on("pay_dues", p):
        raise NotFound()
    return p


def mock_checkout(db: Session, ctx: AccessContext, order_id: str) -> dict[str, Any]:
    p = _payment_for_order(db, ctx, order_id)
    unit = db.get(Unit, p.unit_id)
    return {"order_id": order_id, "payment_id": p.id, "number": p.number, "amount": p.amount, "status": p.status,
            "unit_number": unit.unit_number if unit else None, "sandbox": True,
            "notice": "Sandbox checkout. No real money moves and no card details are collected."}


def mock_complete(db: Session, ctx: AccessContext, order_id: str, success: bool) -> Payment:
    """Simulate the gateway: build a signed event and push it through the same webhook processing path."""
    from app.integrations.payments import SIGNATURE_HEADER, MockGateway

    p = _payment_for_order(db, ctx, order_id)
    gw = get_gateway()
    if not isinstance(gw, MockGateway):
        raise NotFound()
    if p.status not in ("created", "pending"):
        raise InvalidTransition(f"Payment is {p.status}")
    body = gw.build_event(order_id=order_id, amount=p.amount, success=success)
    process_webhook(db, gw.name, body, {SIGNATURE_HEADER: gw.sign(body)})
    db.refresh(p)
    return p


def payment_out(db: Session, p: Payment) -> dict[str, Any]:
    from app.modules.billing.schemas import AllocationOut, PaymentOut

    out = PaymentOut.model_validate(p)
    rows = db.execute(select(PaymentAllocation, Invoice.number).join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
                      .where(PaymentAllocation.payment_id == p.id).order_by(Invoice.due_date, Invoice.number)).all()
    out.allocations = [AllocationOut(invoice_id=a.invoice_id, invoice_number=n, amount=a.amount) for a, n in rows]
    out.receipt_id = db.execute(select(Receipt.id).where(Receipt.payment_id == p.id)).scalar_one_or_none()
    return out.model_dump(mode="json")


def receipt_payload(db: Session, ctx: AccessContext, receipt_id: uuid.UUID) -> dict[str, Any]:
    r = db.get(Receipt, receipt_id)
    if r is None or not ctx.can_on("view_dues", r):
        raise NotFound()
    p = db.get(Payment, r.payment_id)
    unit = db.get(Unit, r.unit_id)
    project = db.get(Project, r.project_id)
    company = db.execute(select(Company)).scalars().first()
    return {"id": r.id, "number": r.number, "issued_at": r.issued_at, "amount": r.amount,
            "unit_number": unit.unit_number, "project_name": project.name, "payment": payment_out(db, p),
            "company_name": company.name if company else ""}


def expire_stale_payments(db: Session, older_than_hours: int = 24) -> int:
    cutoff = utcnow() - timedelta(hours=older_than_hours)
    rows = db.execute(select(Payment).where(Payment.status.in_(["created", "pending"]), Payment.method == "online",
                                            Payment.created_at < cutoff).with_for_update(skip_locked=True)).scalars()
    n = 0
    for p in rows:
        p.status = "expired"
        n += 1
    return n


# ===================================================================================================== waivers


def request_waiver(db: Session, ctx: AccessContext, data: WaiverIn) -> Waiver:
    unit = _unit_for(db, ctx, data.unit_id, "waive_charges")
    amount = money(data.amount)
    if data.kind == "waiver":
        inv = db.get(Invoice, data.invoice_id)
        if inv is None or inv.unit_id != unit.id:
            raise ValidationFailed("The invoice does not belong to this unit")
        if inv.status not in OPEN_STATES:
            raise InvalidTransition("Only open invoices can be waived")
        if amount > inv.outstanding:
            raise ValidationFailed(f"Waiver exceeds the outstanding amount {inv.outstanding}")
    w = Waiver(project_id=unit.project_id, unit_id=unit.id, invoice_id=data.invoice_id, amount=amount,
               reason=data.reason, kind=data.kind, requested_by=ctx.user_id, created_by=ctx.user_id)
    db.add(w)
    db.flush()
    label = "Waiver" if data.kind == "waiver" else "Debit adjustment"
    a = request_approval(db, ctx, action_type="billing.waiver", title=f"{label} of {amount} for {unit.unit_number}",
                         params={"waiver_id": str(w.id), "unit_id": str(unit.id), "kind": data.kind,
                                 "invoice_id": str(data.invoice_id) if data.invoice_id else None,
                                 "amount": str(amount), "reason": data.reason},
                         required_permission="approve_waiver", project_id=unit.project_id, unit_id=unit.id,
                         entity_type="waiver", entity_id=w.id, amount=amount)
    w.approval_id = a.id
    audit(db, ctx, "waiver.requested", "waiver", w.id, project_id=unit.project_id,
          changes={"amount": amount, "kind": data.kind, "invoice_id": data.invoice_id})
    return w


def _execute_waiver(db: Session, ctx: AccessContext, a: ActionApproval) -> dict[str, Any]:
    w = db.execute(select(Waiver).where(Waiver.id == uuid.UUID(a.params["waiver_id"])).with_for_update()).scalar_one()
    if w.status != "pending_approval":
        raise InvalidTransition(f"Waiver is {w.status}")
    unit = db.get(Unit, w.unit_id)
    if w.kind == "waiver":
        inv = db.execute(select(Invoice).where(Invoice.id == w.invoice_id).with_for_update()).scalar_one()
        if inv.status not in OPEN_STATES or w.amount > inv.outstanding:
            raise InvalidTransition("The invoice outstanding changed since the request; raise a new waiver")
        entry = post_ledger(db, unit=unit, entry_type="waiver", reference_type="waiver", reference_id=w.id,
                            description=f"Waiver on {inv.number}: {w.reason}"[:255], credit=w.amount,
                            actor_id=ctx.user_id)
        inv.amount_waived = money(inv.amount_waived + w.amount)
        refresh_status(inv)
        w.ledger_entry_id = entry.id
        result: dict[str, Any] = {"waiver_id": str(w.id), "invoice_id": str(inv.id)}
    else:
        today = local_today(project_timezone(db, unit.project_id))
        due = today + timedelta(days=project_settings(db, unit.project_id).billing.due_days)
        inv = create_invoice(db, unit=unit, invoice_type="adhoc", issue_date=today, due_date=due, actor_id=ctx.user_id,
                             lines=[{"charge_type_id": charge_type(db, "adjustment").id, "description": w.reason,
                                     "quantity": 1, "rate": w.amount, "tax_rate": 0, "source_type": "waiver",
                                     "source_id": w.id}])
        w.ledger_entry_id = db.execute(select(LedgerEntry.id).where(
            LedgerEntry.entry_type == "invoice", LedgerEntry.reference_id == inv.id)).scalar_one()
        result = {"waiver_id": str(w.id), "invoice_id": str(inv.id)}
    w.status = "approved"
    notify(db, unit_residents(db, unit.id, "view_dues"), title=f"Account adjusted: {w.amount}", body=w.reason,
           category="billing", project_id=w.project_id)
    audit(db, ctx, "waiver.approved", "waiver", w.id, project_id=w.project_id, changes={"amount": w.amount})
    return result


def _reject_waiver(db: Session, ctx: AccessContext, a: ActionApproval) -> None:
    w = db.get(Waiver, uuid.UUID(a.params["waiver_id"]))
    if w and w.status == "pending_approval":
        w.status = "rejected"


register_handler(ApprovalHandler("billing.waiver", execute=_execute_waiver, on_reject=_reject_waiver))


# ===================================================================================================== late fees


def apply_late_fees(db: Session, ctx: AccessContext | None, project_id: uuid.UUID, as_of: date | None = None
                    ) -> dict[str, Any]:
    """One late fee per overdue cycle invoice (after the grace period). Idempotent via the charge source key."""
    if ctx is not None:
        ctx.require("generate_invoices", project_id=project_id, visible_perm="view_dues")
    s = project_settings(db, project_id)
    if not s.billing.late_fee.enabled:
        return {"enabled": False, "applied": 0, "amount": Decimal("0")}
    as_of = as_of or local_today(project_timezone(db, project_id))
    cutoff = as_of - timedelta(days=s.billing.late_fee.grace_days)
    invoices = db.execute(select(Invoice).where(
        Invoice.project_id == project_id, Invoice.invoice_type == "cycle", Invoice.status.in_(OPEN_STATES),
        Invoice.due_date < cutoff, Invoice.late_fee_applied_on.is_(None)).with_for_update()).scalars().all()
    applied = 0
    total = Decimal("0")
    for inv in invoices:
        lf = s.billing.late_fee
        fee = money(lf.value if lf.fee_type == "flat" else inv.outstanding * lf.value / Decimal(100))
        if fee <= 0:
            continue
        post_charge(db, unit_id=inv.unit_id, charge_code="late_fee", description=f"Late payment charge on {inv.number}",
                    amount=fee, source_type="late_fee", source_id=inv.id, actor_id=getattr(ctx, "user_id", None))
        inv.late_fee_applied_on = as_of
        applied += 1
        total += fee
    audit(db, ctx, "billing.late_fees_applied", "project", project_id, project_id=project_id,
          changes={"applied": applied, "amount": total, "as_of": as_of}, actor_type=None if ctx else "system")
    return {"enabled": True, "applied": applied, "amount": money(total)}


# ===================================================================================================== opening balances


def import_opening_balances(db: Session, ctx: AccessContext, data: OpeningBalancesIn) -> dict[str, Any]:
    ctx.require("generate_invoices", project_id=data.project_id, visible_perm="view_dues")
    units = {u.unit_number.upper(): u for u in db.execute(select(Unit).where(Unit.project_id == data.project_id))
             .scalars()}
    seen: set[str] = set()
    results = []
    for row in data.rows:
        key = row.unit_number.strip().upper()
        unit = units.get(key)
        status = "ok"
        if unit is None:
            status = "unknown_unit"
        elif key in seen:
            status = "duplicate_row"
        elif money(row.amount) == 0:
            status = "zero_amount"
        elif db.execute(select(InvoiceLine.id).where(InvoiceLine.source_type == "opening_balance",
                                                     InvoiceLine.source_id == unit.id)).first() or \
                db.execute(select(Payment.id).where(Payment.unit_id == unit.id,
                                                    Payment.method == "opening_credit")).first():
            status = "already_imported"
        seen.add(key)
        results.append({"unit_number": row.unit_number, "amount": money(row.amount), "status": status})
    errors = [r for r in results if r["status"] not in ("ok", "zero_amount")]
    summary = {"dry_run": data.dry_run, "rows": results, "ok": sum(r["status"] == "ok" for r in results),
               "errors": len(errors)}
    if data.dry_run:
        return summary
    if errors:
        raise ValidationFailed("Fix the rows with errors before importing", details=errors)
    project = _project(db, data.project_id)
    for row, res in zip(data.rows, results, strict=True):
        if res["status"] != "ok":
            continue
        unit = units[row.unit_number.strip().upper()]
        amount = money(row.amount)
        if amount > 0:
            create_invoice(db, unit=unit, invoice_type="adhoc", issue_date=data.as_of, due_date=data.as_of,
                           actor_id=ctx.user_id, notify_residents=False,
                           lines=[{"charge_type_id": charge_type(db, "opening_balance").id,
                                   "description": row.note or f"Opening balance as of {data.as_of.isoformat()}",
                                   "quantity": 1, "rate": amount, "tax_rate": 0, "source_type": "opening_balance",
                                   "source_id": unit.id}])
        else:
            p = Payment(number=next_number(db, f"payment:{project.code}", f"PAY-{project.code}"),
                        project_id=unit.project_id, unit_id=unit.id, amount=-amount, method="opening_credit",
                        status="pending", reference="opening balance", notes=row.note, created_by=ctx.user_id,
                        paid_at=utcnow())
            db.add(p)
            db.flush()
            settle_payment(db, p, actor_id=ctx.user_id, issue_receipt=False)
    audit(db, ctx, "billing.opening_balances_imported", "project", data.project_id, project_id=data.project_id,
          changes={"rows": summary["ok"], "as_of": data.as_of})
    return summary


# ===================================================================================================== dues & analytics


def unit_dues(db: Session, ctx: AccessContext, unit_id: uuid.UUID) -> dict[str, Any]:
    unit = db.get(Unit, unit_id)
    if unit is None or not ctx.can("view_dues", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id):
        raise NotFound()
    today = local_today(project_timezone(db, unit.project_id))
    invs = open_invoices(db, unit.id)
    last = db.execute(select(Payment).where(Payment.unit_id == unit.id, Payment.status == "succeeded")
                      .order_by(Payment.paid_at.desc()).limit(1)).scalar_one_or_none()
    outstanding = money(sum((i.outstanding for i in invs), Decimal("0")))
    balance = account_balance(db, unit.id)
    return {
        "unit_id": unit.id, "unit_number": unit.unit_number, "project_id": unit.project_id,
        "balance": balance, "outstanding": outstanding,
        "advance_credit": money(max(Decimal("0"), outstanding - balance)),
        "overdue": money(sum((i.outstanding for i in invs if i.due_date < today), Decimal("0"))),
        "next_due_date": min((i.due_date for i in invs), default=None),
        "open_invoices": [_invoice_out(db, i, today) for i in invs],
        "last_payment": {"amount": last.amount, "paid_at": last.paid_at, "number": last.number} if last else None,
        "can_pay": ctx.can("pay_dues", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id),
    }


def my_dues(db: Session, ctx: AccessContext) -> list[dict[str, Any]]:
    return [unit_dues(db, ctx, uid) for uid in sorted(ctx.unit_ids_for("view_dues"), key=str)]


def collections_summary(db: Session, ctx: AccessContext, *, project_id: uuid.UUID | None, start: date, end: date
                        ) -> dict[str, Any]:
    if project_id:
        ctx.require("view_collections", project_id=project_id, visible_perm="view_dues")
        projects = [project_id]
    else:
        allowed = ctx.project_ids_for("view_collections")
        projects = list(allowed) if allowed is not None else list(db.execute(select(Project.id)).scalars())
        if allowed is not None and not allowed:
            ctx.require_anywhere("view_collections")
    billed = db.execute(select(func.coalesce(func.sum(Invoice.total), 0)).where(
        Invoice.project_id.in_(projects), Invoice.issue_date.between(start, end), Invoice.status != "void")).scalar_one()
    collected = db.execute(select(func.coalesce(func.sum(Payment.amount), 0)).where(
        Payment.project_id.in_(projects), Payment.status == "succeeded", Payment.method != "opening_credit",
        func.date(Payment.paid_at).between(start, end))).scalar_one()
    today = date.today()
    open_rows = db.execute(select(Invoice.unit_id, Invoice.due_date,
                                  Invoice.total - Invoice.amount_paid - Invoice.amount_waived)
                           .where(Invoice.project_id.in_(projects), Invoice.status.in_(OPEN_STATES))).all()
    aging = {"current": Decimal("0"), "1_30": Decimal("0"), "31_60": Decimal("0"), "61_90": Decimal("0"),
             "90_plus": Decimal("0")}
    defaulters: set[uuid.UUID] = set()
    for unit_id, due, out in open_rows:
        days = (today - due).days
        bucket = "current" if days <= 0 else "1_30" if days <= 30 else "31_60" if days <= 60 else \
            "61_90" if days <= 90 else "90_plus"
        aging[bucket] += Decimal(out)
        if days > 0:
            defaulters.add(unit_id)
    outstanding = sum(aging.values(), Decimal("0"))
    billed, collected = money(billed), money(collected)
    return {
        "from": start, "to": end, "billed": billed, "collected": collected,
        "collection_rate": float(round(collected / billed * 100, 1)) if billed else None,
        "outstanding": money(outstanding), "overdue": money(outstanding - aging["current"]),
        "aging": {k: money(v) for k, v in aging.items()}, "units_overdue": len(defaulters),
    }
