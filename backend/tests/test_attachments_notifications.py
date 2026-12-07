"""Attachments (type checks, scoped signed URLs, restricted purposes) and notifications."""

from app.modules.notifications.service import notify
from tests.factories import headers

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def upload(client, user, purpose="general", unit=None, name="photo.png", data=PNG, ctype="image/png"):
    form = {"purpose": purpose}
    if unit is not None:
        form["unit_id"] = str(unit.id)
    return client.post("/api/v1/attachments", headers=headers(user), data=form, files={"file": (name, data, ctype)})


def test_upload_and_signed_download(client, world):
    r = upload(client, world.res_a1, "ticket_photo", world.ua1)
    assert r.status_code == 201, r.text
    att = r.json()
    url = client.get(f"/api/v1/attachments/{att['id']}", headers=headers(world.res_a1)).json()["url"]
    path = url.split("://", 1)[-1]
    path = path[path.index("/api/"):] if "/api/" in path else url
    d = client.get(path)
    assert d.status_code == 200
    assert d.content == PNG
    # Tampered token is rejected.
    assert client.get(path[:-3] + "xyz").status_code in (401, 403, 404)


def test_unit_attachment_hidden_from_neighbours(client, world):
    att = upload(client, world.res_a1, "ticket_photo", world.ua1).json()
    assert client.get(f"/api/v1/attachments/{att['id']}", headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"/api/v1/attachments/{att['id']}", headers=headers(world.mgr_b)).status_code == 404
    assert client.get(f"/api/v1/attachments/{att['id']}", headers=headers(world.mgr_a)).status_code == 200
    gen = upload(client, world.res_a1, "general", world.ua1).json()
    assert client.get(f"/api/v1/attachments/{gen['id']}", headers=headers(world.res_a2)).status_code == 404


def test_upload_to_foreign_unit_rejected(client, world):
    assert upload(client, world.res_a1, "ticket_photo", world.ua2).status_code == 404


def test_disallowed_type_and_purpose(client, world):
    assert upload(client, world.res_a1, name="x.exe", data=b"MZ...", ctype="application/x-msdownload").status_code == 422
    assert upload(client, world.res_a1, purpose="whatever").status_code == 422
    assert upload(client, world.res_a1, data=b"", name="empty.png").status_code == 422


def test_restricted_purpose_not_served_to_staff(client, world):
    att = upload(client, world.res_a1, "household_document", world.ua1, name="deed.pdf", data=b"%PDF-1.4 test",
                 ctype="application/pdf").json()
    assert client.get(f"/api/v1/attachments/{att['id']}", headers=headers(world.res_a1)).status_code == 200
    for staff in (world.mgr_a, world.admin, world.owner):
        assert client.get(f"/api/v1/attachments/{att['id']}", headers=headers(staff)).status_code == 404


def test_staff_id_documents_disabled_by_default(client, world):
    r = upload(client, world.res_a1, "staff_id_document", world.ua1, name="id.pdf", data=b"%PDF-1.4",
               ctype="application/pdf")
    assert r.status_code == 422


def test_notifications_are_private(client, db, world):
    notify(db, [world.res_a1.id], title="Your bill is ready", category="billing", project_id=world.pa.id)
    db.commit()
    mine = client.get("/api/v1/notifications", headers=headers(world.res_a1)).json()
    assert any(n["title"] == "Your bill is ready" for n in mine["items"])
    other = client.get("/api/v1/notifications", headers=headers(world.res_a2)).json()
    assert not any(n["title"] == "Your bill is ready" for n in other["items"])
    nid = next(n["id"] for n in mine["items"] if n["title"] == "Your bill is ready")
    assert client.post(f"/api/v1/notifications/{nid}/read", headers=headers(world.res_a2)).status_code == 404
    assert client.post(f"/api/v1/notifications/{nid}/read", headers=headers(world.res_a1)).status_code == 204


def test_privacy_export_contains_only_own_data(client, world):
    r = client.get("/api/v1/privacy/export", headers=headers(world.res_a1))
    assert r.status_code == 200, r.text
    assert "rita@example.com" in r.text
    assert "ravi@example.com" not in r.text


def test_meta_is_public_and_minimal(client, world):
    r = client.get("/api/v1/meta")
    assert r.status_code == 200
    body = r.json()
    assert "demo_mode" in body
    assert "secret" not in r.text.lower()
