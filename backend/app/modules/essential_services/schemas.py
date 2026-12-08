"""Essential services API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CategoryOut(ORM):
    id: uuid.UUID
    code: str
    name: str
    kind: str
    is_active: bool


class SlotTemplate(BaseModel):
    start: time
    end: time
    capacity: int = Field(ge=1, le=10000)

    @model_validator(mode="after")
    def _check(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class ProviderIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    vendor_id: uuid.UUID | None = None
    phone: str | None = Field(None, max_length=32)
    cutoff_time: time = time(21, 0)
    #: weekday (0=Mon..6=Sun) -> slot templates
    slot_templates: dict[int, list[SlotTemplate]] = {}

    @field_validator("slot_templates")
    @classmethod
    def _days(cls, v):
        if any(k not in range(7) for k in v):
            raise ValueError("slot_templates keys must be weekdays 0-6")
        return v


class ProviderUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=200)
    phone: str | None = Field(None, max_length=32)
    cutoff_time: time | None = None
    slot_templates: dict[int, list[SlotTemplate]] | None = None
    is_active: bool | None = None


class ProviderOut(ORM):
    id: uuid.UUID
    name: str
    vendor_id: uuid.UUID | None
    phone: str | None
    cutoff_time: time
    slot_templates: dict
    rating: Decimal | None
    is_active: bool


class AssignmentIn(BaseModel):
    project_id: uuid.UUID
    category_code: str
    is_active: bool = True


class CatalogItemIn(BaseModel):
    category_code: str
    provider_id: uuid.UUID
    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(None, max_length=2000)
    unit_of_measure: str = Field("pieces", max_length=16)
    price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    tax_rate: Decimal = Field(Decimal("0"), ge=0, le=50)
    is_visit: bool = False
    lead_time_hours: int = Field(12, ge=0, le=24 * 14)
    available_days: list[int] = [0, 1, 2, 3, 4, 5, 6]
    subscribable: bool = True

    @field_validator("available_days")
    @classmethod
    def _days(cls, v):
        if not v or any(d not in range(7) for d in v):
            raise ValueError("available_days must be weekdays 0-6")
        return sorted(set(v))


class CatalogItemUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=200)
    description: str | None = None
    price: Decimal | None = Field(None, gt=0)
    tax_rate: Decimal | None = Field(None, ge=0, le=50)
    lead_time_hours: int | None = Field(None, ge=0, le=24 * 14)
    available_days: list[int] | None = None
    subscribable: bool | None = None
    is_active: bool | None = None


class CatalogItemOut(ORM):
    id: uuid.UUID
    category_id: uuid.UUID
    category_code: str | None = None
    provider_id: uuid.UUID
    provider_name: str | None = None
    name: str
    description: str | None
    unit_of_measure: str
    price: Decimal
    tax_rate: Decimal
    is_visit: bool
    lead_time_hours: int
    available_days: list[int]
    subscribable: bool
    is_active: bool


class SlotOut(BaseModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    slot_date: date
    start_time: time
    end_time: time
    capacity: int
    booked: int
    remaining: int
    available: bool


class OrderItemIn(BaseModel):
    catalog_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=1000)


class OrderIn(BaseModel):
    unit_id: uuid.UUID
    items: list[OrderItemIn] = Field(min_length=1, max_length=50)
    scheduled_date: date
    slot_id: uuid.UUID | None = None
    instructions: str | None = Field(None, max_length=255)
    expected_total: Decimal | None = Field(None, description="Total shown to the user, incl. tax; must match")


class OrderTransitionIn(BaseModel):
    action: Literal["accept", "dispatch", "fail", "cancel"]
    reason: str | None = Field(None, max_length=255)


class ProofIn(BaseModel):
    otp: str | None = Field(None, min_length=4, max_length=8)
    attachment_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self):
        if not self.otp and not self.attachment_id:
            raise ValueError("Give the delivery code or a photo")
        return self


class ConfirmIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(None, max_length=500)


class OrderItemOut(ORM):
    catalog_item_id: uuid.UUID
    name: str
    unit_of_measure: str
    quantity: Decimal
    unit_price: Decimal
    tax_rate: Decimal
    line_total: Decimal


class OrderOut(ORM):
    id: uuid.UUID
    number: str
    project_id: uuid.UUID
    unit_id: uuid.UUID
    unit_number: str | None = None
    provider_id: uuid.UUID
    provider_name: str | None = None
    category_id: uuid.UUID
    slot_id: uuid.UUID | None
    scheduled_date: date
    slot_label: str | None
    status: str
    instructions: str | None
    subtotal: Decimal
    tax_amount: Decimal
    total: Decimal
    subscription_id: uuid.UUID | None
    occurrence_date: date | None
    failure_reason: str | None
    cancel_reason: str | None
    delivered_at: datetime | None
    confirmed_at: datetime | None
    rating: int | None
    created_at: datetime
    items: list[OrderItemOut] = []
    change_deadline: datetime | None = None


Frequency = Literal["daily", "alternate_days", "weekly", "fortnightly", "monthly", "custom"]


class SubscriptionIn(BaseModel):
    unit_id: uuid.UUID
    catalog_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=1000)
    frequency: Frequency = "daily"
    days_of_week: list[int] = []
    interval_days: int | None = Field(None, ge=2, le=90)
    start_date: date
    end_date: date | None = None
    preferred_slot_start: time | None = None
    instructions: str | None = Field(None, max_length=255)
    expected_unit_total: Decimal | None = Field(None, description="Per-delivery total incl. tax shown to the user")

    @model_validator(mode="after")
    def _check(self):
        if any(d not in range(7) for d in self.days_of_week):
            raise ValueError("days_of_week must be weekdays 0-6")
        if self.frequency == "custom" and not self.interval_days:
            raise ValueError("interval_days is required for a custom frequency")
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date")
        return self


class SubscriptionUpdate(BaseModel):
    quantity: Decimal | None = Field(None, gt=0, le=1000)
    days_of_week: list[int] | None = None
    end_date: date | None = None
    preferred_slot_start: time | None = None
    instructions: str | None = Field(None, max_length=255)
    expected_unit_total: Decimal | None = None


class PauseIn(BaseModel):
    start_date: date
    end_date: date | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date")
        return self


class SkipIn(BaseModel):
    date: date


class SubscriptionOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    unit_id: uuid.UUID
    provider_id: uuid.UUID
    catalog_item_id: uuid.UUID
    item_name: str | None = None
    quantity: Decimal
    frequency: str
    days_of_week: list[int]
    interval_days: int | None
    start_date: date
    end_date: date | None
    unit_price: Decimal
    tax_rate: Decimal
    preferred_slot_start: time | None
    instructions: str | None
    status: str
    generated_through: date | None
    per_delivery_total: Decimal | None = None
    pauses: list[dict] = []
    next_deliveries: list[date] = []
