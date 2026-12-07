"""Household management: domestic staff, vehicles, pets, appliances, reminders, documents vault.

Household-owned rows carry `household_id` so that a new occupant (e.g. a tenant) does not see the previous
household's private data, while the unit-level scope still applies. Staff attendance is derived from gate entries.
"""

from __future__ import annotations

import uuid
from datetime import date, time

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, Text, Time, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin


class DomesticStaff(IdMixin, TimestampMixin, AuthorMixin, Base):
    """No government ID numbers are stored. Verification is a status; an optional ID document attachment exists only
    when the deployment policy allows it (ALLOW_STAFF_ID_DOCUMENTS)."""

    __tablename__ = "domestic_staff"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    staff_role: Mapped[str] = mapped_column(String(32))  # maid | cook | driver | nanny | attendant | other
    phone: Mapped[str | None] = mapped_column(String(32), index=True)
    photo_attachment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("attachments.id"))
    verification_status: Mapped[str] = mapped_column(String(40), default="not_verified")
    id_document_attachment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("attachments.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DomesticStaffUnitLink(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "domestic_staff_unit_links"
    __table_args__ = (UniqueConstraint("staff_id", "household_id"),)

    staff_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("domestic_staff.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    working_days: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [0, 1, 2, 3, 4, 5])
    start_time: Mapped[time | None] = mapped_column(Time)
    end_time: Mapped[time | None] = mapped_column(Time)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | suspended | revoked
    visitor_pass_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("visitor_passes.id"))

    staff: Mapped[DomesticStaff] = relationship(lazy="joined", innerjoin=True)


class Vehicle(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "vehicles"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    vehicle_type: Mapped[str] = mapped_column(String(16), default="car")  # car | two_wheeler | ev | other
    registration_number: Mapped[str] = mapped_column(String(32), index=True)
    make_model: Mapped[str | None] = mapped_column(String(100))
    color: Mapped[str | None] = mapped_column(String(32))
    tag_id: Mapped[str | None] = mapped_column(String(64))
    parking_slot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parking_slots.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Pet(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "pets"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    pet_type: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    breed: Mapped[str | None] = mapped_column(String(100))
    vaccination_due_date: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class HomeAppliance(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "home_appliances"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    appliance_type: Mapped[str] = mapped_column(String(32))  # ac | water_purifier | geyser | washing_machine | ...
    brand: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    purchase_date: Mapped[date | None] = mapped_column(Date)
    warranty_end: Mapped[date | None] = mapped_column(Date)
    service_interval_days: Mapped[int | None] = mapped_column(Integer)
    last_service_date: Mapped[date | None] = mapped_column(Date)
    next_service_date: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class HouseholdReminder(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "household_reminders"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    reminder_type: Mapped[str] = mapped_column(String(32), default="custom")
    due_date: Mapped[date] = mapped_column(Date, index=True)
    recurrence: Mapped[str] = mapped_column(String(16), default="none")  # none | monthly | quarterly | yearly | custom
    interval_days: Mapped[int | None] = mapped_column(Integer)
    appliance_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("home_appliances.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | done | dismissed
    notify_days_before: Mapped[int] = mapped_column(Integer, default=2)
    last_notified_on: Mapped[date | None] = mapped_column(Date)


class HouseholdDocument(IdMixin, TimestampMixin, Base):
    """Encrypted at rest (bucket SSE), private signed URLs; visible to the uploading user and members of the owning
    household only. Managers and Owners cannot browse the vault."""

    __tablename__ = "household_documents"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    household_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("households.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(32))  # sale_agreement | possession_letter | rental_agreement | ...
    attachment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("attachments.id"))
    expires_on: Mapped[date | None] = mapped_column(Date)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
