"""Property management: service requests, work orders, SLA, DLP defects, assets, PM, AMC, inspections, meters."""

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
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin


class TicketCategory(IdMixin, TimestampMixin, Base):
    __tablename__ = "ticket_categories"

    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ticket_categories.id"))
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    default_priority: Mapped[str] = mapped_column(String(16), default="medium")
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class SlaPolicy(IdMixin, TimestampMixin, Base):
    __tablename__ = "sla_policies"

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    category_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ticket_categories.id"))
    priority: Mapped[str] = mapped_column(String(16))  # low | medium | high | urgent
    response_minutes: Mapped[int] = mapped_column(Integer)
    resolution_minutes: Mapped[int] = mapped_column(Integer)
    business_hours_only: Mapped[bool] = mapped_column(Boolean, default=True)


class ServiceRequest(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "service_requests"
    __table_args__ = (Index("ix_sr_project_status", "project_id", "status"),)

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    common_area_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("common_areas.id"))
    raised_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ticket_categories.id"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    resident_urgency: Mapped[str] = mapped_column(String(16), default="normal")  # low | normal | urgent
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    priority_source: Mapped[str] = mapped_column(String(16), default="rule")  # rule | manual
    status: Mapped[str] = mapped_column(String(24), default="open")
    preferred_slot_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    preferred_slot_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_dlp_defect: Mapped[bool] = mapped_column(Boolean, default=False)
    response_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_breached: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution_breached: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    rating: Mapped[int | None] = mapped_column(Integer)
    rating_comment: Mapped[str | None] = mapped_column(Text)
    reopen_count: Mapped[int] = mapped_column(Integer, default=0)
    on_hold_reason: Mapped[str | None] = mapped_column(String(255))
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    photo_attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)

    category: Mapped[TicketCategory] = relationship(lazy="joined", innerjoin=True)


class ServiceRequestEvent(IdMixin, Base):
    __tablename__ = "service_request_events"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("clock_timestamp()"))
    service_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_requests.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    note: Mapped[str | None] = mapped_column(Text)


class ServiceRequestComment(IdMixin, TimestampMixin, Base):
    __tablename__ = "service_request_comments"

    service_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_requests.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False)
    attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)


class AssetCategory(IdMixin, TimestampMixin, Base):
    __tablename__ = "asset_categories"

    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))


class AmcContract(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "amc_contracts"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    vendor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("vendors.id"))
    title: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    contract_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    visit_frequency: Mapped[str] = mapped_column(String(32), default="monthly")
    renewal_reminder_days: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | expired | renewed | cancelled
    reminder_sent_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)


class Asset(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("project_id", "code"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    common_area_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("common_areas.id"))
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("asset_categories.id"))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    make: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    serial_number: Mapped[str | None] = mapped_column(String(100))
    install_date: Mapped[date | None] = mapped_column(Date)
    warranty_end: Mapped[date | None] = mapped_column(Date)
    amc_contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("amc_contracts.id"))
    criticality: Mapped[str] = mapped_column(String(16), default="medium")  # low | medium | high | critical
    status: Mapped[str] = mapped_column(String(24), default="operational")  # operational | under_maintenance | down

    category: Mapped[AssetCategory] = relationship(lazy="joined", innerjoin=True)


class AssetDowntimeLog(IdMixin, TimestampMixin, Base):
    __tablename__ = "asset_downtime_logs"

    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class PmSchedule(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "pm_schedules"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    frequency: Mapped[str] = mapped_column(String(16))  # daily | weekly | monthly | quarterly | yearly | custom
    interval_days: Mapped[int | None] = mapped_column(Integer)
    checklist: Mapped[list[str]] = mapped_column(JSONB, default=list)
    next_due_date: Mapped[date] = mapped_column(Date)
    default_assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    default_vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"))
    lead_days: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class WorkOrder(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "work_orders"
    __table_args__ = (
        UniqueConstraint("pm_schedule_id", "pm_due_date"),
        Index("ix_wo_project_status", "project_id", "status"),
    )

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    service_request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("service_requests.id"), index=True)
    pm_schedule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pm_schedules.id"))
    pm_due_date: Mapped[date | None] = mapped_column(Date)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("assets.id"), index=True)
    inspection_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source: Mapped[str] = mapped_column(String(16), default="manual")  # request | pm | inspection | manual
    title: Mapped[str] = mapped_column(String(200))
    scope: Mapped[str | None] = mapped_column(Text)
    checklist: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="open")
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    estimated_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    materials: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    time_spent_minutes: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("action_approvals.id"))
    approval_level: Mapped[str | None] = mapped_column(String(16))  # manager | owner
    visit_otp_hash: Mapped[str | None] = mapped_column(String(128))
    visit_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completion_notes: Mapped[str | None] = mapped_column(Text)
    before_photo_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    after_photo_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    signature_attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkOrderEvent(IdMixin, Base):
    __tablename__ = "work_order_events"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("clock_timestamp()"))
    work_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("work_orders.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    note: Mapped[str | None] = mapped_column(Text)


class Inspection(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "inspections"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    common_area_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("common_areas.id"))
    move_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("move_events.id"))
    inspection_type: Mapped[str] = mapped_column(String(24))  # move_in | move_out | fire_safety | housekeeping | custom
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | in_progress | completed
    scheduled_date: Mapped[date] = mapped_column(Date)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inspector_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    summary: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list[InspectionItem]] = relationship(order_by="InspectionItem.created_at", lazy="selectin")


class InspectionItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "inspection_items"

    inspection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inspections.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    item: Mapped[str] = mapped_column(String(200))
    result: Mapped[str] = mapped_column(String(8), default="ok")  # ok | issue | na
    notes: Mapped[str | None] = mapped_column(Text)
    photo_attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("work_orders.id"))


class MeterReading(IdMixin, TimestampMixin, Base):
    __tablename__ = "meter_readings"
    __table_args__ = (Index("ix_meter_ref_time", "project_id", "meter_type", "meter_ref", "reading_at"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("assets.id"))
    meter_type: Mapped[str] = mapped_column(String(16))  # water | electricity | dg_hours | gas
    meter_ref: Mapped[str] = mapped_column(String(64))
    reading_value: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    reading_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumption: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    is_anomaly: Mapped[bool] = mapped_column(Boolean, default=False)
    anomaly_reason: Mapped[str | None] = mapped_column(String(255))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class DefectRecord(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "defect_records"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    service_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_requests.id"), unique=True)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ticket_categories.id"))
    contractor_vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"))
    root_cause: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | in_progress | resolved | rejected
    resolution: Mapped[str | None] = mapped_column(Text)
    is_repeat: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
