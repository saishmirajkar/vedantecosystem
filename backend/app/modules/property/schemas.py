"""Property management API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Priority = Literal["low", "medium", "high", "urgent"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ categories & SLA
class TicketCategoryIn(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(min_length=2, max_length=100)
    default_priority: Priority = "medium"
    keywords: list[str] = []
    parent_id: uuid.UUID | None = None


class TicketCategoryOut(ORM):
    id: uuid.UUID
    code: str
    name: str
    default_priority: str
    keywords: list[str]
    parent_id: uuid.UUID | None
    is_active: bool


class SlaPolicyIn(BaseModel):
    project_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    priority: Priority
    response_minutes: int = Field(ge=5, le=60 * 24 * 30)
    resolution_minutes: int = Field(ge=15, le=60 * 24 * 90)
    business_hours_only: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.resolution_minutes < self.response_minutes:
            raise ValueError("resolution_minutes must be at least response_minutes")
        return self


class SlaPolicyOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID | None
    category_id: uuid.UUID | None
    priority: str
    response_minutes: int
    resolution_minutes: int
    business_hours_only: bool


# ------------------------------------------------------------------ service requests
class ServiceRequestIn(BaseModel):
    project_id: uuid.UUID | None = None  # required for common-area tickets
    unit_id: uuid.UUID | None = None
    common_area_id: uuid.UUID | None = None
    category_code: str | None = None  # suggested from text when omitted
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=5000)
    resident_urgency: Literal["low", "normal", "urgent"] = "normal"
    preferred_slot_start: datetime | None = None
    preferred_slot_end: datetime | None = None
    photo_attachment_ids: list[uuid.UUID] = Field(default=[], max_length=10)

    @model_validator(mode="after")
    def _check(self):
        if not self.unit_id and not (self.project_id and self.common_area_id):
            raise ValueError("Give a unit_id, or a project_id with a common_area_id")
        if self.preferred_slot_start and self.preferred_slot_end and \
                self.preferred_slot_end <= self.preferred_slot_start:
            raise ValueError("preferred_slot_end must be after preferred_slot_start")
        return self


class ServiceRequestUpdate(BaseModel):
    priority: Priority | None = None
    category_code: str | None = None
    is_dlp_defect: bool | None = None


class TransitionIn(BaseModel):
    action: Literal["acknowledge", "schedule", "hold", "resume", "resolve", "cancel", "reopen"]
    note: str | None = Field(None, max_length=2000)
    scheduled_at: datetime | None = None


class ConfirmResolutionIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(None, max_length=2000)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    is_internal: bool = False
    attachment_ids: list[uuid.UUID] = Field(default=[], max_length=10)


class CommentOut(ORM):
    id: uuid.UUID
    author_id: uuid.UUID | None
    author_name: str | None = None
    body: str
    is_internal: bool
    attachment_ids: list[uuid.UUID]
    created_at: datetime


class EventOut(ORM):
    id: uuid.UUID
    created_at: datetime
    from_status: str | None
    to_status: str
    actor_id: uuid.UUID | None
    note: str | None


class ServiceRequestOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    unit_number: str | None = None
    common_area_id: uuid.UUID | None
    raised_by: uuid.UUID | None
    category_id: uuid.UUID
    category_code: str | None = None
    category_name: str | None = None
    title: str
    description: str
    resident_urgency: str
    priority: str
    priority_source: str
    status: str
    preferred_slot_start: datetime | None
    preferred_slot_end: datetime | None
    scheduled_at: datetime | None
    is_dlp_defect: bool
    response_due_at: datetime | None
    resolution_due_at: datetime | None
    responded_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    response_breached: bool
    resolution_breached: bool
    escalation_level: int
    rating: int | None
    rating_comment: str | None
    reopen_count: int
    on_hold_reason: str | None
    cancel_reason: str | None
    photo_attachment_ids: list[uuid.UUID]
    created_at: datetime


# ------------------------------------------------------------------ work orders
class WorkOrderIn(BaseModel):
    project_id: uuid.UUID | None = None
    service_request_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    scope: str | None = Field(None, max_length=5000)
    checklist: list[str] = Field(default=[], max_length=50)
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    estimated_cost: Decimal = Field(Decimal("0"), ge=0)
    assignee_user_id: uuid.UUID | None = None
    vendor_id: uuid.UUID | None = None
    scheduled_start: datetime | None = None

    @model_validator(mode="after")
    def _check(self):
        if not self.service_request_id and not self.project_id:
            raise ValueError("project_id is required for work orders not linked to a request")
        return self


class WorkOrderUpdate(BaseModel):
    title: str | None = Field(None, min_length=3, max_length=200)
    scope: str | None = Field(None, max_length=5000)
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    estimated_cost: Decimal | None = Field(None, ge=0)
    scheduled_start: datetime | None = None


class AssignIn(BaseModel):
    assignee_user_id: uuid.UUID | None = None
    vendor_id: uuid.UUID | None = None
    scheduled_start: datetime | None = None

    @model_validator(mode="after")
    def _check(self):
        if not self.assignee_user_id and not self.vendor_id:
            raise ValueError("Give an assignee_user_id or a vendor_id")
        return self


class StartIn(BaseModel):
    visit_otp: str | None = Field(None, max_length=8)
    before_photo_ids: list[uuid.UUID] = Field(default=[], max_length=10)


class CompleteIn(BaseModel):
    completion_notes: str = Field(min_length=3, max_length=5000)
    actual_cost: Decimal | None = Field(None, ge=0)
    materials: list[dict[str, Any]] = Field(default=[], max_length=50)
    after_photo_ids: list[uuid.UUID] = Field(default=[], max_length=10)
    checklist_results: list[dict[str, Any]] = Field(default=[], max_length=50)
    signature_attachment_id: uuid.UUID | None = None


class NoteIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


class WorkOrderOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    unit_number: str | None = None
    service_request_id: uuid.UUID | None
    service_request_number: str | None = None
    pm_schedule_id: uuid.UUID | None
    pm_due_date: date | None
    asset_id: uuid.UUID | None
    asset_name: str | None = None
    source: str
    title: str
    scope: str | None
    checklist: list[dict[str, Any]]
    assignee_user_id: uuid.UUID | None
    assignee_name: str | None = None
    vendor_id: uuid.UUID | None
    vendor_name: str | None = None
    vendor_in_house: bool = False
    vendor_individual: bool = False
    status: str
    priority: str
    estimated_cost: Decimal
    actual_cost: Decimal | None
    materials: list[dict[str, Any]]
    time_spent_minutes: int
    scheduled_start: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    closed_at: datetime | None
    approval_id: uuid.UUID | None
    approval_level: str | None
    visit_confirmed_at: datetime | None
    completion_notes: str | None
    before_photo_ids: list[uuid.UUID]
    after_photo_ids: list[uuid.UUID]
    created_at: datetime


# ------------------------------------------------------------------ assets, PM, AMC
class AssetCategoryIn(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(min_length=2, max_length=100)


class AssetCategoryOut(ORM):
    id: uuid.UUID
    code: str
    name: str


class AssetIn(BaseModel):
    project_id: uuid.UUID
    tower_id: uuid.UUID | None = None
    common_area_id: uuid.UUID | None = None
    category_code: str
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=2, max_length=200)
    make: str | None = None
    model: str | None = None
    serial_number: str | None = None
    install_date: date | None = None
    warranty_end: date | None = None
    amc_contract_id: uuid.UUID | None = None
    criticality: Literal["low", "medium", "high", "critical"] = "medium"


class AssetUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=200)
    make: str | None = None
    model: str | None = None
    serial_number: str | None = None
    warranty_end: date | None = None
    amc_contract_id: uuid.UUID | None = None
    criticality: Literal["low", "medium", "high", "critical"] | None = None


class AssetOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    common_area_id: uuid.UUID | None
    category_id: uuid.UUID
    category_code: str | None = None
    code: str
    name: str
    make: str | None
    model: str | None
    serial_number: str | None
    install_date: date | None
    warranty_end: date | None
    amc_contract_id: uuid.UUID | None
    criticality: str
    status: str


class DowntimeIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    work_order_id: uuid.UUID | None = None
    started_at: datetime | None = None


class DowntimeOut(ORM):
    id: uuid.UUID
    asset_id: uuid.UUID
    started_at: datetime
    ended_at: datetime | None
    reason: str
    work_order_id: uuid.UUID | None


class PmScheduleIn(BaseModel):
    asset_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    frequency: Literal["daily", "weekly", "monthly", "quarterly", "yearly", "custom"]
    interval_days: int | None = Field(None, ge=1, le=3650)
    checklist: list[str] = Field(default=[], max_length=50)
    next_due_date: date
    default_assignee_id: uuid.UUID | None = None
    default_vendor_id: uuid.UUID | None = None
    lead_days: int = Field(0, ge=0, le=30)

    @model_validator(mode="after")
    def _check(self):
        if self.frequency == "custom" and not self.interval_days:
            raise ValueError("interval_days is required for custom frequency")
        return self


class PmScheduleUpdate(BaseModel):
    title: str | None = None
    checklist: list[str] | None = None
    next_due_date: date | None = None
    default_assignee_id: uuid.UUID | None = None
    default_vendor_id: uuid.UUID | None = None
    lead_days: int | None = Field(None, ge=0, le=30)
    is_active: bool | None = None


class PmScheduleOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    asset_id: uuid.UUID
    title: str
    frequency: str
    interval_days: int | None
    checklist: list[str]
    next_due_date: date
    default_assignee_id: uuid.UUID | None
    default_vendor_id: uuid.UUID | None
    lead_days: int
    is_active: bool


class AmcIn(BaseModel):
    project_id: uuid.UUID
    vendor_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    start_date: date
    end_date: date
    contract_value: Decimal = Field(Decimal("0"), ge=0)
    visit_frequency: str = "monthly"
    renewal_reminder_days: int = Field(30, ge=1, le=365)
    notes: str | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self


class AmcOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    vendor_id: uuid.UUID
    title: str
    start_date: date
    end_date: date
    contract_value: Decimal
    visit_frequency: str
    renewal_reminder_days: int
    status: str
    notes: str | None


# ------------------------------------------------------------------ inspections, meters, defects
class InspectionIn(BaseModel):
    project_id: uuid.UUID
    tower_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    common_area_id: uuid.UUID | None = None
    move_event_id: uuid.UUID | None = None
    inspection_type: Literal["move_in", "move_out", "fire_safety", "housekeeping", "custom"]
    title: str = Field(min_length=3, max_length=200)
    scheduled_date: date
    inspector_id: uuid.UUID | None = None
    checklist: list[str] = Field(default=[], max_length=100)


class InspectionItemIn(BaseModel):
    item: str = Field(min_length=1, max_length=200)
    result: Literal["ok", "issue", "na"] = "ok"
    notes: str | None = Field(None, max_length=2000)
    photo_attachment_id: uuid.UUID | None = None
    create_work_order: bool = False


class InspectionItemOut(ORM):
    id: uuid.UUID
    item: str
    result: str
    notes: str | None
    photo_attachment_id: uuid.UUID | None
    work_order_id: uuid.UUID | None


class InspectionOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    common_area_id: uuid.UUID | None
    move_event_id: uuid.UUID | None
    inspection_type: str
    title: str
    status: str
    scheduled_date: date
    completed_at: datetime | None
    inspector_id: uuid.UUID | None
    summary: str | None
    items: list[InspectionItemOut] = []


class InspectionCompleteIn(BaseModel):
    summary: str | None = Field(None, max_length=5000)


class MeterReadingIn(BaseModel):
    project_id: uuid.UUID
    unit_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    meter_type: Literal["water", "electricity", "dg_hours", "gas"]
    meter_ref: str = Field(min_length=1, max_length=64)
    reading_value: Decimal = Field(ge=0)
    reading_at: datetime | None = None


class MeterReadingOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    unit_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    meter_type: str
    meter_ref: str
    reading_value: Decimal
    reading_at: datetime
    consumption: Decimal | None
    is_anomaly: bool
    anomaly_reason: str | None


class DefectUpdate(BaseModel):
    contractor_vendor_id: uuid.UUID | None = None
    root_cause: str | None = Field(None, max_length=5000)
    status: Literal["open", "in_progress", "resolved", "rejected"] | None = None
    resolution: str | None = Field(None, max_length=5000)


class DefectOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    service_request_id: uuid.UUID
    category_id: uuid.UUID
    contractor_vendor_id: uuid.UUID | None
    root_cause: str | None
    status: str
    resolution: str | None
    is_repeat: bool
    resolved_at: datetime | None
    created_at: datetime
