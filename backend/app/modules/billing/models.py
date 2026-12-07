"""Resident billing foundation: charge rules, cycles, invoices, append-only ledger, payments, receipts, waivers."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin

MONEY = Numeric(14, 2)


class ChargeType(IdMixin, TimestampMixin, Base):
    __tablename__ = "charge_types"

    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(32))
    default_tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ChargeRule(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "charge_rules"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    charge_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("charge_types.id"))
    name: Mapped[str] = mapped_column(String(120))
    basis: Mapped[str] = mapped_column(String(32))  # flat | per_sqft_carpet | per_sqft_super | per_unit_type
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))
    unit_type_rates: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # {unit_type_id: amount}
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    frequency: Mapped[str] = mapped_column(String(16), default="monthly")
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    charge_type: Mapped[ChargeType] = relationship(lazy="joined", innerjoin=True)


class BillingCycle(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "billing_cycles"
    __table_args__ = (UniqueConstraint("project_id", "period_start", "period_end"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    label: Mapped[str] = mapped_column(String(64))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | generated | closed
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Invoice(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        Index("uq_invoice_unit_cycle", "unit_id", "billing_cycle_id", unique=True,
              postgresql_where=text("billing_cycle_id IS NOT NULL")),
        Index("ix_invoices_unit_status", "unit_id", "status"),
    )

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    billing_cycle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_cycles.id"), index=True)
    invoice_type: Mapped[str] = mapped_column(String(16), default="cycle")  # cycle | adhoc
    issue_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    subtotal: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    amount_paid: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    amount_waived: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(16), default="issued")  # issued | partially_paid | paid | void
    late_fee_applied_on: Mapped[date | None] = mapped_column(Date)

    lines: Mapped[list[InvoiceLine]] = relationship(back_populates="invoice", order_by="InvoiceLine.created_at",
                                                    lazy="selectin")

    @property
    def outstanding(self) -> Decimal:
        return self.total - self.amount_paid - self.amount_waived


class InvoiceLine(IdMixin, TimestampMixin, Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (
        Index("uq_invoice_line_cycle_charge", "invoice_id", "charge_type_id", unique=True,
              postgresql_where=text("source_id IS NULL")),
        Index("uq_invoice_line_source", "source_type", "source_id", unique=True,
              postgresql_where=text("source_id IS NOT NULL")),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    charge_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("charge_types.id"))
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("1"))
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(MONEY)
    source_type: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    invoice: Mapped[Invoice] = relationship(back_populates="lines")
    charge_type: Mapped[ChargeType] = relationship(lazy="joined", innerjoin=True)


class PendingCharge(IdMixin, TimestampMixin, Base):
    """Ad-hoc charge waiting to be consolidated into the unit's next cycle invoice (consolidated billing mode)."""

    __tablename__ = "pending_charges"
    __table_args__ = (UniqueConstraint("source_type", "source_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    charge_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("charge_types.id"))
    description: Mapped[str] = mapped_column(String(255))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    source_type: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    invoice_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invoice_lines.id"))


class UnitAccount(Base, TimestampMixin):
    """Running balance per unit, updated in the same transaction as each ledger entry (row lock)."""

    __tablename__ = "unit_accounts"

    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    balance: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))  # positive = resident owes


class LedgerEntry(IdMixin, Base):
    """Append-only. UPDATE/DELETE are rejected by a database trigger."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("entry_type", "reference_type", "reference_id"),
        Index("ix_ledger_unit_created", "unit_id", "created_at"),
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    entry_type: Mapped[str] = mapped_column(String(32))
    debit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    balance_after: Mapped[Decimal] = mapped_column(MONEY)
    reference_type: Mapped[str] = mapped_column(String(64))
    reference_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    description: Mapped[str] = mapped_column(String(255))


class Payment(IdMixin, TimestampMixin, AuthorMixin, Base):
    """Never stores card or bank account numbers — only gateway references."""

    __tablename__ = "payments"

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    method: Mapped[str] = mapped_column(String(32))  # online | cheque | bank_transfer | cash | upi
    status: Mapped[str] = mapped_column(String(16), default="created")  # created | pending | succeeded | failed
    gateway: Mapped[str | None] = mapped_column(String(32))
    gateway_order_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    gateway_payment_id: Mapped[str | None] = mapped_column(String(100))
    reference: Mapped[str | None] = mapped_column(String(100))
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("attachments.id"))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    payer_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)


class PaymentAllocation(IdMixin, TimestampMixin, Base):
    __tablename__ = "payment_allocations"

    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payments.id"), index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)


class PaymentGatewayEvent(IdMixin, TimestampMixin, Base):
    __tablename__ = "payment_gateway_events"
    __table_args__ = (UniqueConstraint("provider", "event_id"),)

    provider: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    signature_valid: Mapped[bool] = mapped_column(Boolean)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("payments.id"))
    outcome: Mapped[str | None] = mapped_column(String(64))


class Receipt(IdMixin, TimestampMixin, Base):
    __tablename__ = "receipts"

    number: Mapped[str] = mapped_column(String(32), unique=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payments.id"), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Waiver(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "waivers"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invoices.id"))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="waiver")  # waiver | credit_adjustment | debit_adjustment
    status: Mapped[str] = mapped_column(String(16), default="pending_approval")  # pending_approval|approved|rejected
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("action_approvals.id"))
    ledger_entry_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ledger_entries.id"))
