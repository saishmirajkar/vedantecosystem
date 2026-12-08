"""Household management API."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.scope import AccessContext
from app.modules.household import service
from app.modules.household.models import HomeAppliance, HouseholdReminder, Pet, Vehicle
from app.modules.household.schemas import (
    ApplianceIn,
    ApplianceUpdate,
    DocType,
    DomesticStaffIn,
    DomesticStaffLinkUpdate,
    PetIn,
    PetOut,
    PetUpdate,
    ReminderIn,
    ReminderOut,
    ServicedIn,
    VehicleIn,
    VehicleOut,
    VehicleUpdate,
)

router = APIRouter(tags=["household"])


def _reminder_out(r: HouseholdReminder) -> dict:
    o = ReminderOut.model_validate(r)
    if o.notes and o.notes.startswith("pet:"):  # internal link of auto-reminders to a pet
        o.notes = None
    return o.model_dump(mode="json")


@router.get("/household/overview")
def household_overview(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.my_households(db, ctx)


# ------------------------------------------------------------------ domestic staff
@router.get("/domestic-staff")
def list_staff(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_domestic_staff(db, ctx, unit_id)


@router.post("/domestic-staff", status_code=201)
def add_staff(data: DomesticStaffIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.add_domestic_staff(db, ctx, data)


@router.patch("/domestic-staff/links/{link_id}")
def update_staff_link(link_id: uuid.UUID, data: DomesticStaffLinkUpdate, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    return service.update_staff_link(db, ctx, link_id, data)


@router.post("/domestic-staff/links/{link_id}/{action}")
def staff_action(link_id: uuid.UUID, action: str, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    from app.core.errors import NotFound

    if action not in ("suspend", "resume", "revoke"):
        raise NotFound()
    return service.staff_link_action(db, ctx, link_id, action)


@router.get("/domestic-staff/links/{link_id}/attendance")
def staff_attendance(link_id: uuid.UUID, month: str | None = None, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.attendance(db, ctx, link_id, month)


# ------------------------------------------------------------------ vehicles
@router.get("/vehicles", response_model=list[VehicleOut])
def list_vehicles(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return service.list_owned(db, ctx, Vehicle, unit_id)


@router.post("/vehicles", response_model=VehicleOut, status_code=201)
def add_vehicle(data: VehicleIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.add_vehicle(db, ctx, data)


@router.get("/vehicles/lookup")
def lookup_vehicle(project_id: uuid.UUID, registration: str = Query(min_length=3, max_length=32),
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.lookup_vehicle(db, ctx, project_id, registration)


@router.patch("/vehicles/{vehicle_id}", response_model=VehicleOut)
def update_vehicle(vehicle_id: uuid.UUID, data: VehicleUpdate, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.update_vehicle(db, ctx, vehicle_id, data)


@router.delete("/vehicles/{vehicle_id}", status_code=204)
def remove_vehicle(vehicle_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.remove_vehicle(db, ctx, vehicle_id)
    return Response(status_code=204)


# ------------------------------------------------------------------ pets
@router.get("/pets", response_model=list[PetOut])
def list_pets(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_owned(db, ctx, Pet, unit_id)


@router.post("/pets", response_model=PetOut, status_code=201)
def add_pet(data: PetIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.add_pet(db, ctx, data)


@router.patch("/pets/{pet_id}", response_model=PetOut)
def update_pet(pet_id: uuid.UUID, data: PetUpdate, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return service.update_pet(db, ctx, pet_id, data)


# ------------------------------------------------------------------ appliances
@router.get("/appliances")
def list_appliances(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return [service.appliance_out(db, a) for a in service.list_owned(db, ctx, HomeAppliance, unit_id)]


@router.post("/appliances", status_code=201)
def add_appliance(data: ApplianceIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.appliance_out(db, service.add_appliance(db, ctx, data))


@router.patch("/appliances/{appliance_id}")
def update_appliance(appliance_id: uuid.UUID, data: ApplianceUpdate, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.appliance_out(db, service.update_appliance(db, ctx, appliance_id, data))


@router.post("/appliances/{appliance_id}/serviced")
def appliance_serviced(appliance_id: uuid.UUID, data: ServicedIn, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return service.appliance_out(db, service.appliance_serviced(db, ctx, appliance_id, data.service_date))


# ------------------------------------------------------------------ reminders
@router.get("/household-reminders")
def list_reminders(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return [_reminder_out(r) for r in service.list_owned(db, ctx, HouseholdReminder, unit_id)]


@router.post("/household-reminders", status_code=201)
def add_reminder(data: ReminderIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _reminder_out(service.add_reminder(db, ctx, data))


@router.post("/household-reminders/{reminder_id}/done")
def reminder_done(reminder_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _reminder_out(service.reminder_action(db, ctx, reminder_id, "done"))


@router.post("/household-reminders/{reminder_id}/dismiss")
def reminder_dismiss(reminder_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _reminder_out(service.reminder_action(db, ctx, reminder_id, "dismiss"))


# ------------------------------------------------------------------ documents
@router.get("/household-documents")
def list_documents(unit_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.list_documents(db, ctx, unit_id)


@router.post("/household-documents", status_code=201)
async def upload_document(file: UploadFile = File(...), unit_id: uuid.UUID = Form(...),
                          title: str = Form(..., min_length=2, max_length=200), doc_type: DocType = Form(...),
                          visibility: str = Form("household"), expires_on: date | None = Form(None),
                          ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    data = await file.read()
    d = service.upload_document(db, ctx, unit_id=unit_id, title=title, doc_type=doc_type, visibility=visibility,
                                expires_on=expires_on, data=data, filename=file.filename or "document",
                                content_type=file.content_type or "application/octet-stream")
    from app.modules.platform_core.models import Attachment

    return service.document_out(d, db.get(Attachment, d.attachment_id))


@router.get("/household-documents/{doc_id}/download")
def download_document(doc_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.document_download(db, ctx, doc_id)


@router.delete("/household-documents/{doc_id}", status_code=204)
def delete_document(doc_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.delete_document(db, ctx, doc_id)
    return Response(status_code=204)


# ------------------------------------------------------------------ overview
@router.get("/household/summary")
def household_summary(unit_id: uuid.UUID, month: str | None = None, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    return service.monthly_summary(db, ctx, unit_id, month)


@router.get("/household/calendar")
def household_calendar(unit_id: uuid.UUID, start: date, end: date, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return service.household_calendar(db, ctx, unit_id, start, end)
