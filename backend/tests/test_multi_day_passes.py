"""Several-day visitor passes (Vedant edition): a date range with daily hours, any number of entries within them."""

from datetime import datetime, time, timedelta

from app.core.utils import tz, utcnow
from app.modules.community import gate_service
from app.modules.community.models import VisitorPass
from app.modules.platform_core.service import project_timezone
from tests.factories import headers

API = "/api/v1"
IST = tz("Asia/Kolkata")


def _pass(days: int = 4, start: time = time(10), end: time = time(22), **kw) -> VisitorPass:
    first = datetime(2026, 12, 20, tzinfo=IST)
    return VisitorPass(status="active", single_use=False, max_uses=None, use_count=0,
                       valid_from=datetime.combine(first.date(), start, tzinfo=IST),
                       valid_until=datetime.combine((first + timedelta(days=days - 1)).date(), end, tzinfo=IST),
                       daily_start=start, daily_end=end, **kw)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, day, hh, mm, tzinfo=IST)


def test_daily_hours_are_enforced_on_every_day():
    p = _pass()
    assert gate_service._pass_problem(p, at(20, 10), IST) is None
    assert gate_service._pass_problem(p, at(21, 15, 30), IST) is None
    assert gate_service._pass_problem(p, at(23, 22), IST) is None
    refused = "Pass is valid only between 10:00 and 22:00 each day"
    assert gate_service._pass_problem(p, at(21, 9, 59), IST) == refused
    assert gate_service._pass_problem(p, at(22, 23), IST) == refused
    assert gate_service._pass_problem(p, at(19, 12), IST) == "Pass is valid from 20 Dec"
    assert gate_service._pass_problem(p, at(20, 9), IST) == refused  # first day, before opening
    assert gate_service._pass_problem(p, at(24, 12), IST) == "Pass has expired"
    # the hours are local: 05:00 UTC is 10:30 in India
    assert gate_service._pass_problem(p, datetime(2026, 12, 21, 5, 0, tzinfo=tz("UTC")), IST) is None
    assert gate_service.pass_day(p, at(22, 12), IST) == (3, 4)


def _body(world, first, last, start="00:00", end="23:59", **kw):
    return {"unit_id": str(world.ua1.id), "guest_name": "Ravi Relative", "guest_phone": "+919555500000",
            "valid_from": f"{first.isoformat()}T{start}:00+05:30", "valid_until": f"{last.isoformat()}T{end}:00+05:30",
            "daily_start": start, "daily_end": end, **kw}


def _today(db, world):
    return utcnow().astimezone(tz(project_timezone(db, world.pa.id))).date()


def test_resident_creates_a_several_day_pass(client, db, world):
    today = _today(db, world)
    r = client.post(f"{API}/visitor-passes", headers=headers(world.res_a1),
                    json=_body(world, today, today + timedelta(days=3), "08:00", "23:59", single_use=True))
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["daily_start"] == "08:00:00" and p["daily_end"] == "23:59:00"
    assert p["single_use"] is False and p["max_uses"] is None  # several days are never single use
    zone = tz(project_timezone(db, world.pa.id))
    vf = datetime.fromisoformat(p["valid_from"]).astimezone(zone)
    vu = datetime.fromisoformat(p["valid_until"]).astimezone(zone)
    assert (vf.date(), vf.time()) == (today, time(8))
    assert (vu.date(), vu.time()) == (today + timedelta(days=3), time(23, 59))


def test_several_day_pass_validation(client, db, world):
    today = _today(db, world)
    later = today + timedelta(days=2)
    h = headers(world.res_a1)
    bad = [
        _body(world, today, later, "18:00", "10:00"),               # end before start
        {**_body(world, today, later), "daily_end": None},          # only one of the two
        {**_body(world, today, later), "valid_from": None},         # dates are needed
        _body(world, today, today + timedelta(days=31)),            # more than 30 days
        _body(world, today - timedelta(days=3), today - timedelta(days=1)),  # already over
    ]
    for body in bad:
        assert client.post(f"{API}/visitor-passes", headers=h, json=body).status_code == 422, body


def test_gate_lets_a_several_day_guest_in_again_and_again(client, db, world):
    today = _today(db, world)
    p = client.post(f"{API}/visitor-passes", headers=headers(world.res_a1),
                    json=_body(world, today, today + timedelta(days=2))).json()
    g = headers(world.guard)
    v = client.post(f"{API}/gate/verify", headers=g, json={"project_id": str(world.pa.id), "code": p["code"]}).json()
    assert v["valid"] is True and (v["day_of"], v["days"]) == (1, 3)
    assert v["pass"]["daily_start"] == "00:00:00"
    for n in (1, 2, 3):
        r = client.post(f"{API}/gate/entries", headers=g, json={"project_id": str(world.pa.id), "code": p["code"]})
        assert r.status_code == 201, r.text
        row = db.get(VisitorPass, p["id"])
        db.refresh(row)
        assert row.use_count == n and row.status == "active"
    v = client.post(f"{API}/gate/verify", headers=g, json={"project_id": str(world.pa.id), "code": p["code"]}).json()
    assert v["valid"] is True and v["pass"]["use_count"] == 3


def test_gate_refuses_a_several_day_pass_outside_its_hours(client, db, world):
    today = _today(db, world)
    p = client.post(f"{API}/visitor-passes", headers=headers(world.res_a1),
                    json=_body(world, today, today + timedelta(days=2))).json()
    # move the daily window to a slot that excludes the current local time
    zone = tz(project_timezone(db, world.pa.id))
    now_local = utcnow().astimezone(zone)
    row = db.get(VisitorPass, p["id"])
    if now_local.hour >= 2:
        row.daily_start, row.daily_end = time(0, 0), time(now_local.hour - 1, 0)
    else:
        row.daily_start, row.daily_end = time(now_local.hour + 1, 0), time(23, 59)
    db.commit()
    g = headers(world.guard)
    v = client.post(f"{API}/gate/verify", headers=g, json={"project_id": str(world.pa.id), "code": p["code"]}).json()
    assert v["valid"] is False and v["reason"].startswith("Pass is valid only between")
    r = client.post(f"{API}/gate/entries", headers=g, json={"project_id": str(world.pa.id), "code": p["code"]})
    assert r.status_code == 422 and "valid only between" in r.text
