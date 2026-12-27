"""Property factoring (Scottish edition): title-deed shares and responsibilities, the Written Statement of Services,
maintenance funds, budgets, quotations, contractor invoices and reviews, buildings insurance, complaints, arrears
steps and the AI decision log.

Every development is a `Project`; blocks or closes are `Tower`s; flats and houses are `Unit`s; contractors are
`Vendor`s.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin

MONEY = Numeric(14, 2)


def _fk(table: str, *, nullable: bool = False, ondelete: str | None = None) -> Any:
    return mapped_column(UUID(as_uuid=True), ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable,
                         index=True)


# ===================================================================================================== title deeds


class CostGroup(IdMixin, TimestampMixin, AuthorMixin, Base):
    """A set of homeowners who share a cost under the title deeds, e.g. "Whole development", "Block 2 roof", "Lift"."""

    __tablename__ = "cost_groups"
    __table_args__ = (UniqueConstraint("project_id", "code"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    tower_id: Mapped[uuid.UUID | None] = _fk("towers", nullable=True)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(160))
    deed_reference: Mapped[str | None] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    shares: Mapped[list[CostShare]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class CostShare(IdMixin, TimestampMixin, Base):
    """One flat's share of a cost group, as a fraction (0.083333 = one twelfth). Shares in a group add up to 1."""

    __tablename__ = "cost_shares"
    __table_args__ = (UniqueConstraint("cost_group_id", "unit_id"), CheckConstraint("share > 0 AND share <= 1", name="share_range"))

    cost_group_id: Mapped[uuid.UUID] = _fk("cost_groups", ondelete="CASCADE")
    unit_id: Mapped[uuid.UUID] = _fk("units")
    share: Mapped[Decimal] = mapped_column(Numeric(9, 6))


