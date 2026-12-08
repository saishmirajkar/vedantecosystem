"""Reports: scoped portfolio and operations KPIs."""

from tests.factories import headers

API = "/api/v1/reports"


def test_portfolio_scope_and_permissions(client, world):
    r = client.get(f"{API}/portfolio", headers=headers(world.owner))
    assert r.status_code == 200, r.text
    body = r.json()
    assert {p["project_name"] for p in body["projects"]} == {"Alpha Residency", "Beta Heights"}
    assert len(body["collections_trend"]) == 6 and body["label"] == "calculated"
    assert body["totals"]["units"] == 4
    assert body["totals"]["occupied_units"] == 4  # every unit in the world has a resident owner
    mgr = client.get(f"{API}/portfolio", headers=headers(world.mgr_a)).json()
    assert [p["project_name"] for p in mgr["projects"]] == ["Alpha Residency"]
    assert client.get(f"{API}/portfolio", headers=headers(world.mgr_a),
                      params={"project_id": str(world.pb.id)}).status_code in (403, 404)
    assert client.get(f"{API}/portfolio", headers=headers(world.res_a1)).status_code == 403


def test_operations_counts_requests(client, world):
    sr = client.post("/api/v1/service-requests", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "title": "Leaking tap", "description": "Kitchen tap leaking"})
    assert sr.status_code == 201
    r = client.get(f"{API}/operations", headers=headers(world.mgr_a))
    assert r.status_code == 200, r.text
    body = r.json()
    assert sum(body["requests_by_status"].values()) == 1 and body["requests_per_day"][0]["raised"] == 1
    other = client.get(f"{API}/operations", headers=headers(world.mgr_b)).json()
    assert other["requests_by_status"] == {}
