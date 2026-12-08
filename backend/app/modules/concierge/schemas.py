"""Lifestyle concierge API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FieldSpec(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    label: str = Field(min_length=1, max_length=100)
    type: Literal["text", "number", "date", "datetime", "select", "boolean"] = "text"
    required: bool = False
    options: list[str] = []
    max_length: int = Field(500, ge=1, le=5000)

    @model_validator(mode="after")
    def _check(self):
        if self.type == "select" and not self.options:
            raise ValueError("select fields need options")
        return self


PricingModel = Literal["free", "fixed", "quote", "pass_through"]


class RequestTypeIn(BaseModel):
    project_id: uuid.UUID | None = Field(None, description="None = all projects (company-wide catalog manager)")
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(None, max_length=2000)
    fields_schema: list[FieldSpec] = Field(default=[], max_length=20)
    sla_minutes: int = Field(240, ge=15, le=60 * 24 * 14)
    pricing_model: PricingModel = "quote"
    fixed_fee: Decimal = Field(Decimal("0"), ge=0)
    service_fee: Decimal = Field(Decimal("0"), ge=0)
    tax_rate: Decimal = Field(Decimal("18"), ge=0, le=50)
    icon: str | None = Field(None, max_length=32)

    @model_validator(mode="after")
    def _check(self):
        if self.pricing_model == "fixed" and self.fixed_fee + self.service_fee <= 0:
            raise ValueError("A fixed-price service needs a fee")
        if len({f.key for f in self.fields_schema}) != len(self.fields_schema):
            raise ValueError("Field keys must be unique")
        return self


class RequestTypeUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    description: str | None = None
    fields_schema: list[FieldSpec] | None = None
    sla_minutes: int | None = Field(None, ge=15, le=60 * 24 * 14)
    fixed_fee: Decimal | None = Field(None, ge=0)
    service_fee: Decimal | None = Field(None, ge=0)
    tax_rate: Decimal | None = Field(None, ge=0, le=50)
    is_active: bool | None = None


class RequestTypeOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID | None
    code: str
    name: str
    description: str | None
    fields_schema: list[dict[str, Any]]
    sla_minutes: int
    pricing_model: str
    fixed_fee: Decimal
    service_fee: Decimal
    tax_rate: Decimal
    icon: str | None
    is_active: bool
    price_estimate: Decimal | None = None


class PartnerIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    services: list[str] = []
    service_area: str | None = Field(None, max_length=200)
    rates_note: str | None = Field(None, max_length=2000)
    contact_phone: str | None = Field(None, max_length=32)


class PartnerOut(ORM):
    id: uuid.UUID
    name: str
    services: list[str]
    service_area: str | None
    rates_note: str | None
    contact_phone: str | None
    rating: Decimal | None
    is_active: bool


class RequestIn(BaseModel):
    unit_id: uuid.UUID
    request_type_id: uuid.UUID
    details: dict[str, Any] = {}
    notes: str | None = Field(None, max_length=2000)
    preferred_at: datetime | None = None
    expected_fee: Decimal | None = Field(None, description="Required for fixed-price services: the fee shown")


class ActionIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


class AssignIn(BaseModel):
    assigned_to: uuid.UUID | None = None
    partner_id: uuid.UUID | None = None


class FulfilIn(BaseModel):
    fulfilment_reference: str | None = Field(None, max_length=200)
    fulfilment_notes: str | None = Field(None, max_length=2000)
    confirmation_attachment_ids: list[uuid.UUID] = Field(default=[], max_length=10)


class ConfirmIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(None, max_length=1000)


class QuoteIn(BaseModel):
    amount: Decimal = Field(ge=0)
    service_fee: Decimal | None = Field(None, ge=0, description="Defaults to the request type's service fee")
    scope_description: str = Field(min_length=3, max_length=5000)
    valid_until: date | None = None


class QuoteAcceptIn(BaseModel):
    params_hash: str | None = Field(None, min_length=64, max_length=64)
    expected_total: Decimal | None = None

    @model_validator(mode="after")
    def _check(self):
        if not self.params_hash and self.expected_total is None:
            raise ValueError("Confirm the quote with its params_hash or expected_total")
        return self


class QuoteOut(ORM):
    id: uuid.UUID
    request_id: uuid.UUID
    version: int
    amount: Decimal
    service_fee: Decimal
    tax_amount: Decimal
    total: Decimal
    scope_description: str
    valid_until: date | None
    status: str
    params_hash: str
    accepted_at: datetime | None
    created_at: datetime
