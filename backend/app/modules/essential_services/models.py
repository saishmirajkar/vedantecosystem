"""Essential services: catalog, providers, slots, one-time orders, recurring subscriptions, delivery proofs."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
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
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin


class ServiceCategory(IdMixin, TimestampMixin, Base):
    __tablename__ = "service_categories"

    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(24))  # groceries | laundry | cleaning | car_wash | pest_control | other
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ServiceProvider(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "service_providers"

    name: Mapped[str] = mapped_column(String(200))
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"))
    phone: Mapped[str | None] = mapped_column(String(32))
    #: Changes for the next day must be made before this local time (e.g. 21:00 for milk).
    cutoff_time: Mapped[time] = mapped_column(Time, default=time(21, 0))
    #: {"0": [{"start": "06:00", "end": "08:00", "capacity": 50}], ...} keyed by weekday (Mon=0)
    slot_templates: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ProviderProjectAssignment(IdMixin, TimestampMixin, Base):
    __tablename__ = "provider_project_assignments"
    __table_args__ = (UniqueConstraint("project_id", "category_id", "provider_id"),)

    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_providers.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_categories.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ServiceCatalogItem(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "service_catalog_items"

    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_categories.id"), index=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_providers.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    unit_of_measure: Mapped[str] = mapped_column(String(16), default="pieces")
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    is_visit: Mapped[bool] = mapped_column(Boolean, default=False)  # a home visit (cleaning) vs a delivery (milk)
    lead_time_hours: Mapped[int] = mapped_column(Integer, default=12)
    available_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [0, 1, 2, 3, 4, 5, 6])
    subscribable: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    category: Mapped[ServiceCategory] = relationship(lazy="joined", innerjoin=True)
    provider: Mapped[ServiceProvider] = relationship(lazy="joined", innerjoin=True)


class ServiceSlot(IdMixin, TimestampMixin, Base):
    """Materialised capacity for one provider slot on one date in one project."""

    __tablename__ = "service_slots"
    __table_args__ = (UniqueConstraint("provider_id", "project_id", "slot_date", "start_time"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_providers.id"))
    slot_date: Mapped[date] = mapped_column(Date)
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)
    capacity: Mapped[int] = mapped_column(Integer)
    booked: Mapped[int] = mapped_column(Integer, default=0)


class ServiceSubscription(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "service_subscriptions"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_providers.id"))
    catalog_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_catalog_items.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    frequency: Mapped[str] = mapped_column(String(16))  # daily | alternate_days | weekly | fortnightly | monthly | custom
    days_of_week: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=list)
    interval_days: Mapped[int | None] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    #: Price locked at subscription time. Catalog price changes apply only after the resident accepts (re-subscribe).
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    preferred_slot_start: Mapped[time | None] = mapped_column(Time)
    instructions: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | paused | cancelled | ended
    generated_through: Mapped[date | None] = mapped_column(Date)

    catalog_item: Mapped[ServiceCatalogItem] = relationship(lazy="joined", innerjoin=True)


class SubscriptionPause(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "subscription_pauses"

    subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_subscriptions.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    pause_type: Mapped[str] = mapped_column(String(16))  # skip | vacation | pause
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)  # None = until resumed
    is_cancelled: Mapped[bool] = mapped_column(Boolean, default=False)


class ServiceOrder(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "service_orders"
    __table_args__ = (
        UniqueConstraint("subscription_id", "occurrence_date"),
        Index("ix_service_orders_day", "project_id", "scheduled_date"),
    )

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    placed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_providers.id"), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_categories.id"))
    slot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("service_slots.id"))
    scheduled_date: Mapped[date] = mapped_column(Date)
    slot_label: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="placed")
    instructions: Mapped[str | None] = mapped_column(String(255))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("service_subscriptions.id"), index=True)
    occurrence_date: Mapped[date | None] = mapped_column(Date)
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    charged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_otp_hash: Mapped[str | None] = mapped_column(String(128))
    rating: Mapped[int | None] = mapped_column(Integer)

    items: Mapped[list[ServiceOrderItem]] = relationship(lazy="selectin", order_by="ServiceOrderItem.created_at")


class ServiceOrderItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "service_order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_orders.id"), index=True)
    catalog_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_catalog_items.id"))
    name: Mapped[str] = mapped_column(String(200))
    unit_of_measure: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class DeliveryProof(IdMixin, TimestampMixin, Base):
    __tablename__ = "delivery_proofs"

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_orders.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    proof_type: Mapped[str] = mapped_column(String(8))  # photo | otp
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("attachments.id"))
    otp_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
