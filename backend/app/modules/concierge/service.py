"""Lifestyle concierge: request types with dynamic fields, partners (internal), requests, quotes, fulfilment, billing.

Lifecycle: submitted -> acknowledged -> [quoted -> accepted] -> in_progress -> fulfilled -> completed (rated);
declined / cancelled end it. Nothing is billed until fulfilment, and only an amount the resident confirmed:
* fixed-price types: the fee echoed as `expected_fee` at submission;
* quote / pass_through types: the quote the resident accepted (bound to its `params_hash`).
Pass-through amounts (e.g. a ticket bought on the resident's behalf) carry no tax; tax applies to the service fee.
Request contents are visible to the requester, to unit members holding `view_household_private`, and to concierge
staff of the project. Partner identities are internal.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.security import params_hash
from app.core.utils import local_today, money, next_number, tax_of, utcnow
from app.modules.billing import service as billing
from app.modules.billing.service import FeeChanged, check_fee
from app.modules.concierge.models import (
    ConciergePartner,
    ConciergeQuote,
    ConciergeRequest,
    ConciergeRequestEvent,
    ConciergeRequestType,
)
from app.modules.concierge.schemas import (
    AssignIn,
    ConfirmIn,
    FulfilIn,
    PartnerIn,
    QuoteAcceptIn,
    QuoteIn,
    RequestIn,
    RequestTypeIn,
    RequestTypeUpdate,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Attachment, Project, Unit
from app.modules.platform_core.recipients import unit_residents, users_with_permission
from app.modules.platform_core.service import project_timezone

STAFF = "fulfil_concierge_request"
CATALOG = "manage_concierge_catalog"
OPEN_STATES = ("submitted", "acknowledged", "quoted", "accepted", "in_progress")

DEFAULT_TYPES: list[dict[str, Any]] = [
    {"code": "travel_booking", "name": "Travel booking", "pricing_model": "pass_through", "service_fee": "250",
     "sla_minutes": 480, "icon": "plane", "fields_schema": [
         {"key": "from_city", "label": "From", "required": True}, {"key": "to_city", "label": "To", "required": True},
         {"key": "travel_date", "label": "Travel date", "type": "date", "required": True},
         {"key": "travellers", "label": "Travellers", "type": "number", "required": True},
         {"key": "mode", "label": "Mode", "type": "select", "options": ["flight", "train", "bus"]}]},
    {"code": "event_tickets", "name": "Event tickets", "pricing_model": "pass_through", "service_fee": "100",
     "sla_minutes": 480, "icon": "ticket", "fields_schema": [
         {"key": "event", "label": "Event", "required": True},
         {"key": "tickets", "label": "Tickets", "type": "number", "required": True}]},
    {"code": "restaurant_reservation", "name": "Restaurant reservation", "pricing_model": "free", "sla_minutes": 120,
     "icon": "utensils", "fields_schema": [
         {"key": "restaurant", "label": "Restaurant or cuisine", "required": True},
         {"key": "guests", "label": "Guests", "type": "number", "required": True},
         {"key": "time", "label": "Date & time", "type": "datetime", "required": True}]},
    {"code": "courier_pickup", "name": "Courier pickup", "pricing_model": "fixed", "fixed_fee": "150",
     "sla_minutes": 240, "icon": "package", "fields_schema": [
         {"key": "destination", "label": "Destination city", "required": True},
         {"key": "weight_kg", "label": "Approx. weight (kg)", "type": "number"}]},
    {"code": "gift_delivery", "name": "Gifts & flowers", "pricing_model": "quote", "service_fee": "100",
     "sla_minutes": 480, "icon": "gift", "fields_schema": [
         {"key": "occasion", "label": "Occasion"}, {"key": "budget", "label": "Budget", "type": "number"},
         {"key": "deliver_on", "label": "Deliver on", "type": "date", "required": True}]},
    {"code": "general_assistance", "name": "Anything else", "pricing_model": "quote", "sla_minutes": 480,
     "icon": "sparkles", "fields_schema": []},
]


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


# ===================================================================================================== catalog


def ensure_defaults(db: Session) -> None:
    existing = set(db.execute(select(ConciergeRequestType.code).where(ConciergeRequestType.project_id.is_(None)))
                   .scalars())
    for t in DEFAULT_TYPES:
        if t["code"] not in existing:
            db.add(ConciergeRequestType(**{k: (Decimal(v) if k in ("fixed_fee", "service_fee") else v)
                                           for k, v in t.items()}))
    db.flush()


def _require_type_manager(ctx: AccessContext, project_id: uuid.UUID | None) -> None:
    if project_id is None:
        if not any(g.scope_type == "company" and CATALOG in g.permissions for g in ctx.grants):
            raise Forbidden("Company-wide services need a company-level catalog manager")
    else:
        ctx.require(CATALOG, project_id=project_id, visible_perm="view_projects")


def create_type(db: Session, ctx: AccessContext, data: RequestTypeIn) -> ConciergeRequestType:
    _require_type_manager(ctx, data.project_id)
    ensure_defaults(db)
    if db.execute(select(ConciergeRequestType.id).where(
            ConciergeRequestType.code == data.code, or_(ConciergeRequestType.project_id == data.project_id,
                                                        ConciergeRequestType.project_id.is_(None)))).first():
        raise Conflict("A service with this code already exists")
    t = ConciergeRequestType(**data.model_dump(mode="python", exclude={"fields_schema"}),
                             fields_schema=[f.model_dump() for f in data.fields_schema], created_by=ctx.user_id)
    db.add(t)
    db.flush()
    audit(db, ctx, "concierge_type.created", "concierge_request_type", t.id, project_id=t.project_id,
          changes={"code": t.code, "pricing": t.pricing_model})
    return t


def update_type(db: Session, ctx: AccessContext, type_id: uuid.UUID, data: RequestTypeUpdate) -> ConciergeRequestType:
    t = db.get(ConciergeRequestType, type_id)
    if t is None:
        raise NotFound()
    _require_type_manager(ctx, t.project_id)
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(t, k, [f.model_dump() for f in data.fields_schema] if k == "fields_schema" else v)
    if t.pricing_model == "fixed" and t.fixed_fee + t.service_fee <= 0:
        raise ValidationFailed("A fixed-price service needs a fee")
    audit(db, ctx, "concierge_type.updated", "concierge_request_type", t.id, project_id=t.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return t


def fixed_total(t: ConciergeRequestType) -> Decimal:
    base = money(t.fixed_fee + t.service_fee)
    return money(base + tax_of(base, t.tax_rate))


def list_types(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, include_inactive: bool = False
               ) -> list[dict[str, Any]]:
    from app.modules.concierge.schemas import RequestTypeOut

    ensure_defaults(db)
    stmt = select(ConciergeRequestType)
    if project_id:
        if not (ctx.can("create_concierge_request", project_id=project_id) or ctx.can(STAFF, project_id=project_id)
                or ctx.can(CATALOG, project_id=project_id)):
            raise NotFound()
        stmt = stmt.where(or_(ConciergeRequestType.project_id.is_(None), ConciergeRequestType.project_id == project_id))
    elif not ctx.has_permission_anywhere(CATALOG):
        raise ValidationFailed("project_id is required")
    if not include_inactive:
        stmt = stmt.where(ConciergeRequestType.is_active.is_(True))
    out = []
    for t in db.execute(stmt.order_by(ConciergeRequestType.name)).scalars():
        o = RequestTypeOut.model_validate(t)
        o.price_estimate = fixed_total(t) if t.pricing_model == "fixed" else None
        out.append(o.model_dump(mode="json"))
    return out


def create_partner(db: Session, ctx: AccessContext, data: PartnerIn) -> ConciergePartner:
    ctx.require_anywhere(CATALOG)
    p = ConciergePartner(**data.model_dump(), created_by=ctx.user_id)
    db.add(p)
    db.flush()
    audit(db, ctx, "concierge_partner.created", "concierge_partner", p.id, changes={"name": p.name})
    return p


def list_partners(db: Session, ctx: AccessContext) -> list[ConciergePartner]:
    if not (ctx.has_permission_anywhere(CATALOG) or ctx.has_permission_anywhere(STAFF)):
        raise Forbidden()
    return list(db.execute(select(ConciergePartner).where(ConciergePartner.is_active.is_(True))
                           .order_by(ConciergePartner.name)).scalars())


# ===================================================================================================== requests


def validate_details(fields: list[dict[str, Any]], details: dict[str, Any]) -> dict[str, Any]:
    """Validate free-form details against the type's field schema; unknown keys are rejected."""
    spec = {f["key"]: f for f in fields}
    unknown = set(details) - set(spec)
    if unknown and spec:
        raise ValidationFailed(f"Unknown fields: {sorted(unknown)}")
    if not spec:  # free-form types accept a short description only
        if set(details) - {"description"}:
            raise ValidationFailed("Describe the request in 'description'")
        spec = {"description": {"key": "description", "label": "Description", "type": "text", "required": False,
                                "max_length": 2000}}
    clean: dict[str, Any] = {}
    for key, f in spec.items():
        v = details.get(key)
        if v in (None, ""):
            if f.get("required"):
                raise ValidationFailed(f"{f['label']} is required", details={"field": key})
            continue
        t = f.get("type", "text")
        try:
            if t == "number":
                v = str(Decimal(str(v)))
                if Decimal(v) < 0:
                    raise ValueError
            elif t == "date":
                v = date.fromisoformat(str(v)).isoformat()
            elif t == "datetime":
                v = datetime.fromisoformat(str(v)).isoformat()
            elif t == "boolean":
                if not isinstance(v, bool):
                    raise ValueError
            elif t == "select":
                if v not in f.get("options", []):
                    raise ValueError
            else:
                v = str(v).strip()
                if len(v) > int(f.get("max_length", 500)):
                    raise ValueError
        except (ValueError, InvalidOperation) as e:
            raise ValidationFailed(f"{f['label']} is not valid", details={"field": key}) from e
        clean[key] = v
    return clean


