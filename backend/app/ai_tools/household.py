"""Household Management toolset: profile, domestic staff, vehicles, appliances, reminders and summaries.

Document contents are never read by tools; only metadata (title, type, expiry) is available, and only to members who
may see the vault.
"""

from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from typing import Any, Literal

from pydantic import Field

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolKind, ToolResult, metric_card, record_card, table_card
from app.ai_tools.common import NoInput, StrictIn, pick, today_for
from app.core.errors import NotFound
from app.core.scope import AccessContext
from app.modules.household import service as svc
from app.modules.household.models import DomesticStaffUnitLink, HomeAppliance, HouseholdReminder, Vehicle
from app.modules.household.schemas import DomesticStaffIn, ReminderIn
from app.modules.platform_core.models import Unit

STAFF_COLS = ["full_name", "staff_role", "status", "working_days", "start_time", "end_time"]


# ===================================================================================================== READ


def get_household_profile(tctx: ToolContext, a: NoInput) -> ToolResult:
    rows = svc.my_households(tctx.db, tctx.access)
    unit = tctx.maybe_unit("view_household")
    if unit:
        rows = [r for r in rows if r["unit_id"] == unit.id] or rows
    data = [{"unit_number": r["unit_number"], "household": r["household_name"], "counts": r["counts"]} for r in rows]
    return ToolResult(ok=True, summary=f"{len(data)} household(s)", data=data,
                      cards=[record_card(f"Household · {r['unit_number']}", {"household": r["household"],
                                                                              **r["counts"]}, link="/household")
                             for r in data])


def get_domestic_staff(tctx: ToolContext, a: NoInput) -> ToolResult:
    unit = tctx.maybe_unit("view_household_private")
    rows = svc.list_domestic_staff(tctx.db, tctx.access, unit.id if unit else None)
    data = [pick(r, STAFF_COLS + ["link_id", "other_households"]) for r in rows]
    return ToolResult(ok=True, summary=f"{len(data)} domestic staff linked", data=data,
                      cards=[table_card("Domestic staff", data, STAFF_COLS, link="/household/staff")])


class AttendanceIn(StrictIn):
    staff_name: str = Field(description="Name (or part) of the domestic staff member")
    month: str | None = Field(None, description="YYYY-MM; defaults to the current month")


def get_staff_attendance(tctx: ToolContext, a: AttendanceIn) -> ToolResult:
    unit = tctx.maybe_unit("view_household_private")
    staff = [r for r in svc.list_domestic_staff(tctx.db, tctx.access, unit.id if unit else None)
             if a.staff_name.strip().lower() in r["full_name"].lower()]
    if not staff:
        raise NotFound()
    if len(staff) > 1:
        return ToolResult.fail("Several staff match: " + ", ".join(s["full_name"] for s in staff) + ". Ask which.")
    att = svc.attendance(tctx.db, tctx.access, uuid.UUID(str(staff[0]["link_id"])), a.month)
    data = pick(att, ["month", "present_days", "scheduled_days", "absent_days", "days"])
    return ToolResult(ok=True, label="calculated",
                      summary=f"{staff[0]['full_name']}: present {att['present_days']} of {att['scheduled_days']} "
                              f"scheduled days in {att['month']} (from gate entries)",
                      data=data, cards=[metric_card(f"Attendance · {staff[0]['full_name']} · {att['month']}",
                                                    pick(att, ["present_days", "scheduled_days", "absent_days"]))])


def get_vehicles_and_parking(tctx: ToolContext, a: NoInput) -> ToolResult:
    unit = tctx.maybe_unit("view_household")
    vs = svc.list_owned(tctx.db, tctx.access, Vehicle, unit.id if unit else None)
    rows = [{"id": str(v.id), "registration_number": v.registration_number, "vehicle_type": v.vehicle_type,
             "make_model": v.make_model, "color": v.color, "parking_slot_assigned": v.parking_slot_id is not None}
            for v in vs]
    return ToolResult(ok=True, summary=f"{len(rows)} registered vehicles", data=rows,
                      cards=[table_card("Vehicles", rows, ["registration_number", "vehicle_type", "make_model",
                                                           "parking_slot_assigned"], link="/household/vehicles")])


def get_appliances(tctx: ToolContext, a: NoInput) -> ToolResult:
    unit = tctx.maybe_unit("view_household")
    cols = ["appliance_type", "brand", "warranty_end", "warranty_active", "next_service_date", "location"]
    rows = [pick(svc.appliance_out(tctx.db, x), cols + ["id"])
            for x in svc.list_owned(tctx.db, tctx.access, HomeAppliance, unit.id if unit else None)]
    return ToolResult(ok=True, summary=f"{len(rows)} appliances", data=rows,
                      cards=[table_card("Appliances", rows, cols, link="/household/appliances")])


