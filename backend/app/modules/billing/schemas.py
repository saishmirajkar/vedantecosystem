"""Billing API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ChargeTypeIn(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(min_length=2, max_length=100)
    category: str = Field("other", max_length=32)
    default_tax_rate: Decimal = Field(Decimal("0"), ge=0, le=50)


class ChargeTypeOut(ORM):
    id: uuid.UUID
    code: str
    name: str
    category: str
    default_tax_rate: Decimal
    is_active: bool


class ChargeRuleIn(BaseModel):
    project_id: uuid.UUID
    charge_type_code: str
    name: str = Field(min_length=2, max_length=120)
    basis: Literal["flat", "per_sqft_carpet", "per_sqft_super", "per_unit_type"]
    rate: Decimal = Field(Decimal("0"), ge=0)
    unit_type_rates: dict[str, Decimal] = {}
    tax_rate: Decimal | None = Field(None, ge=0, le=50)
    frequency: Literal["monthly", "quarterly", "annual"] = "monthly"
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.basis == "per_unit_type" and not self.unit_type_rates:
            raise ValueError("unit_type_rates is required for per_unit_type rules")
        if self.basis != "per_unit_type" and self.rate <= 0:
            raise ValueError("rate must be positive")
        return self


class ChargeRuleUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    effective_to: date | None = None
    is_active: bool | None = None


class ChargeRuleOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    charge_type_id: uuid.UUID
    charge_type_code: str | None = None
    name: str
    basis: str
    rate: Decimal
    unit_type_rates: dict
    tax_rate: Decimal | None
    frequency: str
    effective_from: date
    effective_to: date | None
    is_active: bool


class CycleIn(BaseModel):
    project_id: uuid.UUID
    period_start: date
    period_end: date
    label: str | None = Field(None, max_length=64)
    due_date: date | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.period_end < self.period_start:
            raise ValueError("period_end must be on or after period_start")
        if self.due_date and self.due_date < self.period_start:
            raise ValueError("due_date cannot be before the period starts")
        return self


class CycleOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    label: str
    period_start: date
    period_end: date
    due_date: date
    status: str
    generated_at: datetime | None


class InvoiceLineOut(ORM):
    id: uuid.UUID
    description: str
    quantity: Decimal
    rate: Decimal
    amount: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    total: Decimal
    source_type: str | None
    source_id: uuid.UUID | None


class InvoiceOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    unit_id: uuid.UUID
    unit_number: str | None = None
    billing_cycle_id: uuid.UUID | None
    invoice_type: str
    issue_date: date
    due_date: date
    subtotal: Decimal
    tax_amount: Decimal
    total: Decimal
    amount_paid: Decimal
    amount_waived: Decimal
    outstanding: Decimal
    status: str
    is_overdue: bool = False
    lines: list[InvoiceLineOut] = []


class LedgerEntryOut(ORM):
    id: uuid.UUID
    created_at: datetime
    entry_type: str
    debit: Decimal
    credit: Decimal
    balance_after: Decimal
    reference_type: str
    reference_id: uuid.UUID
    description: str


class PaymentLinkIn(BaseModel):
    unit_id: uuid.UUID
    amount: Decimal | None = Field(None, gt=0)


class PaymentLinkOut(BaseModel):
    payment_id: uuid.UUID
    number: str
    amount: Decimal
    order_id: str
    checkout_url: str
    sandbox: bool = True


class OfflinePaymentIn(BaseModel):
    unit_id: uuid.UUID
    amount: Decimal = Field(gt=0)
    method: Literal["cheque", "bank_transfer", "cash", "upi"]
    reference: str | None = Field(None, max_length=100, description="Cheque number / UTR — never a bank account no.")
    paid_on: date | None = None
    attachment_id: uuid.UUID | None = None
    notes: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _ref(self):
        if self.method in ("cheque", "bank_transfer", "upi") and not self.reference:
            raise ValueError("reference is required for cheque, bank transfer and UPI payments")
        return self


class PaymentReverseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


class AllocationOut(BaseModel):
    invoice_id: uuid.UUID
    invoice_number: str
    amount: Decimal


class PaymentOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    unit_id: uuid.UUID
    amount: Decimal
    method: str
    status: str
    gateway: str | None
    gateway_order_id: str | None
    reference: str | None
    paid_at: datetime | None
    failure_reason: str | None
    created_at: datetime
    receipt_id: uuid.UUID | None = None
    allocations: list[AllocationOut] = []


class MockCompleteIn(BaseModel):
    outcome: Literal["success", "failure"] = "success"


class ReceiptOut(BaseModel):
    id: uuid.UUID
    number: str
    issued_at: datetime
    amount: Decimal
    unit_number: str
    project_name: str
    payment: PaymentOut
    company_name: str


class WaiverIn(BaseModel):
    unit_id: uuid.UUID
    kind: Literal["waiver", "debit_adjustment"] = "waiver"
    invoice_id: uuid.UUID | None = None
    amount: Decimal = Field(gt=0)
    reason: str = Field(min_length=5, max_length=1000)

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "waiver" and not self.invoice_id:
            raise ValueError("A waiver must reference an invoice")
        return self


class WaiverOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    unit_id: uuid.UUID
    invoice_id: uuid.UUID | None
    amount: Decimal
    reason: str
    kind: str
    status: str
    requested_by: uuid.UUID | None
    approval_id: uuid.UUID | None
    created_at: datetime


class OpeningBalanceRow(BaseModel):
    unit_number: str
    amount: Decimal = Field(description="Positive = resident owes; negative = advance/credit")
    note: str | None = Field(None, max_length=255)


class OpeningBalancesIn(BaseModel):
    project_id: uuid.UUID
    as_of: date
    rows: list[OpeningBalanceRow] = Field(min_length=1, max_length=5000)
    dry_run: bool = True


class LateFeeRunIn(BaseModel):
    project_id: uuid.UUID
    as_of: date | None = None
