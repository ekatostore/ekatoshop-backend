"""/health/deep/ (for the uptime monitor): database, cache and a live scheduler."""
import time

import pytest
from django.core.cache import cache

from apps.common.scheduling import HEARTBEAT_KEY, scheduled_once


@pytest.mark.django_db
def test_healthy_when_the_scheduler_ran_recently(client):
    cache.set(HEARTBEAT_KEY, time.time() - 30)
    r = client.get("/health/deep/")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"database": True, "cache": True, "scheduler": True}}


@pytest.mark.django_db
def test_degraded_when_the_scheduler_went_quiet(client):
    cache.set(HEARTBEAT_KEY, time.time() - 600)       # 10 minutes of silence
    r = client.get("/health/deep/")
    assert r.status_code == 503 and r.json()["checks"]["scheduler"] is False
    cache.delete(HEARTBEAT_KEY)                        # never ran at all
    assert client.get("/health/deep/").status_code == 503


def test_every_scheduled_run_records_a_heartbeat():
    cache.delete(HEARTBEAT_KEY)

    @scheduled_once(50)
    def job():
        return "ran"

    job()
    assert time.time() - cache.get(HEARTBEAT_KEY) < 5
