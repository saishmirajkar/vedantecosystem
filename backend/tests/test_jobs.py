"""Scheduled jobs: every registered job runs against real data, twice (idempotent), and the beat schedule covers all."""

from datetime import timedelta

from app.core.utils import utcnow
from app.workers import celery_app as celery_module
from app.workers.jobs import JOBS, main, run_job
from tests.factories import headers


def test_every_job_runs_twice_without_error(client, db, world):
    # a little live data for the jobs to chew on
    client.post("/api/v1/service-requests", headers=headers(world.res_a1),
                json={"unit_id": str(world.ua1.id), "title": "Door lock broken", "description": "Main door lock jammed"})
    client.post("/api/v1/visitor-passes", headers=headers(world.res_a1),
                json={"unit_id": str(world.ua1.id), "guest_name": "Asha", "valid_from": utcnow().isoformat(),
                      "valid_until": (utcnow() + timedelta(hours=2)).isoformat()})
    for _ in range(2):
        for name in JOBS:
            with db.begin_nested():
                run_job(name, db=db)


def test_beat_schedule_matches_registry():
    schedule = celery_module.celery_app.conf.beat_schedule
    assert set(schedule) == set(JOBS)
    assert all(e["task"] == "above.run_job" and e["args"] == (n,) for n, e in schedule.items())
    assert all((j.every_minutes is None) != (j.daily_at is None) for j in JOBS.values())
    for required in ("ai.expire_drafts", "billing.late_fees", "property.sla", "property.pm", "property.amc",
                     "gate.expire_passes", "gate.anonymise", "gate.walkin_timeout", "community.notices",
                     "community.polls", "community.event_reminders", "services.subscriptions",
                     "household.reminders", "concierge.sla", "concierge.quotes"):
        assert required in JOBS


def test_cli_lists_jobs(capsys):
    assert main(["list"]) == 0
    assert "ai.expire_drafts" in capsys.readouterr().out
    assert main(["run", "no.such.job"]) == 2
