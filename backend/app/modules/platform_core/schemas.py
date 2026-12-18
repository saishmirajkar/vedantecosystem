"""Pydantic schemas for platform core."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.utils import normalize_phone


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ auth
class LoginIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=255, description="Email or phone")
    password: str = Field(min_length=1, max_length=256)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class OtpRequestIn(BaseModel):
    phone: str = Field(min_length=6, max_length=32)


class OtpVerifyIn(BaseModel):
    phone: str = Field(min_length=6, max_length=32)
    code: str = Field(min_length=4, max_length=8)


class PasswordForgotIn(BaseModel):
    email: EmailStr


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=10, max_length=256)


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=256)


class InvitationAcceptIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class GrantOut(BaseModel):
    assignment_id: uuid.UUID
    role_key: str
    role_name: str
    shell: str
    scope_type: str
    scope_id: uuid.UUID | None
    project_id: uuid.UUID | None


class MeUnitOut(BaseModel):
    unit_id: uuid.UUID
    unit_number: str
    project_id: uuid.UUID
    project_name: str
    tower_name: str | None
    relationship: str


class MeOut(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str | None
    phone: str | None
    shells: list[str]
    permissions: list[str]
    grants: list[GrantOut]
    units: list[MeUnitOut]
    projects: list[dict[str, Any]]


# ------------------------------------------------------------------ company / setup
class CompanyOut(ORM):
    id: uuid.UUID
    name: str
    legal_name: str | None
    registration_number: str | None
    company_type: str
    address: str | None
    contact_email: str | None
    contact_phone: str | None
    logo_attachment_id: uuid.UUID | None
    brand_primary: str
    brand_accent: str
    currency: str
    timezone: str
    locale: str
    date_format: str
    financial_year_start_month: int
    tax_config: dict[str, Any]
    setup_completed: bool


class CompanyUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    legal_name: str | None = None
    registration_number: str | None = None
    company_type: Literal["developer", "builder", "fm_firm", "rwa"] | None = None
    address: str | None = None
    contact_email: EmailStr | None = None
    contact_phone: str | None = None
    logo_attachment_id: uuid.UUID | None = None
    brand_primary: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    brand_accent: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    currency: str | None = Field(None, min_length=3, max_length=3)
    timezone: str | None = None
    locale: str | None = None
    date_format: str | None = None
    financial_year_start_month: int | None = Field(None, ge=1, le=12)
    tax_config: dict[str, Any] | None = None


class SetupIn(BaseModel):
    company: CompanyUpdate
    admin_full_name: str = Field(min_length=2, max_length=200)
    admin_email: EmailStr
    admin_password: str = Field(min_length=10, max_length=256)


# ------------------------------------------------------------------ property hierarchy
class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    code: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    address: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    project_type: Literal["apartments", "villas", "mixed", "gated_plots"] = "apartments"
    rera_reference: str | None = None
    handover_date: date | None = None
    dlp_start: date | None = None
    dlp_end: date | None = None
    status: Literal["active", "handover", "inactive"] = "active"


class ProjectUpdate(BaseModel):
    name: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    project_type: Literal["apartments", "villas", "mixed", "gated_plots"] | None = None
    rera_reference: str | None = None
    handover_date: date | None = None
    dlp_start: date | None = None
    dlp_end: date | None = None
    status: Literal["active", "handover", "inactive"] | None = None


class ProjectOut(ORM):
    id: uuid.UUID
    name: str
    code: str
    address: str | None
    city: str | None
    state: str | None
    country: str | None
    project_type: str
    rera_reference: str | None
    handover_date: date | None
    dlp_start: date | None
    dlp_end: date | None
    status: str
    units_count: int | None = None
    towers_count: int | None = None


class TowerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=16)
    floors_count: int | None = Field(None, ge=0, le=300)


class TowerOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    code: str
    floors_count: int | None


class CommonAreaIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    area_type: str = "other"
    tower_id: uuid.UUID | None = None


class CommonAreaOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    name: str
    area_type: str


class ParkingSlotIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    slot_type: Literal["car", "two_wheeler", "visitor", "ev"] = "car"
    tower_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None


class ParkingSlotOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    code: str
    slot_type: str
    unit_id: uuid.UUID | None


class UnitTypeIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    category: Literal["apartment", "villa", "shop", "plot", "office"] = "apartment"
    bedrooms: int | None = None


class UnitTypeOut(ORM):
    id: uuid.UUID
    name: str
    category: str
    bedrooms: int | None


class UnitIn(BaseModel):
    project_id: uuid.UUID
    tower_id: uuid.UUID | None = None
    unit_number: str = Field(min_length=1, max_length=32)
    unit_type_id: uuid.UUID | None = None
    floor: int | None = None
    carpet_area: Decimal | None = Field(None, ge=0)
    super_area: Decimal | None = Field(None, ge=0)
    facing: str | None = None
    status: Literal["vacant", "owner_occupied", "tenanted", "under_handover"] = "vacant"
    handover_date: date | None = None


class UnitUpdate(BaseModel):
    unit_type_id: uuid.UUID | None = None
    floor: int | None = None
    carpet_area: Decimal | None = Field(None, ge=0)
    super_area: Decimal | None = Field(None, ge=0)
    facing: str | None = None
    status: Literal["vacant", "owner_occupied", "tenanted", "under_handover"] | None = None
    handover_date: date | None = None


class UnitOut(ORM):
    id: uuid.UUID
    project_id: uuid.UUID
    tower_id: uuid.UUID | None
    unit_number: str
    unit_type_id: uuid.UUID | None
    floor: int | None
    carpet_area: Decimal | None
    super_area: Decimal | None
    facing: str | None
    status: str
    handover_date: date | None
    tower_name: str | None = None
    unit_type_name: str | None = None


# ------------------------------------------------------------------ users & roles
class UserCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(None, max_length=32)
    password: str | None = Field(None, min_length=10, max_length=256)
    send_invite: bool = True
    role_key: str | None = None
    scope_type: Literal["company", "project", "tower", "unit"] | None = None
    scope_id: uuid.UUID | None = None
    staff_type: Literal["security", "concierge", "provider"] | None = None
    vendor_id: uuid.UUID | None = None
    service_provider_id: uuid.UUID | None = None
    skills: list[str] = []

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if v is None:
            return v
        cleaned = v.replace(" ", "").replace("-", "")
        if not cleaned.lstrip("+").isdigit():
            raise ValueError("phone must contain digits only")
        return normalize_phone(cleaned)


class UserUpdate(BaseModel):
    full_name: str | None = None
    phone: str | None = None
    is_active: bool | None = None
    preferred_locale: str | None = None


class UserOut(ORM):
    id: uuid.UUID
    full_name: str
    email: str | None
    phone: str | None
    is_active: bool
    last_login_at: datetime | None
    roles: list[GrantOut] = []


class UserCreatedOut(UserOut):
    invite_link: str | None = None


class RoleAssignmentIn(BaseModel):
    role_key: str
    scope_type: Literal["company", "project", "tower", "unit"]
    scope_id: uuid.UUID | None = None
    permission_limit: list[str] | None = None


class RoleIn(BaseModel):
    key: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=2, max_length=100)
    description: str | None = None
    default_scope_type: Literal["company", "project", "tower", "unit"] = "project"
    shell: Literal["owner", "manager", "resident", "technician", "gate", "desk"] = "manager"
    permissions: list[str]


class RoleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    permissions: list[str] | None = None
    shell: Literal["owner", "manager", "resident", "technician", "gate", "desk"] | None = None


class RoleOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str | None
    is_system: bool
    default_scope_type: str
    shell: str
    permissions: list[str]


class PermissionOut(ORM):
    key: str
    group: str
    description: str


class VendorIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    contact_name: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    services: list[str] = []
    contract_status: Literal["active", "expired", "suspended"] = "active"
    kyc_status: Literal["pending", "verified", "rejected"] = "pending"
    rating: Decimal | None = Field(None, ge=0, le=5)
    is_active: bool = True
    is_in_house: bool = False
    is_individual: bool = False

    @model_validator(mode="after")
    def _person_is_in_house(self) -> VendorIn:
        if self.is_individual:
            self.is_in_house = True
        return self


class VendorUpdate(BaseModel):
    name: str | None = None
    contact_name: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    services: list[str] | None = None
    contract_status: Literal["active", "expired", "suspended"] | None = None
    kyc_status: Literal["pending", "verified", "rejected"] | None = None
    rating: Decimal | None = Field(None, ge=0, le=5)
    is_active: bool | None = None


class VendorOut(ORM):
    id: uuid.UUID
    name: str
    contact_name: str | None
    phone: str | None
    email: str | None
    services: list[str]
    contract_status: str
    kyc_status: str
    rating: Decimal | None
    is_active: bool
    is_in_house: bool
    is_individual: bool


class StaffOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    project_id: uuid.UUID
    staff_type: str
    skills: list[str]
    vendor_id: uuid.UUID | None
    is_active: bool
    open_jobs: int = 0


# ------------------------------------------------------------------ occupancy
class OwnershipIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr | None = None
    phone: str | None = None
    user_id: uuid.UUID | None = None
    share_percent: Decimal | None = Field(None, ge=0, le=100)
    is_primary: bool = True
    resides: bool = True
    from_date: date
    send_invite: bool = True


class OwnershipOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    user_id: uuid.UUID
    share_percent: Decimal | None
    is_primary: bool
    resides: bool
    from_date: date
    to_date: date | None
    full_name: str | None = None
    phone: str | None = None
    email: str | None = None
    login: str | None = None


class TenancyIn(BaseModel):
    unit_id: uuid.UUID
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr | None = None
    phone: str | None = None
    lease_start: date
    lease_end: date | None = None
    granted_permissions: list[str] | None = None
    send_invite: bool = True


class TenancyOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    tenant_user_id: uuid.UUID
    lease_start: date
    lease_end: date | None
    status: str
    granted_permissions: list[str] | None
    approval_id: uuid.UUID | None
    tenant_name: str | None = None
    phone: str | None = None
    email: str | None = None
    login: str | None = None


class HouseholdMemberIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    relation: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    member_type: Literal["family", "other"] = "family"
    create_login: bool = False
    delegated_permissions: list[str] | None = None


class HouseholdMemberUpdate(BaseModel):
    relation: str | None = None
    phone: str | None = None
    delegated_permissions: list[str] | None = None


class HouseholdMemberOut(BaseModel):
    id: uuid.UUID
    household_id: uuid.UUID
    user_id: uuid.UUID | None
    full_name: str
    relation: str | None
    phone: str | None
    email: str | None
    member_type: str
    delegated_permissions: list[str] | None
    is_active: bool
    from_date: date
    to_date: date | None
    login: str = "none"


class HouseholdOut(BaseModel):
    id: uuid.UUID
    unit_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    primary_user_id: uuid.UUID | None
    active_from: date
    active_to: date | None
    emergency_contacts: list[dict[str, Any]]
    members: list[HouseholdMemberOut]


class HouseholdUpdate(BaseModel):
    name: str | None = None
    emergency_contacts: list[dict[str, str]] | None = None


class MoveEventIn(BaseModel):
    unit_id: uuid.UUID
    event_type: Literal["move_in", "move_out"]
    scheduled_date: date
    notes: str | None = None


class MoveEventOut(ORM):
    id: uuid.UUID
    unit_id: uuid.UUID
    project_id: uuid.UUID
    household_id: uuid.UUID | None
    event_type: str
    status: str
    scheduled_date: date
    completed_at: datetime | None
    inspection_id: uuid.UUID | None
    notes: str | None


class OccupancyOut(BaseModel):
    unit: UnitOut
    owners: list[OwnershipOut]
    tenancies: list[TenancyOut]
    household: HouseholdOut | None
    move_events: list[MoveEventOut]


# ------------------------------------------------------------------ system
class AuditOut(ORM):
    id: int
    created_at: datetime
    actor_id: uuid.UUID | None
    actor_type: str
    action: str
    entity_type: str
    entity_id: str | None
    project_id: uuid.UUID | None
    changes: dict[str, Any] | None


class AttachmentOut(ORM):
    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    purpose: str
    scan_status: str
    created_at: datetime


class SignedUrlOut(BaseModel):
    url: str
    expires_in: int
    filename: str


class NotificationOut(ORM):
    id: uuid.UUID
    category: str
    title: str
    body: str | None
    link: str | None
    priority: str
    read_at: datetime | None
    created_at: datetime


class NotificationPrefsIn(BaseModel):
    channels: dict[str, list[Literal["in_app", "email", "sms", "whatsapp", "push"]]] = {}
    quiet_hours_start: str | None = Field(None, pattern=r"^\d{2}:\d{2}$")
    quiet_hours_end: str | None = Field(None, pattern=r"^\d{2}:\d{2}$")


class ApprovalOut(ORM):
    id: uuid.UUID
    action_type: str
    title: str
    params: dict[str, Any]
    params_hash: str
    project_id: uuid.UUID | None
    unit_id: uuid.UUID | None
    requested_by: uuid.UUID | None
    approver_user_id: uuid.UUID | None = None
    required_permission: str
    status: str
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    expires_at: datetime | None
    entity_type: str | None
    entity_id: uuid.UUID | None
    execution_result: dict[str, Any] | None
    amount: Decimal | None
    created_at: datetime
    requested_by_name: str | None = None
    can_decide: bool = False


class ApprovalDecisionIn(BaseModel):
    note: str | None = Field(None, max_length=1000)
    params_hash: str | None = None


class DataRequestIn(BaseModel):
    request_type: Literal["export", "deletion"]
    notes: str | None = Field(None, max_length=2000)


class DataRequestOut(ORM):
    id: uuid.UUID
    request_type: str
    status: str
    notes: str | None
    created_at: datetime
    completed_at: datetime | None


class ConsentIn(BaseModel):
    consent_type: Literal["directory_listing", "marketing_notices"]
    granted: bool
