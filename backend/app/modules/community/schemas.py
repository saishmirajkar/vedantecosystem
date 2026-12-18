"""Community management API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Audience(BaseModel):
    scope: Literal["all", "towers", "owners", "tenants"] = "all"
    tower_ids: list[uuid.UUID] = []

    @model_validator(mode="after")
    def _check(self):
        if self.scope == "towers" and not self.tower_ids:
            raise ValueError("tower_ids is required for a towers audience")
        return self


# ------------------------------------------------------------------ amenities
class AmenityIn(BaseModel):
    project_id: uuid.UUID
    tower_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=120)
    amenity_type: str = Field(min_length=2, max_length=32)
    description: str | None = None
    booking_mode: Literal["exclusive", "shared"] = "exclusive"
    capacity: int = Field(1, ge=1, le=1000)
    slot_minutes: int = Field(60, ge=15, le=720)
    open_time: time = time(6, 0)
    close_time: time = time(22, 0)
    advance_days: int = Field(14, ge=0, le=180)
    max_bookings_per_unit: int | None = Field(None, ge=1, le=100)
    limit_period: Literal["day", "week", "month"] = "week"
    fee: Decimal = Field(Decimal("0"), ge=0)
    deposit: Decimal = Field(Decimal("0"), ge=0)
    cancellation_hours: int = Field(24, ge=0, le=720)
    requires_approval: bool = False
    guests_allowed: bool = True
    blackout_dates: list[date] = []

    @model_validator(mode="after")
    def _check(self):
        if self.close_time <= self.open_time:
            raise ValueError("close_time must be after open_time")
        return self


class AmenityUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    capacity: int | None = Field(None, ge=1, le=1000)
    open_time: time | None = None
    close_time: time | None = None
    advance_days: int | None = Field(None, ge=0, le=180)
    max_bookings_per_unit: int | None = Field(None, ge=1, le=100)
    limit_period: Literal["day", "week", "month"] | None = None
    fee: Decimal | None = Field(None, ge=0)
    deposit: Decimal | None = Field(None, ge=0)
    cancellation_hours: int | None = Field(None, ge=0, le=720)
    requires_approval: bool | None = None
    guests_allowed: bool | None = None
    blackout_dates: list[date] | None = None
    is_active: bool | None = None


class AmenityOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    name: str
    amenity_type: str
    description: str | None
    booking_mode: str
    capacity: int
    slot_minutes: int
    open_time: time
    close_time: time
    advance_days: int
    max_bookings_per_unit: int | None
    limit_period: str
    fee: Decimal
    deposit: Decimal
    cancellation_hours: int
    requires_approval: bool
    guests_allowed: bool
    blackout_dates: list[date]
    is_active: bool


class BookingIn(BaseModel):
    amenity_id: uuid.UUID
    unit_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    participants: int = Field(1, ge=1, le=500)
    guests: int = Field(0, ge=0, le=100)
    notes: str | None = Field(None, max_length=500)
    expected_fee: Decimal | None = Field(None, description="Fee shown to the user; must match when a fee applies")

    @model_validator(mode="after")
    def _check(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Times must include a timezone offset")
        return self


class BookingCancelIn(BaseModel):
    reason: str | None = Field(None, max_length=255)


class BookingOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    amenity_id: uuid.UUID
    amenity_name: str | None = None
    unit_id: uuid.UUID
    unit_number: str | None = None
    booked_by: uuid.UUID | None
    starts_at: datetime
    ends_at: datetime
    participants: int
    guests: int
    fee: Decimal
    deposit: Decimal
    status: str
    approval_id: uuid.UUID | None
    cancel_reason: str | None
    notes: str | None
    checked_in_at: datetime | None
    created_at: datetime


# ------------------------------------------------------------------ visitors & gate
class VisitorPassIn(BaseModel):
    unit_id: uuid.UUID
    pass_type: Literal["guest", "delivery", "cab", "service"] = "guest"
    guest_name: str = Field(min_length=2, max_length=200)
    guest_phone: str | None = Field(None, max_length=32)
    guest_count: int = Field(1, ge=1, le=50)
    vehicle_number: str | None = Field(None, max_length=32)
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    single_use: bool = True
    max_uses: int | None = Field(None, ge=1, le=100)
    notes: str | None = Field(None, max_length=255)
    # Several days: give both. The guest may enter any number of times within these hours on each day.
    daily_start: time | None = None
    daily_end: time | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValueError("valid_until must be after valid_from")
        if (self.daily_start is None) != (self.daily_end is None):
            raise ValueError("Give both daily hours, or neither")
        if self.daily_start is not None:
            if self.daily_end <= self.daily_start:
                raise ValueError("The daily end time must be after the start time")
            if not (self.valid_from and self.valid_until):
                raise ValueError("A several-day pass needs its first and last day")
            self.single_use = False  # one visit a day at least, so never single use
        return self


class VisitorPassOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    unit_id: uuid.UUID
    unit_number: str | None = None
    pass_type: str
    guest_name: str
    guest_phone: str | None
    guest_count: int
    vehicle_number: str | None
    valid_from: datetime
    valid_until: datetime
    daily_start: time | None = None
    daily_end: time | None = None
    single_use: bool
    max_uses: int | None
    use_count: int
    code: str | None = None
    token: str | None = None
    status: str
    notes: str | None
    created_at: datetime


class GateVerifyIn(BaseModel):
    project_id: uuid.UUID
    code: str | None = Field(None, max_length=12)
    token: str | None = Field(None, max_length=64)

    @model_validator(mode="after")
    def _check(self):
        if not self.code and not self.token:
            raise ValueError("Give a code or a QR token")
        return self


class GateEntryIn(BaseModel):
    project_id: uuid.UUID
    code: str | None = Field(None, max_length=12)
    token: str | None = Field(None, max_length=64)
    # walk-in / delivery without a pass:
    unit_id: uuid.UUID | None = None
    entry_type: Literal["guest", "walk_in", "delivery", "service", "cab"] = "walk_in"
    visitor_name: str | None = Field(None, max_length=200)
    visitor_phone: str | None = Field(None, max_length=32)
    vehicle_number: str | None = Field(None, max_length=32)
    company_name: str | None = Field(None, max_length=100)
    purpose: str | None = Field(None, max_length=255)
    leave_at_gate: bool = False
    expected_minutes: int | None = Field(None, ge=5, le=24 * 60)

    @model_validator(mode="after")
    def _check(self):
        if not (self.code or self.token) and not (self.unit_id and self.visitor_name):
            raise ValueError("Give a pass code/token, or a unit_id and visitor_name for a walk-in")
        return self


class GateDecisionIn(BaseModel):
    approve: bool
    note: str | None = Field(None, max_length=255)


class GateEntryOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    unit_id: uuid.UUID | None
    unit_number: str | None = None
    visitor_pass_id: uuid.UUID | None
    entry_type: str
    visitor_name: str
    visitor_phone: str | None
    vehicle_number: str | None
    company_name: str | None
    purpose: str | None
    approval_status: str
    approval_requested_at: datetime | None
    approval_decided_at: datetime | None
    entered_at: datetime | None
    exited_at: datetime | None
    expected_exit_at: datetime | None
    leave_at_gate: bool
    collected_at: datetime | None
    domestic_staff_id: uuid.UUID | None
    overstay: bool = False


# ------------------------------------------------------------------ notices, polls, events
class NoticeIn(BaseModel):
    project_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=20000)
    category: str = Field("general", max_length=32)
    audience: Audience = Audience()
    is_urgent: bool = False
    is_pinned: bool = False
    publish_at: datetime | None = None
    expires_at: datetime | None = None
    attachment_ids: list[uuid.UUID] = Field(default=[], max_length=10)


class NoticeOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    body: str
    category: str
    audience: dict[str, Any]
    is_urgent: bool
    is_pinned: bool
    publish_at: datetime
    expires_at: datetime | None
    status: str
    attachment_ids: list[uuid.UUID]
    recipients_count: int
    created_at: datetime
    is_read: bool | None = None


class PollIn(BaseModel):
    project_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(None, max_length=5000)
    options: list[str] = Field(min_length=2, max_length=20)
    selection: Literal["single", "multiple"] = "single"
    max_choices: int | None = Field(None, ge=1, le=20)
    voting_basis: Literal["unit", "resident"] | None = None
    audience: Audience = Audience()
    opens_at: datetime | None = None
    closes_at: datetime
    results_visibility: Literal["live", "after_close"] = "after_close"
    is_anonymous: bool = False

    @model_validator(mode="after")
    def _check(self):
        if len({o.strip().lower() for o in self.options}) != len(self.options):
            raise ValueError("Options must be distinct")
        if self.opens_at and self.closes_at <= self.opens_at:
            raise ValueError("closes_at must be after opens_at")
        return self


class VoteIn(BaseModel):
    option_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    unit_id: uuid.UUID | None = None


class EventIn(BaseModel):
    project_id: uuid.UUID
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(None, max_length=10000)
    venue: str | None = Field(None, max_length=200)
    amenity_booking_id: uuid.UUID | None = None
    starts_at: datetime
    ends_at: datetime
    capacity: int | None = Field(None, ge=1, le=100000)
    fee: Decimal = Field(Decimal("0"), ge=0, description="Per attendee")

    @model_validator(mode="after")
    def _check(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class EventOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    description: str | None
    venue: str | None
    starts_at: datetime
    ends_at: datetime
    capacity: int | None
    fee: Decimal
    status: str
    attending: int = 0
    my_rsvp: dict[str, Any] | None = None


class RsvpIn(BaseModel):
    unit_id: uuid.UUID
    response: Literal["yes", "no", "maybe"] = "yes"
    attendees: int = Field(1, ge=1, le=20)
    expected_fee: Decimal | None = None


# ------------------------------------------------------------------ incidents, contacts, directory
class IncidentIn(BaseModel):
    project_id: uuid.UUID
    unit_id: uuid.UUID | None = None
    incident_type: Literal["noise", "parking", "security", "cleanliness", "pet", "alert", "other"]
    description: str = Field(min_length=3, max_length=5000)
    location: str | None = Field(None, max_length=200)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    is_alert: bool = False


class IncidentTransitionIn(BaseModel):
    action: Literal["acknowledge", "resolve", "close"]
    resolution: str | None = Field(None, max_length=5000)


class IncidentOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    reported_by: uuid.UUID | None
    incident_type: str
    description: str
    location: str | None
    severity: str
    is_alert: bool
    status: str
    resolution: str | None
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime


class EmergencyContactIn(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=2, max_length=120)
    category: Literal["security", "manager", "hospital", "fire", "police", "ambulance", "other"]
    phone: str = Field(min_length=3, max_length=32)
    sort_order: int = 0


class EmergencyContactOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    category: str
    phone: str
    sort_order: int


class DirectoryProfileIn(BaseModel):
    project_id: uuid.UUID
    show_name: bool = False
    show_unit: bool = False
    show_profession: bool = False
    profession: str | None = Field(None, max_length=100)
    bio: str | None = Field(None, max_length=300)