def _event(db: Session, r: ConciergeRequest, frm: str | None, to: str, actor: uuid.UUID | None,
           note: str | None = None) -> None:
    db.add(ConciergeRequestEvent(request_id=r.id, project_id=r.project_id, from_status=frm, to_status=to,
                                 actor_id=actor, note=note))


def _set_status(db: Session, ctx: AccessContext, r: ConciergeRequest, to: str, note: str | None = None) -> None:
    frm = r.status
    r.status = to
    _event(db, r, frm, to, ctx.user_id, note)


def create_request(db: Session, ctx: AccessContext, data: RequestIn) -> ConciergeRequest:
    unit = _unit(db, data.unit_id)
    ctx.require("create_concierge_request", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    t = db.get(ConciergeRequestType, data.request_type_id)
    if t is None or not t.is_active or (t.project_id is not None and t.project_id != unit.project_id):
        raise ValidationFailed("This service is not available in your project")
    details = validate_details(t.fields_schema or [], data.details)
    if t.pricing_model == "fixed":
        check_fee(data.expected_fee, fixed_total(t), t.name)
    if data.preferred_at and data.preferred_at < utcnow():
        raise ValidationFailed("The preferred time is in the past")
    code = db.execute(select(Project.code).where(Project.id == unit.project_id)).scalar_one()
    r = ConciergeRequest(number=next_number(db, f"cr:{code}", f"CR-{code}"), project_id=unit.project_id,
                         unit_id=unit.id, requested_by=ctx.user_id, request_type_id=t.id, details=details,
                         notes=data.notes, preferred_at=data.preferred_at, status="submitted",
                         due_at=utcnow() + timedelta(minutes=t.sla_minutes), created_by=ctx.user_id)
    db.add(r)
    db.flush()
    _event(db, r, None, "submitted", ctx.user_id)
    notify(db, users_with_permission(db, STAFF, project_id=unit.project_id, include_company=False),
           title=f"New concierge request {r.number}: {t.name}", category="concierge", project_id=unit.project_id,
           link=f"/desk/concierge/{r.id}", entity_type="concierge_request", entity_id=r.id)
    audit(db, ctx, "concierge_request.submitted", "concierge_request", r.id, project_id=r.project_id,
          changes={"type": t.code, "fee_confirmed": str(data.expected_fee) if data.expected_fee else None})
    return r


def requests_stmt(db: Session, ctx: AccessContext):
    private_units = list(ctx.unit_ids_for("view_household_private"))
    return select(ConciergeRequest).where(or_(
        ctx.clause(ConciergeRequest, STAFF), ctx.clause(ConciergeRequest, CATALOG),
        ConciergeRequest.requested_by == ctx.user_id, ConciergeRequest.unit_id.in_(private_units)))


def _get(db: Session, ctx: AccessContext, request_id: uuid.UUID, lock: bool = True) -> ConciergeRequest:
    stmt = requests_stmt(db, ctx).where(ConciergeRequest.id == request_id)
    if lock:
        stmt = stmt.with_for_update(of=ConciergeRequest)
    r = db.execute(stmt).scalar_one_or_none()
    if r is None:
        raise NotFound()
    return r


def _is_staff(ctx: AccessContext, r: ConciergeRequest) -> bool:
    return ctx.can(STAFF, project_id=r.project_id) or ctx.can(CATALOG, project_id=r.project_id)


def _is_resident(ctx: AccessContext, r: ConciergeRequest) -> bool:
    return r.requested_by == ctx.user_id or (
        r.unit_id in ctx.unit_ids_for("create_concierge_request")
        and r.unit_id in ctx.unit_ids_for("view_household_private"))


def _require_staff(ctx: AccessContext, r: ConciergeRequest) -> None:
    if not _is_staff(ctx, r):
        raise Forbidden()


def _tell_resident(db: Session, r: ConciergeRequest, title: str, body: str = "", priority: str = "normal") -> None:
    recipients = set(unit_residents(db, r.unit_id, "view_household_private"))
    if r.requested_by:
        recipients.add(r.requested_by)
    notify(db, list(recipients), title=title, body=body, category="concierge", project_id=r.project_id,
           link=f"/concierge/{r.id}", priority=priority, entity_type="concierge_request", entity_id=r.id)


def assign(db: Session, ctx: AccessContext, request_id: uuid.UUID, data: AssignIn) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    if r.status not in OPEN_STATES:
        raise InvalidTransition(f"Request is {r.status}")
    if data.assigned_to and data.assigned_to not in users_with_permission(db, STAFF, project_id=r.project_id):
        raise ValidationFailed("The assignee does not handle concierge requests in this project")
    if data.partner_id:
        p = db.get(ConciergePartner, data.partner_id)
        if p is None or not p.is_active:
            raise ValidationFailed("Unknown partner")
    r.assigned_to, r.partner_id = data.assigned_to or r.assigned_to, data.partner_id or r.partner_id
    _event(db, r, r.status, r.status, ctx.user_id, "assigned")
    audit(db, ctx, "concierge_request.assigned", "concierge_request", r.id, project_id=r.project_id,
          changes={"assigned_to": data.assigned_to, "partner_id": data.partner_id})
    return r


def acknowledge(db: Session, ctx: AccessContext, request_id: uuid.UUID, note: str | None) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    if r.status != "submitted":
        raise InvalidTransition(f"Request is {r.status}")
    _set_status(db, ctx, r, "acknowledged", note)
    r.assigned_to = r.assigned_to or ctx.user_id
    _tell_resident(db, r, f"{r.number} acknowledged", note or "")
    return r


def start(db: Session, ctx: AccessContext, request_id: uuid.UUID, note: str | None) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    model = r.request_type.pricing_model
    allowed = ("accepted",) if model in ("quote", "pass_through") else ("submitted", "acknowledged")
    if r.status not in allowed:
        raise InvalidTransition("A quote must be accepted first" if model in ("quote", "pass_through")
                                and r.status in ("submitted", "acknowledged", "quoted") else f"Request is {r.status}")
    _set_status(db, ctx, r, "in_progress", note)
    r.assigned_to = r.assigned_to or ctx.user_id
    return r


def decline(db: Session, ctx: AccessContext, request_id: uuid.UUID, note: str | None) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    if r.status not in OPEN_STATES:
        raise InvalidTransition(f"Request is {r.status}")
    if not note:
        raise ValidationFailed("Tell the resident why the request is declined")
    _set_status(db, ctx, r, "declined", note)
    r.decline_reason = note[:255]
    _supersede_quotes(db, r, "declined")
    _tell_resident(db, r, f"{r.number} could not be arranged", note, priority="high")
    return r


def cancel(db: Session, ctx: AccessContext, request_id: uuid.UUID, note: str | None) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    staff, resident = _is_staff(ctx, r), _is_resident(ctx, r)
    if not (staff or resident):
        raise Forbidden()
    if r.status not in OPEN_STATES:
        raise InvalidTransition(f"Request is {r.status}")
    if not staff and r.status == "in_progress":
        raise InvalidTransition("Work has started; ask the concierge desk to cancel")
    _set_status(db, ctx, r, "cancelled", note)
    _supersede_quotes(db, r, "superseded")
    if not resident:
        _tell_resident(db, r, f"{r.number} cancelled", note or "", priority="high")
    audit(db, ctx, "concierge_request.cancelled", "concierge_request", r.id, project_id=r.project_id)
    return r


def fulfil(db: Session, ctx: AccessContext, request_id: uuid.UUID, data: FulfilIn) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    if r.status != "in_progress":
        raise InvalidTransition(f"Request is {r.status}")
    for aid in data.confirmation_attachment_ids:
        att = db.get(Attachment, aid)
        if att is None or att.project_id != r.project_id or att.uploaded_by != ctx.user_id:
            raise ValidationFailed("Upload confirmations as attachments for this project first")
    r.fulfilment_reference, r.fulfilment_notes = data.fulfilment_reference, data.fulfilment_notes
    r.confirmation_attachment_ids = data.confirmation_attachment_ids
    r.fulfilled_at = utcnow()
    _set_status(db, ctx, r, "fulfilled")
    charged = _charge(db, ctx, r)
    _tell_resident(db, r, f"{r.number} done: {r.request_type.name}",
                   (data.fulfilment_notes or "") + (f" Billed {charged}." if charged else ""))
    audit(db, ctx, "concierge_request.fulfilled", "concierge_request", r.id, project_id=r.project_id,
          changes={"charged": charged})
    return r


def _charge(db: Session, ctx: AccessContext, r: ConciergeRequest) -> Decimal | None:
    if r.charge_posted_at is not None:
        return None
    t = r.request_type
    lines: list[dict[str, Any]] = []
    if t.pricing_model == "fixed":
        lines.append({"description": f"{t.name} ({r.number})", "amount": t.fixed_fee + t.service_fee,
                      "tax_rate": t.tax_rate, "source_type": "concierge_request", "source_id": r.id})
    elif t.pricing_model in ("quote", "pass_through") and r.accepted_quote_id:
        q = db.get(ConciergeQuote, r.accepted_quote_id)
        lines.append({"description": f"{t.name} ({r.number})", "amount": q.amount,
                      "tax_rate": Decimal("0") if t.pricing_model == "pass_through" else t.tax_rate,
                      "source_type": "concierge_request", "source_id": r.id})
        lines.append({"description": f"Concierge service fee ({r.number})", "amount": q.service_fee,
                      "tax_rate": t.tax_rate, "source_type": "concierge_service_fee", "source_id": r.id})
    res = billing.post_charges(db, unit_id=r.unit_id, charge_code="concierge", lines=lines, actor_id=ctx.user_id)
    if res["mode"] == "none":
        return None
    r.charge_posted_at = utcnow()
    return money(res["total"])


def confirm(db: Session, ctx: AccessContext, request_id: uuid.UUID, data: ConfirmIn) -> ConciergeRequest:
    r = _get(db, ctx, request_id)
    if not _is_resident(ctx, r):
        raise Forbidden()
    if r.status != "fulfilled":
        raise InvalidTransition(f"Request is {r.status}")
    r.rating, r.confirmed_at = data.rating, utcnow()
    _set_status(db, ctx, r, "completed", data.comment)
    if r.partner_id:
        avg = db.execute(select(func.avg(ConciergeRequest.rating)).where(
            ConciergeRequest.partner_id == r.partner_id, ConciergeRequest.rating.is_not(None))).scalar_one()
        db.get(ConciergePartner, r.partner_id).rating = money(avg)
    if data.rating <= 2:
        notify(db, users_with_permission(db, CATALOG, project_id=r.project_id, include_company=False),
               title=f"Low rating ({data.rating}/5) for {r.number}", body=data.comment or "", category="concierge",
               project_id=r.project_id, priority="high", entity_type="concierge_request", entity_id=r.id)
    return r


# ===================================================================================================== quotes


def _quote_hash(q: ConciergeQuote) -> str:
    return params_hash({"request_id": str(q.request_id), "version": q.version, "amount": str(q.amount),
                        "service_fee": str(q.service_fee), "total": str(q.total),
                        "valid_until": q.valid_until.isoformat() if q.valid_until else None})


def _supersede_quotes(db: Session, r: ConciergeRequest, status: str) -> None:
    for q in db.execute(select(ConciergeQuote).where(ConciergeQuote.request_id == r.id,
                                                     ConciergeQuote.status == "sent")).scalars():
        q.status = status


def send_quote(db: Session, ctx: AccessContext, request_id: uuid.UUID, data: QuoteIn) -> ConciergeQuote:
    r = _get(db, ctx, request_id)
    _require_staff(ctx, r)
    t = r.request_type
    if t.pricing_model not in ("quote", "pass_through"):
        raise InvalidTransition(f"{t.name} is {t.pricing_model}-priced; no quote needed")
    if r.status not in ("submitted", "acknowledged", "quoted"):
        raise InvalidTransition(f"Request is {r.status}")
    today = local_today(project_timezone(db, r.project_id))
    if data.valid_until and data.valid_until < today:
        raise ValidationFailed("valid_until is in the past")
    fee = money(t.service_fee if data.service_fee is None else data.service_fee)
    amount = money(data.amount)
    taxable = fee if t.pricing_model == "pass_through" else amount + fee
    tax = tax_of(taxable, t.tax_rate)
    if amount + fee <= 0:
        raise ValidationFailed("A quote needs an amount")
    version = (db.execute(select(func.max(ConciergeQuote.version)).where(ConciergeQuote.request_id == r.id))
               .scalar_one() or 0) + 1
    _supersede_quotes(db, r, "superseded")
    q = ConciergeQuote(request_id=r.id, project_id=r.project_id, version=version, amount=amount, service_fee=fee,
                       tax_amount=money(tax), total=money(amount + fee + tax), scope_description=data.scope_description,
                       valid_until=data.valid_until or today + timedelta(days=3), status="sent", params_hash="",
                       created_by=ctx.user_id)
    q.params_hash = _quote_hash(q)
    db.add(q)
    if r.status != "quoted":
        _set_status(db, ctx, r, "quoted", f"quote v{version}")
    else:
        _event(db, r, "quoted", "quoted", ctx.user_id, f"quote v{version}")
    db.flush()
    _tell_resident(db, r, f"Quote for {r.number}: {q.total}", data.scope_description[:200], priority="high")
    audit(db, ctx, "concierge_quote.sent", "concierge_quote", q.id, project_id=r.project_id,
          changes={"version": version, "total": q.total})
    return q


def _get_quote(db: Session, ctx: AccessContext, quote_id: uuid.UUID) -> tuple[ConciergeQuote, ConciergeRequest]:
    q = db.execute(select(ConciergeQuote).where(ConciergeQuote.id == quote_id).with_for_update()).scalar_one_or_none()
    if q is None:
        raise NotFound()
    r = _get(db, ctx, q.request_id)
    if not _is_resident(ctx, r):
        raise Forbidden("Only the resident can accept or decline a quote")
    return q, r


def accept_quote(db: Session, ctx: AccessContext, quote_id: uuid.UUID, data: QuoteAcceptIn) -> ConciergeQuote:
    q, r = _get_quote(db, ctx, quote_id)
    if q.status != "sent" or r.status != "quoted":
        raise InvalidTransition("This quote is no longer open" if q.status != "sent" else f"Request is {r.status}")
    if q.valid_until and q.valid_until < local_today(project_timezone(db, r.project_id)):
        q.status = "expired"
        raise InvalidTransition("This quote has expired; ask for a new one")
    if data.params_hash and data.params_hash != q.params_hash:
        raise FeeChanged("The quote changed since you viewed it", details={"total": str(q.total)})
    if data.expected_total is not None:
        check_fee(data.expected_total, q.total, "This quote")
    q.status, q.accepted_by, q.accepted_at = "accepted", ctx.user_id, utcnow()
    r.accepted_quote_id = q.id
    _set_status(db, ctx, r, "accepted", f"quote v{q.version} accepted")
    notify(db, [r.assigned_to] if r.assigned_to else users_with_permission(db, STAFF, project_id=r.project_id,
                                                                           include_company=False),
           title=f"Quote accepted for {r.number}", category="concierge", project_id=r.project_id,
           link=f"/desk/concierge/{r.id}", entity_type="concierge_request", entity_id=r.id)
    audit(db, ctx, "concierge_quote.accepted", "concierge_quote", q.id, project_id=r.project_id,
          changes={"total": q.total, "params_hash": q.params_hash})
    return q


def decline_quote(db: Session, ctx: AccessContext, quote_id: uuid.UUID, note: str | None) -> ConciergeQuote:
    q, r = _get_quote(db, ctx, quote_id)
    if q.status != "sent":
        raise InvalidTransition("This quote is no longer open")
    q.status = "declined"
    _event(db, r, r.status, r.status, ctx.user_id, f"quote v{q.version} declined: {note or ''}".strip())
    notify(db, [r.assigned_to] if r.assigned_to else [], title=f"Quote declined for {r.number}", body=note or "",
           category="concierge", project_id=r.project_id, entity_type="concierge_request", entity_id=r.id)
    return q


def request_detail(db: Session, ctx: AccessContext, request_id: uuid.UUID) -> dict[str, Any]:
    r = _get(db, ctx, request_id, lock=False)
    staff = _is_staff(ctx, r)
    out = request_out(db, r, staff)
    out["quotes"] = [{"id": q.id, "version": q.version, "amount": q.amount, "service_fee": q.service_fee,
                      "tax_amount": q.tax_amount, "total": q.total, "scope_description": q.scope_description,
                      "valid_until": q.valid_until, "status": q.status, "params_hash": q.params_hash,
                      "accepted_at": q.accepted_at}
                     for q in db.execute(select(ConciergeQuote).where(ConciergeQuote.request_id == r.id)
                                         .order_by(ConciergeQuote.version)).scalars()]
    out["events"] = [{"from": e.from_status, "to": e.to_status, "note": e.note, "at": e.created_at}
                     for e in db.execute(select(ConciergeRequestEvent).where(
                         ConciergeRequestEvent.request_id == r.id).order_by(ConciergeRequestEvent.created_at))
                     .scalars() if staff or e.note != "assigned"]
    return out


def request_out(db: Session, r: ConciergeRequest, staff: bool) -> dict[str, Any]:
    out = {"id": r.id, "number": r.number, "project_id": r.project_id, "unit_id": r.unit_id,
           "unit_number": db.execute(select(Unit.unit_number).where(Unit.id == r.unit_id)).scalar_one_or_none(),
           "request_type": {"id": r.request_type.id, "code": r.request_type.code, "name": r.request_type.name,
                            "pricing_model": r.request_type.pricing_model},
           "details": r.details, "notes": r.notes, "preferred_at": r.preferred_at, "status": r.status,
           "due_at": r.due_at, "fulfilment_reference": r.fulfilment_reference,
           "fulfilment_notes": r.fulfilment_notes, "confirmation_attachment_ids": r.confirmation_attachment_ids,
           "fulfilled_at": r.fulfilled_at, "decline_reason": r.decline_reason, "rating": r.rating,
           "charged": r.charge_posted_at is not None, "created_at": r.created_at}
    if staff:  # internal routing data
        out.update({"assigned_to": r.assigned_to, "partner_id": r.partner_id,
                    "overdue": r.status in OPEN_STATES and r.due_at is not None and r.due_at < utcnow()})
    return out


def check_sla(db: Session) -> int:
    """Escalate open requests past their SLA once (recorded as an event)."""
    rows = db.execute(select(ConciergeRequest).where(ConciergeRequest.status.in_(("submitted", "acknowledged")),
                                                     ConciergeRequest.due_at < utcnow())).scalars().all()
    count = 0
    for r in rows:
        if db.execute(select(ConciergeRequestEvent.id).where(ConciergeRequestEvent.request_id == r.id,
                                                             ConciergeRequestEvent.note == "SLA breached")).first():
            continue
        _event(db, r, r.status, r.status, None, "SLA breached")
        notify(db, users_with_permission(db, CATALOG, project_id=r.project_id, include_company=False),
               title=f"Concierge SLA breached: {r.number}", category="concierge", project_id=r.project_id,
               priority="high", entity_type="concierge_request", entity_id=r.id)
        count += 1
    return count


def expire_quotes(db: Session) -> int:
    count = 0
    for q in db.execute(select(ConciergeQuote).where(ConciergeQuote.status == "sent")).scalars().all():
        if q.valid_until and q.valid_until < local_today(project_timezone(db, q.project_id)):
            q.status = "expired"
            count += 1
    return count
