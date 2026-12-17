"""Small shared utilities: sequences, pagination, money, time, masking."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from fastapi import Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

T = TypeVar("T")

# ------------------------------------------------------------------ sequences


def next_number(db: Session, key: str, prefix: str, width: int = 6) -> str:
    """Atomic human-readable document number, e.g. SR-000042."""
    value = db.execute(
        text("INSERT INTO document_sequences(key, value) VALUES (:k, 1) "
             "ON CONFLICT (key) DO UPDATE SET value = document_sequences.value + 1 RETURNING value"),
        {"k": key},
    ).scalar_one()
    return f"{prefix}-{value:0{width}d}"


# ------------------------------------------------------------------ pagination


class PageParams:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)):
        self.page = page
        self.page_size = page_size


def paginate(db: Session, stmt, params: PageParams, mapper=None) -> dict[str, Any]:
    total = db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()
    rows = db.execute(stmt.limit(params.page_size).offset((params.page - 1) * params.page_size)).scalars().all()
    items = [mapper(r) for r in rows] if mapper else rows
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size,
            "pages": max(1, math.ceil(total / params.page_size))}


# ------------------------------------------------------------------ money

TWO = Decimal("0.01")


def money(v: Any) -> Decimal:
    return Decimal(str(v or 0)).quantize(TWO, rounding=ROUND_HALF_UP)


def tax_of(amount: Decimal, rate: Decimal | None) -> Decimal:
    return money(Decimal(amount) * Decimal(rate or 0) / Decimal(100))


# ------------------------------------------------------------------ time


def utcnow() -> datetime:
    return datetime.now(UTC)


def tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def local_today(tz_name: str | None) -> date:
    return datetime.now(tz(tz_name)).date()


def local_dt(d: date, t: time, tz_name: str | None) -> datetime:
    return datetime.combine(d, t, tzinfo=tz(tz_name))


def add_business_minutes(start: datetime, minutes: int, *, tz_name: str, business_start: time, business_end: time,
                         workdays: set[int], holidays: set[date]) -> datetime:
    """Add `minutes` of business time (Mon=0..Sun=6 in `workdays`, skipping holidays) to `start`."""
    zone = tz(tz_name)
    cur = start.astimezone(zone)
    remaining = minutes
    for _ in range(3660):  # hard bound: ~10 years of days
        day_start = datetime.combine(cur.date(), business_start, tzinfo=zone)
        day_end = datetime.combine(cur.date(), business_end, tzinfo=zone)
        is_workday = cur.weekday() in workdays and cur.date() not in holidays
        if is_workday and cur < day_end:
            if cur < day_start:
                cur = day_start
            available = int((day_end - cur).total_seconds() // 60)
            if remaining <= available:
                return (cur + timedelta(minutes=remaining)).astimezone(UTC)
            remaining -= available
        cur = datetime.combine(cur.date() + timedelta(days=1), business_start, tzinfo=zone)
    return (cur + timedelta(minutes=remaining)).astimezone(UTC)


# ------------------------------------------------------------------ phone numbers


def normalize_phone(phone: str | None) -> str | None:
    """'98765 43210' -> '+919876543210' (with the default prefix); spaces, dashes and brackets removed."""
    if not phone:
        return None
    from app.core.config import get_settings

    s = "".join(c for c in phone.strip() if c not in " -()")
    if s.startswith("00"):
        s = "+" + s[2:]
    prefix = get_settings().default_phone_prefix
    if prefix and s.isdigit() and (len(s) == 10 or (len(s) == 11 and s.startswith("0"))):
        s = prefix + s[-10:]
    return s or None


# ------------------------------------------------------------------ masking

def mask_phone(phone: str | None) -> str | None:
    """'+919876543210' -> '+91•••••••210'."""
    if not phone:
        return phone
    s = phone.strip()
    head = s[:3] if s.startswith("+") else ""
    digits = [c for c in s[len(head):] if c.isdigit()]
    if len(digits) <= 3:
        return head + "•" * len(digits)
    return head + "•" * (len(digits) - 3) + "".join(digits[-3:])


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return email
    local, domain = email.split("@", 1)
    return f"{local[:1]}•••@{domain}"
