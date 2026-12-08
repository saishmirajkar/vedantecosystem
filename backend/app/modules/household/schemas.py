"""Household management API schemas."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Long digit runs and PAN-like codes: titles/notes must not carry government ID numbers (SECURITY_ARCHITECTURE §5).
_ID_NUMBER = re.compile(r"(\d[\s-]?){8,}|\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)


def no_id_numbers(v: str | None) -> str | None:
    if v and _ID_NUMBER.search(v):
        raise ValueError("Do not enter ID, card or account numbers here")
    return v


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


Weekdays = list[int]


def _weekdays(v: list[int]) -> list[int]:
    if any(d not in range(7) for d in v):
        raise ValueError("Weekdays must be 0 (Mon) to 6 (Sun)")
    return sorted(set(v))


# ------------------------------------------------------------------ domestic staff
class DomesticStaffIn(BaseModel):
    unit_id: uuid.UUID
    full_name: str = Field(min_length=2, max_length=200)
    staff_role: Literal["maid", "cook", "driver", "nanny", "attendant", "cleaner", "other"]
    phone: str | None = Field(None, max_length=32)
    working_days: Weekdays = [0, 1, 2, 3, 4, 5]
    start_time: time | None = None
    end_time: time | None = None
    photo_attachment_id: uuid.UUID | None = None

    _wd = field_validator("working_days")(_weekdays)
    _nm = field_validator("full_name")(no_id_numbers)

    @model_validator(mode="after")
    def _check(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class DomesticStaffLinkUpdate(BaseModel):
    working_days: Weekdays | None = None
    start_time: time | None = None
    end_time: time | None = None

    _wd = field_validator("working_days")(lambda v: _weekdays(v) if v is not None else v)


class DomesticStaffLinkOut(BaseModel):
    link_id: uuid.UUID
    staff_id: uuid.UUID
    unit_id: uuid.UUID
    full_name: str
    staff_role: str
    phone: str | None
    photo_attachment_id: uuid.UUID | None
    working_days: list[int]
    start_time: time | None
    end_time: time | None
    status: str
    gate_code: str | None = None
    gate_token: str | None = None
    other_households: int = 0


# ------------------------------------------------------------------ vehicles, pets, appliances
class VehicleIn(BaseModel):
    unit_id: uuid.UUID
    vehicle_type: Literal["car", "two_wheeler", "ev", "bicycle", "other"] = "car"
    registration_number: str = Field(min_length=3, max_length=32)
    make_model: str | None = Field(None, max_length=100)
    color: str | None = Field(None, max_length=32)
    tag_id: str | None = Field(None, max_length=64)
    parking_slot_id: uuid.UUID | None = None


class VehicleUpdate(BaseModel):
    make_model: str | None = Field(None, max_length=100)
    color: str | None = Field(None, max_length=32)
    tag_id: str | None = Field(None, max_length=64)
    parking_slot_id: uuid.UUID | None = None


class VehicleOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    vehicle_type: str
    registration_number: str
    make_model: str | None
    color: str | None
    tag_id: str | None
    parking_slot_id: uuid.UUID | None
    is_active: bool


class PetIn(BaseModel):
    unit_id: uuid.UUID
    pet_type: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=100)
    breed: str | None = Field(None, max_length=100)
    vaccination_due_date: date | None = None


class PetUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    breed: str | None = Field(None, max_length=100)
    vaccination_due_date: date | None = None
    is_active: bool | None = None


class PetOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    pet_type: str
    name: str
    breed: str | None
    vaccination_due_date: date | None
    is_active: bool


class ApplianceIn(BaseModel):
    unit_id: uuid.UUID
    appliance_type: str = Field(min_length=2, max_length=32)
    brand: str | None = Field(None, max_length=100)
    model: str | None = Field(None, max_length=100)
    purchase_date: date | None = None
    warranty_end: date | None = None
    service_interval_days: int | None = Field(None, ge=7, le=3650)
    last_service_date: date | None = None
    location: str | None = Field(None, max_length=64)

    _m = field_validator("model", "brand")(no_id_numbers)


class ApplianceUpdate(BaseModel):
    brand: str | None = Field(None, max_length=100)
    model: str | None = Field(None, max_length=100)
    warranty_end: date | None = None
    service_interval_days: int | None = Field(None, ge=7, le=3650)
    location: str | None = Field(None, max_length=64)
    is_active: bool | None = None


class ServicedIn(BaseModel):
    service_date: date


class ApplianceOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    appliance_type: str
    brand: str | None
    model: str | None
    purchase_date: date | None
    warranty_end: date | None
    service_interval_days: int | None
    last_service_date: date | None
    next_service_date: date | None
    location: str | None
    is_active: bool
    warranty_active: bool | None = None


# ------------------------------------------------------------------ reminders
class ReminderIn(BaseModel):
    unit_id: uuid.UUID
    title: str = Field(min_length=2, max_length=200)
    reminder_type: str = Field("custom", max_length=32)
    due_date: date
    recurrence: Literal["none", "monthly", "quarterly", "yearly", "custom"] = "none"
    interval_days: int | None = Field(None, ge=1, le=3650)
    notes: str | None = Field(None, max_length=2000)
    notify_days_before: int = Field(2, ge=0, le=60)

    _t = field_validator("title", "notes")(no_id_numbers)

    @model_validator(mode="after")
    def _check(self):
        if self.recurrence == "custom" and not self.interval_days:
            raise ValueError("interval_days is required for a custom recurrence")
        return self


class ReminderOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    title: str
    reminder_type: str
    due_date: date
    recurrence: str
    interval_days: int | None
    appliance_id: uuid.UUID | None
    notes: str | None
    status: str
    notify_days_before: int


# ------------------------------------------------------------------ documents
DocType = Literal["sale_agreement", "possession_letter", "rental_agreement", "noc", "insurance", "warranty_card",
                  "invoice", "society_letter", "other"]


class DocumentOut(BaseModel):
    id: uuid.UUID
    unit_id: uuid.UUID
    title: str
    doc_type: str
    visibility: str
    expires_on: date | None
    filename: str
    size_bytes: int
    uploaded_by: uuid.UUID
    created_at: datetime
