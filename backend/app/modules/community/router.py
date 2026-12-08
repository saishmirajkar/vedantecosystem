"""Community management API: amenities, bookings, visitors & gate, notices, polls, events, incidents, directory."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import NotFound
from app.core.idempotency import run_idempotent
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import PageParams, paginate
from app.modules.community import gate_service as gate
from app.modules.community import service
from app.modules.community.models import Amenity, CommunityIncident, DirectoryProfile, EmergencyContact, VisitorPass
from app.modules.community.schemas import (
    AmenityIn,
    AmenityOut,
    AmenityUpdate,
    BookingCancelIn,
    BookingIn,
    DirectoryProfileIn,
    EmergencyContactIn,
    EmergencyContactOut,
    EventIn,
    EventOut,
    GateDecisionIn,
    GateEntryIn,
    GateVerifyIn,
    IncidentIn,
    IncidentOut,
    IncidentTransitionIn,
    NoticeIn,
    NoticeOut,
    PollIn,
    RsvpIn,
    VisitorPassIn,
    VoteIn,
)

router = APIRouter(tags=["community"])


# ------------------------------------------------------------------ amenities
@router.get("/amenities", response_model=list[AmenityOut])
def list_amenities(project_id: uuid.UUID | None = None, include_inactive: bool = False,
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(Amenity).where(ctx.clause(Amenity, "view_community"))
    if project_id:
        stmt = stmt.where(Amenity.project_id == project_id)
    if not include_inactive:
        stmt = stmt.where(Amenity.is_active.is_(True))
    rows = db.execute(stmt.order_by(Amenity.name)).scalars().all()
    # tower-restricted amenities are shown to that tower's residents and to staff
    return [a for a in rows if a.tower_id is None or ctx.can("view_community", project_id=a.project_id,
                                                               tower_id=a.tower_id)]


@router.post("/amenities", response_model=AmenityOut, status_code=201)
def create_amenity(data: AmenityIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_amenity(db, ctx, data)


@router.patch("/amenities/{amenity_id}", response_model=AmenityOut)
def update_amenity(amenity_id: uuid.UUID, data: AmenityUpdate, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.update_amenity(db, ctx, amenity_id, data)


@router.get("/amenities/{amenity_id}/availability")
def amenity_availability(amenity_id: uuid.UUID, date: date = Query(...), ctx: AccessContext = Depends(get_ctx),
                         db: Session = Depends(get_db)):
    return service.availability(db, ctx, amenity_id, date)


# ------------------------------------------------------------------ bookings
@router.get("/amenity-bookings")
def list_bookings(project_id: uuid.UUID | None = None, amenity_id: uuid.UUID | None = None,
                  unit_id: uuid.UUID | None = None, status: str | None = None, upcoming: bool = False,
                  page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.bookings_stmt(db, ctx, project_id=project_id, amenity_id=amenity_id, unit_id=unit_id,
                                 status=status, upcoming=upcoming)
    return paginate(db, stmt, page, lambda b: service.booking_out(db, b))


@router.post("/amenity-bookings", status_code=201)
def create_booking(data: BookingIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.booking_out(db, service.create_booking(db, ctx, data)))


@router.post("/amenity-bookings/{booking_id}/cancel")
def cancel_booking(booking_id: uuid.UUID, data: BookingCancelIn, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.booking_out(db, service.cancel_booking(db, ctx, booking_id, data.reason))


@router.post("/amenity-bookings/{booking_id}/{action}")
def booking_action(booking_id: uuid.UUID, action: str, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    mapping = {"check-in": "check_in", "complete": "complete", "no-show": "no_show"}
    if action not in mapping:
        raise NotFound()
    return service.booking_out(db, service.booking_staff_action(db, ctx, booking_id, mapping[action]))


# ------------------------------------------------------------------ visitor passes
@router.get("/visitor-passes")
def list_passes(unit_id: uuid.UUID | None = None, active_only: bool = True, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    return [gate.pass_out(db, ctx, p) for p in gate.my_passes(db, ctx, unit_id, active_only)]


@router.post("/visitor-passes", status_code=201)
def create_pass(data: VisitorPassIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: gate.pass_out(db, ctx, gate.create_pass(db, ctx, data), reveal_secret=True))


@router.get("/visitor-passes/{pass_id}")
def get_pass(pass_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = db.get(VisitorPass, pass_id)
    if p is None or p.unit_id not in ctx.unit_ids_for("approve_visitor"):
        raise NotFound()
    # code/QR token are shown only to the unit's residents, who share them with their guest
    return gate.pass_out(db, ctx, p, reveal_secret=p.status == "active")


@router.post("/visitor-passes/{pass_id}/revoke")
def revoke_pass(pass_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.pass_out(db, ctx, gate.revoke_pass(db, ctx, pass_id))


# ------------------------------------------------------------------ gate console
@router.post("/gate/verify")
def gate_verify(data: GateVerifyIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.verify(db, ctx, data.project_id, data.code, data.token)


@router.get("/gate/expected")
def gate_expected(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return [gate.pass_out(db, ctx, p) for p in gate.expected_today(db, ctx, project_id)]


@router.get("/gate/active")
def gate_active(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.active_inside(db, ctx, project_id)


@router.post("/gate/entries", status_code=201)
def gate_log_entry(data: GateEntryIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: gate.entry_out(db, ctx, gate.log_entry(db, ctx, data)))


@router.get("/gate/entries")
def gate_entries(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None,
                 since: datetime | None = None, page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    stmt = gate.logs_stmt(ctx, project_id=project_id, unit_id=unit_id, since=since)
    return paginate(db, stmt, page, lambda e: gate.entry_out(db, ctx, e))


@router.get("/gate/entries/{entry_id}")
def gate_entry(entry_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.entry_out(db, ctx, gate.get_entry_visible(db, ctx, entry_id))


@router.post("/gate/entries/{entry_id}/decision")
def gate_resident_decision(entry_id: uuid.UUID, data: GateDecisionIn, ctx: AccessContext = Depends(get_ctx),
                           db: Session = Depends(get_db)):
    return gate.entry_out(db, ctx, gate.resident_decision(db, ctx, entry_id, data))


@router.post("/gate/entries/{entry_id}/phone-decision")
def gate_phone_decision(entry_id: uuid.UUID, data: GateDecisionIn, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return gate.entry_out(db, ctx, gate.phone_decision(db, ctx, entry_id, data))


@router.post("/gate/entries/{entry_id}/exit")
def gate_exit(entry_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.entry_out(db, ctx, gate.mark_exit(db, ctx, entry_id))


@router.post("/gate/entries/{entry_id}/collected")
def gate_collected(entry_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return gate.entry_out(db, ctx, gate.mark_collected(db, ctx, entry_id))


# ------------------------------------------------------------------ notices
@router.get("/notices")
def list_notices(project_id: uuid.UUID | None = None, include_all: bool = False,
                 ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_notices(db, ctx, project_id, include_all)


@router.post("/notices", response_model=NoticeOut, status_code=201)
def create_notice(data: NoticeIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_notice(db, ctx, data)


@router.post("/notices/{notice_id}/read", status_code=204)
def read_notice(notice_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.mark_notice_read(db, ctx, notice_id)
    return Response(status_code=204)


@router.get("/notices/{notice_id}/reads")
def notice_reads(notice_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.notice_reads(db, ctx, notice_id)


# ------------------------------------------------------------------ polls
@router.get("/polls")
def list_polls(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return service.list_polls(db, ctx, project_id)


@router.post("/polls", status_code=201)
def create_poll(data: PollIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = service.create_poll(db, ctx, data)
    return service.poll_results(db, ctx, p.id)


@router.post("/polls/{poll_id}/vote", status_code=201)
def vote(poll_id: uuid.UUID, data: VoteIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.vote(db, ctx, poll_id, data)


@router.get("/polls/{poll_id}/results")
def poll_results(poll_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.poll_results(db, ctx, poll_id)


@router.post("/polls/{poll_id}/close")
def close_poll(poll_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = service.close_poll(db, ctx, poll_id)
    return service.poll_results(db, ctx, p.id)


# ------------------------------------------------------------------ events
@router.get("/events")
def list_events(project_id: uuid.UUID | None = None, upcoming: bool = True, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    return service.list_events(db, ctx, project_id, upcoming)


@router.post("/events", response_model=EventOut, status_code=201)
def create_event(data: EventIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_event(db, ctx, data)


@router.post("/events/{event_id}/rsvp")
def rsvp(event_id: uuid.UUID, data: RsvpIn, request: Request, ctx: AccessContext = Depends(get_ctx),
         db: Session = Depends(get_db)):
    def _do():
        r = service.rsvp(db, ctx, event_id, data)
        return {"event_id": r.event_id, "unit_id": r.unit_id, "response": r.response, "attendees": r.attendees,
                "charged": r.charged_at is not None}
    return run_idempotent(db, request, ctx.user_id, data, _do, status_code=200)


@router.post("/events/{event_id}/cancel", response_model=EventOut)
def cancel_event(event_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.cancel_event(db, ctx, event_id)


# ------------------------------------------------------------------ incidents
@router.get("/incidents")
def list_incidents(project_id: uuid.UUID | None = None, status: str | None = None, page: PageParams = Depends(),
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.incidents_stmt(db, ctx, project_id, status)
    return paginate(db, stmt, page, lambda i: IncidentOut.model_validate(i).model_dump(mode="json"))


@router.post("/incidents", response_model=IncidentOut, status_code=201)
def report_incident(data: IncidentIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.report_incident(db, ctx, data)


@router.get("/incidents/{incident_id}", response_model=IncidentOut)
def get_incident(incident_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    inc = db.execute(service.incidents_stmt(db, ctx).where(CommunityIncident.id == incident_id)).scalar_one_or_none()
    if inc is None:
        raise NotFound()
    return inc


@router.post("/incidents/{incident_id}/transition", response_model=IncidentOut)
def transition_incident(incident_id: uuid.UUID, data: IncidentTransitionIn, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return service.transition_incident(db, ctx, incident_id, data)


# ------------------------------------------------------------------ emergency contacts & directory
@router.get("/emergency-contacts", response_model=list[EmergencyContactOut])
def list_emergency_contacts(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx),
                            db: Session = Depends(get_db)):
    if not ctx.can("view_community", project_id=project_id):
        raise NotFound()
    return db.execute(select(EmergencyContact).where(EmergencyContact.project_id == project_id)
                      .order_by(EmergencyContact.sort_order, EmergencyContact.name)).scalars().all()


@router.post("/emergency-contacts", response_model=EmergencyContactOut, status_code=201)
def create_emergency_contact(data: EmergencyContactIn, ctx: AccessContext = Depends(get_ctx),
                             db: Session = Depends(get_db)):
    return service.create_emergency_contact(db, ctx, data)


@router.delete("/emergency-contacts/{contact_id}", status_code=204)
def delete_emergency_contact(contact_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx),
                             db: Session = Depends(get_db)):
    c = get_scoped_or_404(db, ctx, EmergencyContact, contact_id, "view_community")
    ctx.require_on("manage_incidents", c)
    db.delete(c)
    return Response(status_code=204)


@router.get("/directory/profile")
def get_directory_profile(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx),
                          db: Session = Depends(get_db)):
    p = db.execute(select(DirectoryProfile).where(DirectoryProfile.user_id == ctx.user_id,
                                                  DirectoryProfile.project_id == project_id)).scalar_one_or_none()
    if p is None:
        return {"project_id": project_id, "show_name": False, "show_unit": False, "show_profession": False,
                "profession": None, "bio": None}
    return {"project_id": p.project_id, "show_name": p.show_name, "show_unit": p.show_unit,
            "show_profession": p.show_profession, "profession": p.profession, "bio": p.bio}


@router.put("/directory/profile")
def put_directory_profile(data: DirectoryProfileIn, ctx: AccessContext = Depends(get_ctx),
                          db: Session = Depends(get_db)):
    service.save_directory_profile(db, ctx, data)
    return get_directory_profile(data.project_id, ctx, db)


@router.get("/directory")
def get_directory(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.directory(db, ctx, project_id)