class RemindersIn(StrictIn):
    days: int = Field(30, ge=1, le=365)


def get_upcoming_household_reminders(tctx: ToolContext, a: RemindersIn) -> ToolResult:
    unit = tctx.maybe_unit("view_household")
    limit = today_for(tctx) + timedelta(days=a.days)
    rows = [{"id": str(r.id), "title": r.title, "type": r.reminder_type, "due_date": r.due_date,
             "recurrence": r.recurrence}
            for r in svc.list_owned(tctx.db, tctx.access, HouseholdReminder, unit.id if unit else None)
            if r.due_date <= limit]
    return ToolResult(ok=True, summary=f"{len(rows)} reminders due within {a.days} days", data=rows,
                      cards=[table_card("Upcoming reminders", rows, ["title", "type", "due_date", "recurrence"],
                                        link="/household/reminders")])


class MonthIn(StrictIn):
    month: str | None = Field(None, description="YYYY-MM; defaults to the current month")


def generate_household_summary(tctx: ToolContext, a: MonthIn) -> ToolResult:
    unit = tctx.unit("view_household")
    s = svc.monthly_summary(tctx.db, tctx.access, unit.id, a.month)
    return ToolResult(ok=True, label="calculated", summary=f"Household summary for {unit.unit_number}, {s['month']}",
                      data=s, cards=[metric_card(f"Household · {s['month']}", {
                          "delivered_spend": s["services"]["delivered_spend"],
                          "amenity_bookings": s.get("amenity_bookings"),
                          **{f"visitors_{k}": v for k, v in (s.get("visitors") or {}).items()}},
                          link="/household")])


# ===================================================================================================== DRAFTS


class ReminderDraftIn(StrictIn):
    title: str = Field(min_length=2, max_length=200)
    due_date: date
    reminder_type: Literal["custom", "insurance", "subscription", "maintenance", "bill", "document", "health"] = \
        "custom"
    recurrence: Literal["none", "monthly", "quarterly", "yearly", "custom"] = "none"
    interval_days: int | None = Field(None, ge=1, le=3650)
    notify_days_before: int = Field(2, ge=0, le=60)
    notes: str | None = Field(None, max_length=2000, description="Never put ID, card or account numbers here")


def _prepare_reminder(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = ReminderIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    svc._require(ctx, unit, "manage_household", "view_household")
    return Prepared(params=data.model_dump(mode="json"),
                    summary=f"Add reminder '{data.title}' on {data.due_date:%d %b %Y}"
                    + ("" if data.recurrence == "none" else f", repeating {data.recurrence}"),
                    preview={"unit": unit.unit_number, "title": data.title, "due_date": data.due_date,
                             "recurrence": data.recurrence, "notify_days_before": data.notify_days_before})


def _execute_reminder(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    r = svc.add_reminder(db, ctx, ReminderIn.model_validate(p))
    return Executed("household_reminder", r.id, {"title": r.title, "due_date": r.due_date.isoformat()},
                    message="Reminder added")


def create_household_reminder_draft(tctx: ToolContext, a: ReminderDraftIn) -> ToolResult:
    unit = tctx.unit("manage_household")
    return create_draft(tctx, "household.add_reminder", {"unit_id": str(unit.id), **a.model_dump(mode="json")})


class StaffDraftIn(StrictIn):
    full_name: str = Field(min_length=2, max_length=200)
    staff_role: Literal["maid", "cook", "driver", "nanny", "attendant", "cleaner", "other"]
    phone: str | None = Field(None, max_length=32)
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5], description="0=Monday..6=Sunday")
    start_time: time | None = None
    end_time: time | None = None


def _prepare_staff(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = DomesticStaffIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    svc._require(ctx, unit, "manage_domestic_staff", "view_household_private")
    days = ", ".join(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d] for d in data.working_days)
    hours = f" {data.start_time:%H:%M}-{data.end_time:%H:%M}" if data.start_time and data.end_time else ""
    return Prepared(params=data.model_dump(mode="json"),
                    summary=f"Add {data.full_name} ({data.staff_role}) to {unit.unit_number}, {days}{hours}, with a "
                            f"staff gate pass",
                    preview={"name": data.full_name, "role": data.staff_role, "working_days": days,
                             "hours": hours.strip() or None, "unit": unit.unit_number, "gate_pass": "issued on confirm"})


