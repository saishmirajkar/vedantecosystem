"""The demo seed runs end to end through the real API (scaled down) and produces usable logins and data."""

from sqlalchemy import func, select

from app.modules.billing.models import Invoice, Payment
from app.modules.platform_core.models import Unit, User
from app.modules.property.models import ServiceRequest
from app.seed.demo import SeedError, seed
from tests.factories import headers


def test_demo_seed_small(client, db):
    log = seed(db, floors=2, per_floor=4, months=3)
    assert any("24 units" in line for line in log)
    assert db.execute(select(func.count()).select_from(Unit)).scalar_one() == 24
    assert db.execute(select(func.count()).select_from(Invoice)).scalar_one() > 20
    assert db.execute(select(func.count()).select_from(Payment)).scalar_one() > 10
    assert db.execute(select(func.count()).select_from(ServiceRequest)).scalar_one() > 10
    emails = set(db.execute(select(User.email)).scalars())
    assert all(e.endswith("@example.com") for e in emails if e)
    for login in ("owner", "manager", "resident", "tenant", "tech", "gate", "desk"):
        r = client.post("/api/v1/auth/login", json={"identifier": f"{login}@example.com", "password": "DemoResidency#2026"})
        assert r.status_code == 200, (login, r.text)
    resident = db.execute(select(User).where(User.email == "resident@example.com")).scalar_one()
    dues = client.get("/api/v1/billing/dues", headers=headers(resident),
                      params={"unit_id": str(db.execute(select(Unit.id).where(Unit.unit_number == "A-0101")).scalar_one())}).json()
    assert dues["overdue"] > 0  # the demo resident is deliberately behind by a month
    owner = db.execute(select(User).where(User.email == "owner@example.com")).scalar_one()
    port = client.get("/api/v1/reports/portfolio", headers=headers(owner)).json()
    assert port["totals"]["occupied_units"] > 0 and any(m["collected"] > 0 for m in port["collections_trend"])


def test_demo_seed_refuses_an_initialised_database(db, world):
    try:
        seed(db, floors=1, per_floor=2, months=1)
    except SeedError as e:
        assert "already set up" in str(e)
    else:
        raise AssertionError("seed ran on a set-up database")


def test_factor_demo_seed(client, db):
    from app.modules.factoring.models import AiDecision, ContractorInvoice, QuoteRequest
    from app.seed.factor_demo import DEFAULT_PASSWORD, LOGINS
    from app.seed.factor_demo import seed as factor_seed

    log = factor_seed(db)
    assert any("12 flats" in line for line in log), log
    for _, email in LOGINS:
        r = client.post("/api/v1/auth/login", json={"identifier": email, "password": DEFAULT_PASSWORD})
        assert r.status_code == 200, (email, r.text)
    kinds = {d.decision_type: d.status for d in db.execute(select(AiDecision)).scalars()}
    assert {"repair.triage", "repair.route", "insurance.triage", "quote.award", "invoice.approval",
            "complaint.intake", "arrears.step", "insurance.renewal"} <= set(kinds), kinds
    qr = db.execute(select(QuoteRequest)).scalar_one()
    assert qr.status == "consulting"  # above the homeowner consultation threshold
    assert db.execute(select(ContractorInvoice.status)).scalar_one() == "approved"
    emails = set(db.execute(select(User.email)).scalars())
    assert all(e.endswith("@example.com") for e in emails if e)