class DeedResponsibility(IdMixin, TimestampMixin, AuthorMixin, Base):
    """Who maintains what under the title deeds: communal (shared through a cost group) or the homeowner alone."""

    __tablename__ = "deed_responsibilities"
    __table_args__ = (CheckConstraint("responsibility IN ('communal', 'homeowner')", name="responsibility_kind"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    item: Mapped[str] = mapped_column(String(160))
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)
    responsibility: Mapped[str] = mapped_column(String(12))
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    deed_reference: Mapped[str] = mapped_column(String(160))
    explanation: Mapped[str | None] = mapped_column(Text)


# ======================================================================================= written statement of services


class ServiceStatement(IdMixin, TimestampMixin, AuthorMixin, Base):
    """The Written Statement of Services for a development (Code of Conduct, section 1). Its limits steer what the AI
    may decide alone. Published versions are kept; a new version supersedes the old one."""

    __tablename__ = "service_statements"
    __table_args__ = (UniqueConstraint("project_id", "version"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | published | superseded
    effective_from: Mapped[date] = mapped_column(Date)
    services_text: Mapped[str] = mapped_column(Text, default="")
    management_fee: Mapped[Decimal] = mapped_column(MONEY, default=0)  # per flat, per billing period
    fee_frequency: Mapped[str] = mapped_column(String(12), default="quarterly")
    delegated_authority_limit: Mapped[Decimal] = mapped_column(MONEY, default=500)
    emergency_spend_limit: Mapped[Decimal] = mapped_column(MONEY, default=1000)
    quotes_required_above: Mapped[Decimal] = mapped_column(MONEY, default=1000)
    quotes_required: Mapped[int] = mapped_column(Integer, default=2)
    consultation_required_above: Mapped[Decimal] = mapped_column(MONEY, default=5000)
    emergency_response_hours: Mapped[int] = mapped_column(Integer, default=4)
    urgent_response_days: Mapped[int] = mapped_column(Integer, default=3)
    routine_response_days: Mapped[int] = mapped_column(Integer, default=20)
    complaint_ack_days: Mapped[int] = mapped_column(Integer, default=5)
    complaint_stage1_days: Mapped[int] = mapped_column(Integer, default=20)
    complaint_stage2_days: Mapped[int] = mapped_column(Integer, default=20)
    invoice_tolerance_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=5)
    debt_steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    insurance_summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ============================================================================================================ funds


class MaintenanceFund(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "maintenance_funds"
    __table_args__ = (CheckConstraint("kind IN ('float', 'sinking', 'reserve')", name="fund_kind"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(10))
    balance: Mapped[Decimal] = mapped_column(MONEY, default=0)
    target_balance: Mapped[Decimal | None] = mapped_column(MONEY)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class FundTransaction(IdMixin, Base):
    """Append-only movements of a fund (money in or out), with the balance after each."""

    __tablename__ = "fund_transactions"
    __table_args__ = (CheckConstraint("direction IN ('in', 'out')", name="direction"),
                      CheckConstraint("amount > 0", name="amount_positive"))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    fund_id: Mapped[uuid.UUID] = _fk("maintenance_funds")
    project_id: Mapped[uuid.UUID] = _fk("projects")
    kind: Mapped[str] = mapped_column(String(20))  # contribution | expenditure | interest | adjustment
    direction: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    balance_after: Mapped[Decimal] = mapped_column(MONEY)
    reference_type: Mapped[str | None] = mapped_column(String(40))
    reference_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    description: Mapped[str] = mapped_column(String(300))


class Budget(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "budgets"

    project_id: Mapped[uuid.UUID] = _fk("projects")
    label: Mapped[str] = mapped_column(String(80))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | proposed | approved
    explanation: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    lines: Mapped[list[BudgetLine]] = relationship(lazy="selectin", cascade="all, delete-orphan",
                                                   order_by="BudgetLine.category")


class BudgetLine(IdMixin, TimestampMixin, Base):
    __tablename__ = "budget_lines"
    __table_args__ = (UniqueConstraint("budget_id", "category", "cost_group_id"),)

    budget_id: Mapped[uuid.UUID] = _fk("budgets", ondelete="CASCADE")
    project_id: Mapped[uuid.UUID] = _fk("projects")
    category: Mapped[str] = mapped_column(String(40))
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    explanation: Mapped[str | None] = mapped_column(Text)


# ======================================================================================================= contractors


class QuoteRequest(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "quote_requests"

    number: Mapped[str] = mapped_column(String(30), unique=True)
    project_id: Mapped[uuid.UUID] = _fk("projects")
    tower_id: Mapped[uuid.UUID | None] = _fk("towers", nullable=True)
    service_request_id: Mapped[uuid.UUID | None] = _fk("service_requests", nullable=True)
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    category: Mapped[str] = mapped_column(String(40))  # contractor trade, e.g. roofing
    title: Mapped[str] = mapped_column(String(200))
    scope: Mapped[str] = mapped_column(Text)
    estimated_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    quotes_needed: Mapped[int] = mapped_column(Integer, default=2)
    invited_vendor_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | awarded | consulting | cancelled
    awarded_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    work_order_id: Mapped[uuid.UUID | None] = _fk("work_orders", nullable=True)

    quotes: Mapped[list[Quote]] = relationship(lazy="selectin", order_by="Quote.amount")


class Quote(IdMixin, TimestampMixin, Base):
    __tablename__ = "quotes"
    __table_args__ = (UniqueConstraint("quote_request_id", "vendor_id"),
                      CheckConstraint("amount > 0", name="amount_positive"))

    quote_request_id: Mapped[uuid.UUID] = _fk("quote_requests")
    project_id: Mapped[uuid.UUID] = _fk("projects")
    vendor_id: Mapped[uuid.UUID] = _fk("vendors")
    amount: Mapped[Decimal] = mapped_column(MONEY)  # excluding VAT
    vat: Mapped[Decimal] = mapped_column(MONEY, default=0)
    timescale_days: Mapped[int | None] = mapped_column(Integer)
    valid_until: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(12), default="submitted")  # submitted | accepted | declined


class ContractorInvoice(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "contractor_invoices"
    __table_args__ = (UniqueConstraint("vendor_id", "supplier_reference"),
                      CheckConstraint("total > 0", name="total_positive"))

    project_id: Mapped[uuid.UUID] = _fk("projects")
    vendor_id: Mapped[uuid.UUID] = _fk("vendors")
    work_order_id: Mapped[uuid.UUID | None] = _fk("work_orders", nullable=True)
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    fund_id: Mapped[uuid.UUID | None] = _fk("maintenance_funds", nullable=True)
    supplier_reference: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(300))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    vat: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY)
    received_on: Mapped[date] = mapped_column(Date)
    # received | approved | held | rejected | paid
    status: Mapped[str] = mapped_column(String(12), default="received")
    held_reason: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_reference: Mapped[str | None] = mapped_column(String(80))
    recharged: Mapped[bool] = mapped_column(Boolean, default=False)


class ContractorReview(IdMixin, TimestampMixin, Base):
    __tablename__ = "contractor_reviews"
    __table_args__ = (UniqueConstraint("work_order_id"), CheckConstraint("quality BETWEEN 1 AND 5", name="quality_range"),
                      CheckConstraint("timeliness BETWEEN 1 AND 5", name="timeliness_range"))

    project_id: Mapped[uuid.UUID] = _fk("projects")
    vendor_id: Mapped[uuid.UUID] = _fk("vendors")
    work_order_id: Mapped[uuid.UUID] = _fk("work_orders")
    quality: Mapped[int] = mapped_column(Integer)
    timeliness: Mapped[int] = mapped_column(Integer)
    to_standard: Mapped[bool] = mapped_column(Boolean)
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(10), default="ai")  # ai | manager
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# ========================================================================================================= insurance


class InsurancePolicy(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "insurance_policies"

    project_id: Mapped[uuid.UUID] = _fk("projects")
    cost_group_id: Mapped[uuid.UUID | None] = _fk("cost_groups", nullable=True)
    insurer: Mapped[str] = mapped_column(String(160))
    broker: Mapped[str | None] = mapped_column(String(160))
    policy_number: Mapped[str] = mapped_column(String(80))
    cover: Mapped[str] = mapped_column(String(200), default="Common buildings insurance")
    sum_insured: Mapped[Decimal] = mapped_column(MONEY)
    premium: Mapped[Decimal] = mapped_column(MONEY)
    excess: Mapped[Decimal] = mapped_column(MONEY, default=0)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    valuation_date: Mapped[date | None] = mapped_column(Date)  # last reinstatement valuation
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | renewing | renewed | lapsed
    renewal_notes: Mapped[str | None] = mapped_column(Text)


class InsuranceClaim(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "insurance_claims"

    number: Mapped[str] = mapped_column(String(30), unique=True)
    project_id: Mapped[uuid.UUID] = _fk("projects")
    policy_id: Mapped[uuid.UUID | None] = _fk("insurance_policies", nullable=True)
    unit_id: Mapped[uuid.UUID | None] = _fk("units", nullable=True)
    service_request_id: Mapped[uuid.UUID | None] = _fk("service_requests", nullable=True)
    raised_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    incident_date: Mapped[date] = mapped_column(Date)
    peril: Mapped[str] = mapped_column(String(40))  # escape_of_water | storm | fire | impact | vandalism | other
    description: Mapped[str] = mapped_column(Text)
    estimated_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    excess: Mapped[Decimal | None] = mapped_column(MONEY)
    # reported | notified | loss_adjuster | approved | repairs | settled | declined | withdrawn
    status: Mapped[str] = mapped_column(String(16), default="reported")
    insurer_reference: Mapped[str | None] = mapped_column(String(80))
    loss_adjuster: Mapped[str | None] = mapped_column(String(160))
    settlement_amount: Mapped[Decimal | None] = mapped_column(MONEY)

    events: Mapped[list[ClaimEvent]] = relationship(lazy="selectin", order_by="ClaimEvent.created_at")


class ClaimEvent(IdMixin, Base):
    __tablename__ = "claim_events"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    claim_id: Mapped[uuid.UUID] = _fk("insurance_claims")
    to_status: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# ======================================================================================================== complaints


class Complaint(IdMixin, TimestampMixin, Base):
    """The factor's complaints procedure: stage 1, then stage 2; after stage 2 the homeowner may apply to the
    First-tier Tribunal for Scotland (Housing and Property Chamber)."""

    __tablename__ = "complaints"

    number: Mapped[str] = mapped_column(String(30), unique=True)
    project_id: Mapped[uuid.UUID] = _fk("projects")
    unit_id: Mapped[uuid.UUID | None] = _fk("units", nullable=True)
    raised_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), default="service")  # service | charges | repairs | contractor
    stage: Mapped[int] = mapped_column(Integer, default=1)
    # open | acknowledged | responded | escalated | closed
    status: Mapped[str] = mapped_column(String(14), default="open")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ack_due: Mapped[date | None] = mapped_column(Date)
    response_due: Mapped[date | None] = mapped_column(Date)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response: Mapped[str | None] = mapped_column(Text)
    responded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    events: Mapped[list[ComplaintEvent]] = relationship(lazy="selectin", order_by="ComplaintEvent.created_at")


class ComplaintEvent(IdMixin, Base):
    __tablename__ = "complaint_events"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    complaint_id: Mapped[uuid.UUID] = _fk("complaints")
    to_status: Mapped[str] = mapped_column(String(14))
    stage: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# ========================================================================================================== arrears


class ArrearsAction(IdMixin, TimestampMixin, Base):
    """One step of the debt recovery procedure taken for a flat, so a step is never repeated or skipped."""

    __tablename__ = "arrears_actions"
    __table_args__ = (UniqueConstraint("unit_id", "step", "oldest_due_date"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    unit_id: Mapped[uuid.UUID] = _fk("units")
    step: Mapped[str] = mapped_column(String(30))
    amount_overdue: Mapped[Decimal] = mapped_column(MONEY)
    oldest_due_date: Mapped[date] = mapped_column(Date)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# ======================================================================================================= AI decisions


class AiDecision(IdMixin, TimestampMixin, Base):
    """Every decision an agent takes or proposes, with its reasons, the rules applied and the compliance check."""

    __tablename__ = "ai_decisions"
    __table_args__ = (Index("ix_ai_decisions_subject", "subject_type", "subject_id"),)

    project_id: Mapped[uuid.UUID] = _fk("projects")
    agent_key: Mapped[str] = mapped_column(String(40))
    decision_type: Mapped[str] = mapped_column(String(40), index=True)
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    summary: Mapped[str] = mapped_column(String(300))
    outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    rules: Mapped[list[str]] = mapped_column(JSONB, default=list)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    source: Mapped[str] = mapped_column(String(10))  # model | rules
    model: Mapped[str | None] = mapped_column(String(80))
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    # applied | awaiting_approval | approved | rejected | blocked | overridden | failed
    status: Mapped[str] = mapped_column(String(18), index=True)
    compliance: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    overridden_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    override_note: Mapped[str | None] = mapped_column(Text)
