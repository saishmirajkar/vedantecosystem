"""Lifestyle Concierge toolset: services, requests, quotes and the staff queue.

The agent never claims a booking was made: requests are fulfilled by people, and only a `fulfilled` record with a
reference counts as done.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field
from sqlalchemy import func, select

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolError, ToolKind, ToolResult, record_card, table_card
from app.ai_tools.common import NoInput, StrictIn, pick, resolve_ref
from app.core.errors import NotFound
from app.core.scope import AccessContext
from app.modules.concierge import service as svc
from app.modules.concierge.models import ConciergeQuote, ConciergeRequest, ConciergeRequestType
from app.modules.concierge.schemas import QuoteAcceptIn, RequestIn
from app.modules.platform_core.models import Unit

REQ_COLS = ["number", "service", "status", "created_at", "due_at", "fulfilment_reference"]


def _row(d: dict[str, Any]) -> dict[str, Any]:
    return pick(d, REQ_COLS + ["id", "fulfilled_at", "decline_reason", "charged", "overdue"]) | {
        "service": d["request_type"]["name"]}


# ===================================================================================================== READ


def list_concierge_services(tctx: ToolContext, a: NoInput) -> ToolResult:
    unit = tctx.maybe_unit("create_concierge_request")
    project_id = unit.project_id if unit else tctx.project("view_projects").id
    svc.ensure_defaults(tctx.db)
    types = svc.list_types(tctx.db, tctx.access, project_id)
    rows = [{"id": str(t["id"]), "code": t["code"], "name": t["name"], "pricing_model": t["pricing_model"],
             "price_estimate": t.get("price_estimate"), "service_fee": t.get("service_fee"),
             "fields": [{"key": f["key"], "label": f.get("label"), "type": f.get("type", "text"),
                         "required": bool(f.get("required")), "options": f.get("options")}
                        for f in t.get("fields_schema") or []]} for t in types]
    return ToolResult(ok=True, summary=f"{len(rows)} concierge services", data=rows,
                      cards=[table_card("Concierge services", rows, ["name", "pricing_model", "price_estimate"],
                                        link="/concierge")])


def get_my_concierge_requests(tctx: ToolContext, a: NoInput) -> ToolResult:
    stmt = svc.requests_stmt(tctx.db, tctx.access).where(
        ConciergeRequest.requested_by == tctx.access.user_id).order_by(ConciergeRequest.created_at.desc()).limit(20)
    rows = [_row(svc.request_out(tctx.db, r, False)) for r in tctx.db.execute(stmt).scalars()]
    return ToolResult(ok=True, summary=f"{len(rows)} concierge requests", data=rows,
                      cards=[table_card("My concierge requests", rows, REQ_COLS[:5], link="/concierge/requests")])


class RefIn(StrictIn):
    reference: str = Field(description="Request number (e.g. CR-ALPHA-000004) or id")


def get_concierge_request_status(tctx: ToolContext, a: RefIn) -> ToolResult:
    rid = resolve_ref(tctx.db, ConciergeRequest, a.reference, number_col=ConciergeRequest.number)
    d = svc.request_detail(tctx.db, tctx.access, rid)
    data = _row(d) | {"details": d.get("details"), "quotes": [pick(q, ["version", "total", "status", "valid_until",
                                                                       "scope_description"])
                                                              for q in d.get("quotes", [])],
                      "timeline": [pick(e, ["to", "note", "at"]) for e in d.get("events", [])][-8:]}
    return ToolResult(ok=True, summary=f"{d['number']} ({d['request_type']['name']}) is {d['status']}", data=data,
                      cards=[record_card(f"{d['number']} · {d['request_type']['name']}",
                                         pick(data, ["status", "due_at", "fulfilment_reference", "fulfilled_at"]),
                                         link=f"/concierge/requests/{d['id']}", entity_type="concierge_request",
                                         entity_id=d["id"])])


def get_pending_quotes(tctx: ToolContext, a: NoInput) -> ToolResult:
    stmt = select(ConciergeQuote, ConciergeRequest).join(ConciergeRequest, ConciergeRequest.id ==
                                                         ConciergeQuote.request_id).where(
        ConciergeQuote.status == "sent", ConciergeRequest.status == "quoted",
        ConciergeRequest.id.in_(svc.requests_stmt(tctx.db, tctx.access).with_only_columns(ConciergeRequest.id)))
    rows = [{"quote_id": str(q.id), "request_number": r.number, "version": q.version, "amount": q.amount,
             "service_fee": q.service_fee, "tax": q.tax_amount, "total": q.total, "valid_until": q.valid_until,
             "scope": q.scope_description} for q, r in tctx.db.execute(stmt).all()]
    return ToolResult(ok=True, summary=f"{len(rows)} quotes awaiting the user's decision", data=rows,
                      cards=[table_card("Quotes awaiting you", rows, ["request_number", "total", "valid_until",
                                                                      "scope"], link="/concierge/requests")])


def get_concierge_queue(tctx: ToolContext, a: NoInput) -> ToolResult:
    stmt = svc.requests_stmt(tctx.db, tctx.access).where(
        tctx.access.clause(ConciergeRequest, svc.STAFF), ConciergeRequest.status.in_(svc.OPEN_STATES)
    ).order_by(ConciergeRequest.due_at.nulls_last()).limit(30)
    rows = []
    for r in tctx.db.execute(stmt).scalars():
        out = svc.request_out(tctx.db, r, True)
        rows.append(_row(out) | {"unit_number": out["unit_number"]})
    overdue = sum(1 for r in rows if r.get("overdue"))
    by_status = dict(tctx.db.execute(select(ConciergeRequest.status, func.count()).where(
        tctx.access.clause(ConciergeRequest, svc.STAFF), ConciergeRequest.status.in_(svc.OPEN_STATES))
        .group_by(ConciergeRequest.status)).all())
    return ToolResult(ok=True, summary=f"{len(rows)} open concierge requests, {overdue} past SLA",
                      data={"by_status": by_status, "requests": rows},
                      cards=[table_card("Concierge queue", rows, ["number", "service", "unit_number", "status",
                                                                  "due_at", "overdue"], link="/desk/concierge")])


# ===================================================================================================== DRAFTS


class DetailValue(StrictIn):
    field: str = Field(description="Field key from list_concierge_services")
    value: str | float | bool


class RequestDraftIn(StrictIn):
    service_code: str = Field(description="Service code from list_concierge_services, e.g. travel_booking")
    details: list[DetailValue] = Field(default_factory=list, max_length=30)
    notes: str | None = Field(None, max_length=2000, description="Never include card or bank numbers")
    preferred_at: datetime | None = None


def _prepare_request(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = RequestIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    if unit is None:
        raise NotFound()
    ctx.require("create_concierge_request", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    t = db.get(ConciergeRequestType, data.request_type_id)
    if t is None or not t.is_active or (t.project_id and t.project_id != unit.project_id):
        raise ToolError("That service is not available in this project.")
    details = svc.validate_details(t.fields_schema or [], data.details)
    params = data.model_dump(mode="json") | {"details": details}
    price = {"fixed": f"fixed price {svc.fixed_total(t)} incl. tax", "free": "no charge",
             "quote": "priced by quote (you approve the quote before work starts)",
             "pass_through": f"actual cost plus a service fee of {t.service_fee}"}.get(t.pricing_model, "")
    if t.pricing_model == "fixed":
        params["expected_fee"] = str(svc.fixed_total(t))
    return Prepared(params=params, summary=f"Request {t.name} for {unit.unit_number} ({price})",
                    preview={"service": t.name, "unit": unit.unit_number, "details": details, "pricing": price,
                             "preferred_at": data.preferred_at, "notes": data.notes})


def _execute_request(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    r = svc.create_request(db, ctx, RequestIn.model_validate(p))
    return Executed("concierge_request", r.id, {"number": r.number, "status": r.status},
                    message=f"Concierge request {r.number} submitted; the desk will handle it")


def create_concierge_request_draft(tctx: ToolContext, a: RequestDraftIn) -> ToolResult:
    unit = tctx.unit("create_concierge_request")
    svc.ensure_defaults(tctx.db)
    t = tctx.db.execute(select(ConciergeRequestType).where(
        ConciergeRequestType.code == a.service_code, ConciergeRequestType.is_active.is_(True),
        (ConciergeRequestType.project_id == unit.project_id) | ConciergeRequestType.project_id.is_(None))
        .order_by(ConciergeRequestType.project_id.nulls_last())).scalars().first()
    if t is None:
        raise ToolError(f"No concierge service '{a.service_code}'. Use list_concierge_services.")
    return create_draft(tctx, "concierge.create_request", {
        "unit_id": str(unit.id), "request_type_id": str(t.id), "details": {d.field: d.value for d in a.details},
        "notes": a.notes, "preferred_at": a.preferred_at})


class QuoteIn(StrictIn):
    quote_id: uuid.UUID = Field(description="quote_id from get_pending_quotes")


def _prepare_accept(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    q = db.get(ConciergeQuote, uuid.UUID(p["quote_id"]))
    if q is None:
        raise NotFound()
    r = db.execute(svc.requests_stmt(db, ctx).where(ConciergeRequest.id == q.request_id)).scalar_one_or_none()
    if r is None or not ctx.can("create_concierge_request", project_id=r.project_id, unit_id=r.unit_id):
        raise NotFound()
    if q.status != "sent" or r.status != "quoted":
        raise ToolError("That quote is no longer open.")
    return Prepared(params={"quote_id": str(q.id), "params_hash": q.params_hash},
                    summary=f"Accept quote v{q.version} for {r.number}: total {q.total}",
                    preview={"request": r.number, "scope": q.scope_description, "amount": q.amount,
                             "service_fee": q.service_fee, "tax": q.tax_amount, "total": q.total,
                             "valid_until": q.valid_until, "charged": "after the request is fulfilled"})


def _execute_accept(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    q = svc.accept_quote(db, ctx, uuid.UUID(p["quote_id"]), QuoteAcceptIn(params_hash=p["params_hash"]))
    return Executed("concierge_quote", q.id, {"status": q.status, "total": str(q.total)}, message="Quote accepted")


def approve_quote_draft(tctx: ToolContext, a: QuoteIn) -> ToolResult:
    return create_draft(tctx, "concierge.accept_quote", {"quote_id": str(a.quote_id)})


register_action(ActionSpec("concierge.create_request", "concierge", "create_concierge_request", "Concierge request",
                           _prepare_request, _execute_request, link="/concierge/requests/{id}"))
register_action(ActionSpec("concierge.accept_quote", "concierge", "create_concierge_request", "Accept quote",
                           _prepare_accept, _execute_accept, link="/concierge/requests"))

R, D = ToolKind.READ, ToolKind.DRAFT
TOOLS: list[AITool] = [
    AITool("list_concierge_services", "Concierge services available to the user with pricing model and the detail "
           "fields each request needs.", R, "view_projects", NoInput, list_concierge_services,
           ("concierge", "travel", "ticket", "restaurant", "courier", "gift", "book a")),
    AITool("get_my_concierge_requests", "The user's concierge requests and their status.", R,
           "create_concierge_request", NoInput, get_my_concierge_requests, ("my request", "concierge request")),
    AITool("get_concierge_request_status", "Status, quotes and timeline of one concierge request.", R,
           "view_projects", RefIn, get_concierge_request_status),
    AITool("get_pending_quotes", "Quotes awaiting the user's acceptance.", R, "create_concierge_request", NoInput,
           get_pending_quotes, ("quote", "quotation")),
    AITool("get_concierge_queue", "Staff queue: open concierge requests by due time, with SLA status.", R,
           "fulfil_concierge_request", NoInput, get_concierge_queue, ("queue", "pending request", "briefing")),
    AITool("create_concierge_request_draft", "Prepare a concierge request. DRAFT only; staff fulfil it later — never "
           "say anything is booked.", D, "create_concierge_request", RequestDraftIn, create_concierge_request_draft),
    AITool("approve_quote_draft", "Prepare acceptance of a quote. DRAFT only; the charge is posted after fulfilment.",
           D, "create_concierge_request", QuoteIn, approve_quote_draft),
]