def _execute_staff(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    out = svc.add_domestic_staff(db, ctx, DomesticStaffIn.model_validate(p))
    return Executed("domestic_staff_link", uuid.UUID(str(out["link_id"])),
                    pick(out, ["full_name", "staff_role", "status", "gate_code", "other_households"]),
                    message=f"{out['full_name']} added")


def add_domestic_staff_draft(tctx: ToolContext, a: StaffDraftIn) -> ToolResult:
    unit = tctx.unit("manage_domestic_staff")
    return create_draft(tctx, "household.add_domestic_staff", {"unit_id": str(unit.id), **a.model_dump(mode="json")})


class RevokeIn(StrictIn):
    staff_name: str = Field(description="Name of the domestic staff member")
    action: Literal["suspend", "revoke"] = Field("revoke", description="suspend = temporary, revoke = permanent")


def _prepare_revoke(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    link = db.get(DomesticStaffUnitLink, uuid.UUID(p["link_id"]))
    if link is None:
        raise NotFound()
    unit = db.get(Unit, link.unit_id)
    svc._require(ctx, unit, "manage_domestic_staff", "view_household_private")
    verb = "Suspend" if p["action"] == "suspend" else "Revoke"
    return Prepared(params={"link_id": str(link.id), "action": p["action"]},
                    summary=f"{verb} gate access for {link.staff.full_name} at {unit.unit_number}",
                    preview={"name": link.staff.full_name, "action": p["action"], "current_status": link.status})


def _execute_revoke(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    out = svc.staff_link_action(db, ctx, uuid.UUID(p["link_id"]), p["action"])
    return Executed("domestic_staff_link", uuid.UUID(p["link_id"]), pick(out, ["full_name", "status"]),
                    message=f"Access {out['status']}")


def revoke_staff_access_draft(tctx: ToolContext, a: RevokeIn) -> ToolResult:
    unit = tctx.maybe_unit("manage_domestic_staff")
    matches = [r for r in svc.list_domestic_staff(tctx.db, tctx.access, unit.id if unit else None)
               if a.staff_name.strip().lower() in r["full_name"].lower() and r["status"] in ("active", "suspended")]
    if not matches:
        raise NotFound()
    if len(matches) > 1:
        return ToolResult.fail("Several staff match: " + ", ".join(m["full_name"] for m in matches) + ". Ask which.")
    return create_draft(tctx, "household.staff_access", {"link_id": str(matches[0]["link_id"]), "action": a.action})


register_action(ActionSpec("household.add_reminder", "household", "manage_household", "Household reminder",
                           _prepare_reminder, _execute_reminder, link="/household/reminders"))
register_action(ActionSpec("household.add_domestic_staff", "household", "manage_domestic_staff",
                           "Add domestic staff", _prepare_staff, _execute_staff, link="/household/staff"))
register_action(ActionSpec("household.staff_access", "household", "manage_domestic_staff", "Staff gate access",
                           _prepare_revoke, _execute_revoke, link="/household/staff"))

R, D = ToolKind.READ, ToolKind.DRAFT
TOOLS: list[AITool] = [
    AITool("get_household_profile", "The user's household(s): unit, household name and counts of members, staff, "
           "vehicles, pets, appliances.", R, "view_household", NoInput, get_household_profile,
           ("household", "family", "members", "profile")),
    AITool("get_domestic_staff", "Domestic staff linked to the household with schedule and access status.", R,
           "view_household_private", NoInput, get_domestic_staff, ("maid", "cook", "driver", "nanny", "staff",
                                                                    "help")),
    AITool("get_staff_attendance", "Monthly attendance of a domestic staff member, derived from gate entries.", R,
           "view_household_private", AttendanceIn, get_staff_attendance),
    AITool("get_vehicles_and_parking", "Registered vehicles of the household and whether a parking slot is "
           "assigned.", R, "view_household", NoInput, get_vehicles_and_parking, ("vehicle", "car", "parking", "bike")),
    AITool("get_appliances", "Home appliances with warranty and next service date.", R, "view_household", NoInput,
           get_appliances, ("appliance", "warranty", "ac ", "fridge", "washing machine")),
    AITool("get_upcoming_household_reminders", "Household reminders due within N days.", R, "view_household",
           RemindersIn, get_upcoming_household_reminders, ("reminder", "due", "renew", "expir")),
    AITool("generate_household_summary", "Monthly household summary: service spend, visitors, bookings.", R,
           "view_household", MonthIn, generate_household_summary, ("summary", "this month", "spend")),
    AITool("create_household_reminder_draft", "Prepare a household reminder. DRAFT only.", D, "manage_household",
           ReminderDraftIn, create_household_reminder_draft),
    AITool("add_domestic_staff_draft", "Prepare adding a domestic staff member with a staff gate pass. DRAFT only. "
           "Never ask for or store ID document numbers.", D, "manage_domestic_staff", StaffDraftIn,
           add_domestic_staff_draft),
    AITool("revoke_staff_access_draft", "Prepare suspending or revoking a domestic staff member's gate access. DRAFT "
           "only.", D, "manage_domestic_staff", RevokeIn, revoke_staff_access_draft),
]

