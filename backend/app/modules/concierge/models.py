"""Lifestyle concierge: request types, requests, quotes, partners."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin


class ConciergeRequestType(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "concierge_request_types"

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)  # None = all projects
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    #: [{"key": "pickup_address", "label": "Pickup address", "type": "text|date|datetime|number|select", "required": true}]
    fields_schema: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    sla_minutes: Mapped[int] = mapped_column(Integer, default=240)
    pricing_model: Mapped[str] = mapped_column(String(16), default="quote")  # free | fixed | quote | pass_through
    fixed_fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    service_fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("18"))
    team: Mapped[str] = mapped_column(String(64), default="concierge")
    icon: Mapped[str | None] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ConciergePartner(IdMixin, TimestampMixin, AuthorMixin, Base):
    """Internal directory: residents never see partner commercials."""

    __tablename__ = "concierge_partners"

    name: Mapped[str] = mapped_column(String(200))
    services: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    service_area: Mapped[str | None] = mapped_column(String(200))
    rates_note: Mapped[str | None] = mapped_column(Text)
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ConciergeRequest(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "concierge_requests"

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    request_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("concierge_request_types.id"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    notes: Mapped[str | None] = mapped_column(Text)
    preferred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="submitted")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    partner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("concierge_partners.id"))
    accepted_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    fulfilment_reference: Mapped[str | None] = mapped_column(String(200))
    fulfilment_notes: Mapped[str | None] = mapped_column(Text)
    confirmation_attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    charge_posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decline_reason: Mapped[str | None] = mapped_column(String(255))
    rating: Mapped[int | None] = mapped_column(Integer)

    request_type: Mapped[ConciergeRequestType] = relationship(lazy="joined", innerjoin=True)


class ConciergeRequestEvent(IdMixin, Base):
    __tablename__ = "concierge_request_events"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("clock_timestamp()"))
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("concierge_requests.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    note: Mapped[str | None] = mapped_column(Text)


class ConciergeQuote(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "concierge_quotes"
    __table_args__ = (UniqueConstraint("request_id", "version"),)

    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("concierge_requests.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    version: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # pass-through / partner cost shown to the resident
    service_fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    scope_description: Mapped[str] = mapped_column(Text)
    valid_until: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="sent")  # sent | accepted | superseded | declined | expired
    params_hash: Mapped[str] = mapped_column(String(64))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
