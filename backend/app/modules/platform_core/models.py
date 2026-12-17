"""Platform core models: company, property hierarchy, users & RBAC, occupancy, and cross-cutting system tables."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin

# ---------------------------------------------------------------------------------------------------------------------
# Organisation & property hierarchy
# ---------------------------------------------------------------------------------------------------------------------


class Company(IdMixin, TimestampMixin, Base):
    __tablename__ = "companies"

    name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(255))
    registration_number: Mapped[str | None] = mapped_column(String(100))
    company_type: Mapped[str] = mapped_column(String(32), default="developer")
    address: Mapped[str | None] = mapped_column(Text)
    contact_email: Mapped[str | None] = mapped_column(String(255))
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    logo_attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    brand_primary: Mapped[str] = mapped_column(String(16), default="#1f2328")
    brand_accent: Mapped[str] = mapped_column(String(16), default="#b08d57")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    locale: Mapped[str] = mapped_column(String(16), default="en-IN")
    date_format: Mapped[str] = mapped_column(String(32), default="dd MMM yyyy")
    financial_year_start_month: Mapped[int] = mapped_column(Integer, default=4)
    tax_config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    setup_completed: Mapped[bool] = mapped_column(Boolean, default=False)


class Project(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "projects"

    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(32), unique=True)
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    project_type: Mapped[str] = mapped_column(String(32), default="apartments")
    rera_reference: Mapped[str | None] = mapped_column(String(100))
    handover_date: Mapped[date | None] = mapped_column(Date)
    dlp_start: Mapped[date | None] = mapped_column(Date)
    dlp_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="active")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    towers: Mapped[list[Tower]] = relationship(back_populates="project", order_by="Tower.code")


class Tower(IdMixin, TimestampMixin, Base):
    __tablename__ = "towers"
    __table_args__ = (UniqueConstraint("project_id", "code"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(16))
    floors_count: Mapped[int | None] = mapped_column(Integer)

    project: Mapped[Project] = relationship(back_populates="towers")


class UnitType(IdMixin, TimestampMixin, Base):
    __tablename__ = "unit_types"

    name: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[str] = mapped_column(String(32), default="apartment")
    bedrooms: Mapped[int | None] = mapped_column(Integer)


class Unit(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("project_id", "unit_number"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    unit_number: Mapped[str] = mapped_column(String(32))
    unit_type_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("unit_types.id"))
    floor: Mapped[int | None] = mapped_column(Integer)
    carpet_area: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    super_area: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    facing: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), default="vacant")
    handover_date: Mapped[date | None] = mapped_column(Date)

    tower: Mapped[Tower | None] = relationship()
    unit_type: Mapped[UnitType | None] = relationship()


class CommonArea(IdMixin, TimestampMixin, Base):
    __tablename__ = "common_areas"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    area_type: Mapped[str] = mapped_column(String(32), default="other")


class ParkingSlot(IdMixin, TimestampMixin, Base):
    __tablename__ = "parking_slots"
    __table_args__ = (UniqueConstraint("project_id", "code"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    code: Mapped[str] = mapped_column(String(32))
    slot_type: Mapped[str] = mapped_column(String(16), default="car")
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)


# ---------------------------------------------------------------------------------------------------------------------
# Users, roles and permissions
# ---------------------------------------------------------------------------------------------------------------------


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_email_lower", func.lower(text("email")), unique=True, postgresql_where=text("email IS NOT NULL")),
        Index("uq_users_phone", "phone", unique=True, postgresql_where=text("phone IS NOT NULL")),
    )

    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(32))
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invite_token_hash: Mapped[str | None] = mapped_column(String(128), index=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reset_token_hash: Mapped[str | None] = mapped_column(String(128), index=True)
    reset_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    preferred_locale: Mapped[str] = mapped_column(String(16), default="en")


class Permission(Base, TimestampMixin):
    __tablename__ = "permissions"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    group: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(255))


class Role(IdMixin, TimestampMixin, Base):
    __tablename__ = "roles"

    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(255))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    default_scope_type: Mapped[str] = mapped_column(String(16), default="project")
    shell: Mapped[str] = mapped_column(String(16), default="manager")  # which UI shell this role opens

    permissions: Mapped[list[RolePermission]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def permission_keys(self) -> set[str]:
        return {rp.permission_key for rp in self.permissions}


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(ForeignKey("permissions.key", ondelete="CASCADE"), primary_key=True)


class UserRoleAssignment(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "user_role_assignments"
    __table_args__ = (Index("ix_ura_user_active", "user_id", "is_active"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"))
    scope_type: Mapped[str] = mapped_column(String(16))  # company | project | tower | unit
    scope_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    permission_limit: Mapped[list[str] | None] = mapped_column(ARRAY(String(64)))
    source: Mapped[str] = mapped_column(String(32), default="manual")
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    role: Mapped[Role] = relationship(lazy="joined", innerjoin=True)


class RefreshToken(IdMixin, TimestampMixin, Base):
    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class OtpCode(IdMixin, TimestampMixin, Base):
    __tablename__ = "otp_codes"

    destination: Mapped[str] = mapped_column(String(255), index=True)
    code_hash: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(32), default="login")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Vendor(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "vendors"

    name: Mapped[str] = mapped_column(String(200))
    contact_name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255))
    services: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    contract_status: Mapped[str] = mapped_column(String(32), default="active")
    kyc_status: Mapped[str] = mapped_column(String(32), default="pending")
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    #: The developer's / society's own maintenance team, listed with vendors so the manager assigns every job the same
    #: way. Residents see it as the facility team rather than a service partner.
    is_in_house: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    #: A named member of the in-house team (no login), added by the manager. Residents see the first name only.
    is_individual: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class StaffProfile(IdMixin, TimestampMixin, Base):
    __tablename__ = "staff_profiles"
    __table_args__ = (UniqueConstraint("user_id", "project_id", "staff_type"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    staff_type: Mapped[str] = mapped_column(String(32))  # security | concierge | provider (older rows may say technician or helpdesk)
    skills: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    employee_code: Mapped[str | None] = mapped_column(String(64))
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"))
    service_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------------------------------------------------------------
# Occupancy
# ---------------------------------------------------------------------------------------------------------------------


class UnitOwnership(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "unit_ownerships"

    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    share_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    resides: Mapped[bool] = mapped_column(Boolean, default=True)
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)

    user: Mapped[User] = relationship()


class Tenancy(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "tenancies"

    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tenant_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    lease_start: Mapped[date] = mapped_column(Date)
    lease_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="pending_owner_approval")
    granted_permissions: Mapped[list[str] | None] = mapped_column(ARRAY(String(64)))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    tenant: Mapped[User] = relationship()


class Household(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "households"

    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    primary_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    active_from: Mapped[date] = mapped_column(Date)
    active_to: Mapped[date | None] = mapped_column(Date)
    emergency_contacts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)

    members: Mapped[list[HouseholdMember]] = relationship(back_populates="household", order_by="HouseholdMember.created_at")


class HouseholdMember(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "household_members"

    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id"), index=True)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    relation: Mapped[str | None] = mapped_column(String(64))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255))
    member_type: Mapped[str] = mapped_column(String(16), default="family")  # owner | tenant | family | other
    delegated_permissions: Mapped[list[str] | None] = mapped_column(ARRAY(String(64)))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)

    household: Mapped[Household] = relationship(back_populates="members")
    user: Mapped[User | None] = relationship()


class MoveEvent(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "move_events"

    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    household_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("households.id"))
    event_type: Mapped[str] = mapped_column(String(16))  # move_in | move_out
    status: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | completed | cancelled
    scheduled_date: Mapped[date] = mapped_column(Date)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    inspection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    notes: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------------------------------------------------
# System / cross-cutting
# ---------------------------------------------------------------------------------------------------------------------


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    actor_type: Mapped[str] = mapped_column(String(16), default="user")  # user | system | ai
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(String(64))


class Attachment(IdMixin, TimestampMixin, Base):
    __tablename__ = "attachments"
    __table_args__ = (Index("ix_attachments_owner", "owner_type", "owner_id"),)

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    owner_type: Mapped[str | None] = mapped_column(String(64))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    purpose: Mapped[str] = mapped_column(String(32), default="general")
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(Integer)
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    scan_status: Mapped[str] = mapped_column(String(16), default="skipped")
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    is_private: Mapped[bool] = mapped_column(Boolean, default=True)


class SystemSetting(Base, TimestampMixin):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class IdempotencyKey(IdMixin, Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "endpoint", "key"),)

    key: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    endpoint: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class DataRetentionPolicy(IdMixin, TimestampMixin, Base):
    __tablename__ = "data_retention_policies"

    entity: Mapped[str] = mapped_column(String(64), unique=True)
    retention_days: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16), default="anonymise")  # anonymise | delete
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConsentRecord(IdMixin, TimestampMixin, Base):
    __tablename__ = "consent_records"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    consent_type: Mapped[str] = mapped_column(String(64))
    granted: Mapped[bool] = mapped_column(Boolean)


class DataRequest(IdMixin, TimestampMixin, Base):
    __tablename__ = "data_requests"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    request_type: Mapped[str] = mapped_column(String(16))  # export | deletion
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | completed | rejected
    notes: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class DocumentSequence(Base):
    __tablename__ = "document_sequences"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, default=0)


class ActionApproval(IdMixin, TimestampMixin, Base):
    """Generic human approval: another authorised person approves an action bound to exact parameters."""

    __tablename__ = "action_approvals"
    __table_args__ = (Index("ix_approvals_project_status", "project_id", "status"),)

    action_type: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    params_hash: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    required_permission: Mapped[str] = mapped_column(String(64))
    approver_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))  # optional named approver
    status: Mapped[str] = mapped_column(String(16), default="pending")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    execution_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
