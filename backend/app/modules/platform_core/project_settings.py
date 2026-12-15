"""Typed per-project configuration stored in `projects.settings` (JSONB). Defaults apply for missing keys."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.platform_core.rbac_defaults import DELEGABLE_PERMISSIONS

HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class LateFeeSettings(BaseModel):
    enabled: bool = False
    fee_type: Literal["flat", "percent"] = "percent"
    value: Decimal = Field(Decimal("2.00"), ge=0)  # percent of overdue amount, or flat amount
    grace_days: int = Field(0, ge=0, le=365)


class BillingSettings(BaseModel):
    cycle_frequency: Literal["monthly", "quarterly", "annual"] = "monthly"
    due_days: int = Field(10, ge=0, le=120)
    adhoc_billing_mode: Literal["per_order", "consolidated"] = "per_order"
    late_fee: LateFeeSettings = LateFeeSettings()
    #: Restrict amenity booking when dues are overdue. OFF by default (see SECURITY_ARCHITECTURE.md §6).
    overdue_amenity_restriction: bool = False
    overdue_restriction_min_amount: Decimal = Field(Decimal("0"), ge=0)
    reminder_days_before_due: int = Field(3, ge=0, le=60)


class PropertySettings(BaseModel):
    manager_approval_threshold: Decimal = Field(Decimal("10000"), ge=0)
    owner_approval_threshold: Decimal = Field(Decimal("100000"), ge=0)
    auto_close_days: int = Field(3, ge=0, le=60)
    business_start: str = Field("09:00", pattern=HHMM)
    business_end: str = Field("18:00", pattern=HHMM)
    workdays: list[int] = [0, 1, 2, 3, 4, 5]
    holidays: list[str] = []
    #: escalation after breach: level 1 facility managers, level 2 and above the developer owner;
    #: minutes after resolution breach
    escalation_minutes: list[int] = [0, 1440]
    meter_anomaly_factor: Decimal = Field(Decimal("3.0"), gt=1)

    @field_validator("workdays")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("Weekdays are 0 (Mon) to 6 (Sun)")
        return sorted(set(v))


class CommunitySettings(BaseModel):
    visitor_default_window_start: str = Field("17:00", pattern=HHMM)
    visitor_default_window_end: str = Field("22:00", pattern=HHMM)
    walkin_approval_timeout_minutes: int = Field(5, ge=1, le=60)
    gate_code_digits: int = Field(6, ge=4, le=8)
    poll_default_basis: Literal["unit", "resident"] = "unit"
    overstay_grace_minutes: int = Field(60, ge=0)
    emergency_number: str = "112"


class ServicesSettings(BaseModel):
    subscription_horizon_days: int = Field(7, ge=1, le=31)


class ProjectSettings(BaseModel):
    timezone: str | None = None  # falls back to company timezone
    billing: BillingSettings = BillingSettings()
    property: PropertySettings = PropertySettings()
    community: CommunitySettings = CommunitySettings()
    services: ServicesSettings = ServicesSettings()
    tenant_max_permissions: list[str] = Field(default_factory=lambda: sorted(DELEGABLE_PERMISSIONS))
    retention_visitor_days: int = Field(180, ge=1, le=3650)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None:
            from zoneinfo import ZoneInfo

            try:
                ZoneInfo(v)
            except Exception as exc:  # noqa: BLE001
                raise ValueError("Unknown timezone") from exc
        return v

    @field_validator("tenant_max_permissions")
    @classmethod
    def _tenant_perms(cls, v: list[str]) -> list[str]:
        bad = set(v) - DELEGABLE_PERMISSIONS
        if bad:
            raise ValueError(f"Not delegable: {sorted(bad)}")
        return sorted(set(v))


def load_settings(raw: dict | None) -> ProjectSettings:
    return ProjectSettings.model_validate(raw or {})
