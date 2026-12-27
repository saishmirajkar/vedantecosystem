from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ShareIn(BaseModel):
    unit_id: uuid.UUID
    share: Decimal = Field(gt=0, le=1)


class CostGroupIn(BaseModel):
    project_id: uuid.UUID
    tower_id: uuid.UUID | None = None
    code: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=160)
    deed_reference: str | None = Field(None, max_length=160)
    description: str | None = None
    shares: list[ShareIn] = []


class SharesIn(BaseModel):
    shares: list[ShareIn] = Field(min_length=1)


class ResponsibilityIn(BaseModel):
    project_id: uuid.UUID
    item: str = Field(min_length=2, max_length=160)
    keywords: list[str] = []
    responsibility: Literal["communal", "homeowner"]
    cost_group_id: uuid.UUID | None = None
    deed_reference: str = Field(min_length=2, max_length=160)
    explanation: str | None = None


class DebtStepIn(BaseModel):
    step: str = Field(pattern=r"^[a-z_]+$")
    days_overdue: int = Field(ge=1, le=730)
    label: str = Field(min_length=2, max_length=120)
    needs_person: bool = False


class StatementIn(BaseModel):
    project_id: uuid.UUID
    effective_from: date
    services_text: str = ""
    management_fee: Decimal = Field(Decimal("0"), ge=0)
    fee_frequency: Literal["monthly", "quarterly", "annual"] = "quarterly"
    delegated_authority_limit: Decimal = Field(ge=0)
    emergency_spend_limit: Decimal = Field(ge=0)
    quotes_required_above: Decimal = Field(ge=0)
    quotes_required: int = Field(2, ge=1, le=5)
    consultation_required_above: Decimal = Field(ge=0)
    emergency_response_hours: int = Field(4, ge=1, le=72)
    urgent_response_days: int = Field(3, ge=1, le=30)
    routine_response_days: int = Field(20, ge=1, le=90)
    complaint_ack_days: int = Field(5, ge=1, le=20)
    complaint_stage1_days: int = Field(20, ge=1, le=60)
    complaint_stage2_days: int = Field(20, ge=1, le=60)
    invoice_tolerance_percent: Decimal = Field(Decimal("5"), ge=0, le=25)
    debt_steps: list[DebtStepIn] = []
    insurance_summary: str | None = None


class FundIn(BaseModel):
    project_id: uuid.UUID
    cost_group_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=160)
    kind: Literal["float", "sinking", "reserve"]
    target_balance: Decimal | None = Field(None, ge=0)


class FundMovementIn(BaseModel):
    kind: Literal["contribution", "expenditure", "interest", "adjustment"]
    direction: Literal["in", "out"]
    amount: Decimal = Field(gt=0)
    description: str = Field(min_length=3, max_length=300)


class BudgetLineIn(BaseModel):
    category: str = Field(min_length=2, max_length=40)
    cost_group_id: uuid.UUID | None = None
    amount: Decimal = Field(ge=0)
    explanation: str | None = None


class BudgetIn(BaseModel):
    project_id: uuid.UUID
    label: str = Field(min_length=2, max_length=80)
    period_start: date
    period_end: date
    explanation: str | None = None
    lines: list[BudgetLineIn] = Field(min_length=1)


class BudgetStatusIn(BaseModel):
    status: Literal["draft", "proposed", "approved"]


class QuoteRequestIn(BaseModel):
    project_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    scope: str = Field(min_length=5)
    category: str = Field(min_length=2, max_length=40)
    quotes_needed: int = Field(2, ge=1, le=5)
    vendor_ids: list[uuid.UUID] = Field(min_length=1)
    due_date: date
    cost_group_id: uuid.UUID | None = None
    estimated_cost: Decimal | None = Field(None, ge=0)


class QuoteIn(BaseModel):
    amount: Decimal = Field(gt=0)
    vat: Decimal = Field(Decimal("0"), ge=0)
    timescale_days: int | None = Field(None, ge=1, le=365)
    valid_until: date | None = None
    notes: str | None = None


class AwardIn(BaseModel):
    quote_id: uuid.UUID
    note: str | None = None


class InvoiceIn(BaseModel):
    work_order_id: uuid.UUID
    supplier_reference: str = Field(min_length=1, max_length=60)
    description: str | None = Field(None, max_length=300)
    amount: Decimal = Field(gt=0)
    vat: Decimal = Field(Decimal("0"), ge=0)


class PayIn(BaseModel):
    reference: str = Field(min_length=2, max_length=80)


class PolicyIn(BaseModel):
    project_id: uuid.UUID
    cost_group_id: uuid.UUID | None = None
    insurer: str = Field(min_length=2, max_length=160)
    broker: str | None = None
    policy_number: str = Field(min_length=2, max_length=80)
    cover: str = "Common buildings insurance"
    sum_insured: Decimal = Field(gt=0)
    premium: Decimal = Field(ge=0)
    excess: Decimal = Field(Decimal("0"), ge=0)
    start_date: date
    end_date: date
    valuation_date: date | None = None


class RenewIn(BaseModel):
    insurer: str = Field(min_length=2, max_length=160)
    broker: str | None = None
    policy_number: str = Field(min_length=2, max_length=80)
    sum_insured: Decimal = Field(gt=0)
    premium: Decimal = Field(ge=0)
    excess: Decimal = Field(Decimal("0"), ge=0)
    end_date: date
    valuation_date: date | None = None


PERIL = Literal["escape_of_water", "storm", "fire", "impact", "vandalism", "subsidence", "other"]


class ClaimIn(BaseModel):
    project_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    peril: PERIL
    description: str = Field(min_length=10)
    incident_date: date

    @model_validator(mode="after")
    def _where(self) -> ClaimIn:
        if not (self.project_id or self.unit_id):
            raise ValueError("Give the development or the flat")
        return self


class ClaimMoveIn(BaseModel):
    status: Literal["notified", "loss_adjuster", "approved", "repairs", "settled", "declined", "withdrawn"]
    note: str | None = None
    insurer_reference: str | None = None
    loss_adjuster: str | None = None
    settlement_amount: Decimal | None = Field(None, ge=0)


class ComplaintIn(BaseModel):
    project_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10)
    category: Literal["service", "charges", "repairs", "contractor", "communication"] = "service"

    @model_validator(mode="after")
    def _where(self) -> ComplaintIn:
        if not (self.project_id or self.unit_id):
            raise ValueError("Give the development or the flat")
        return self


class RespondIn(BaseModel):
    response: str = Field(min_length=20)


class EscalateIn(BaseModel):
    reason: str = Field(min_length=10)


class OverrideIn(BaseModel):
    note: str = Field(min_length=5)
