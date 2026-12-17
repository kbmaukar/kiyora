from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import paid


def test_default_budget(temp_db):
    status = paid.status()
    assert status["monthly_usd"] == 10.0
    assert status["job_cap_usd"] == 1.0
    assert status["remaining_usd"] == 10.0
    assert status["recent"] == []


def test_reserve_settle_and_release(temp_db):
    paid.reserve("j1", backend="paid", profile="sdxl_fast", estimated_usd=0.40)
    status = paid.status()
    assert status["reserved_usd"] == 0.40
    assert status["remaining_usd"] == 9.60

    paid.settle("j1", elapsed_ms=3_600_000, hourly_usd=0.27)
    status = paid.status()
    assert status["spent_usd"] == 0.27
    assert status["reserved_usd"] == 0.0

    paid.reserve("j2", backend="paid", profile="sdxl_fast", estimated_usd=0.50)
    paid.release("j2")
    status = paid.status()
    assert status["reserved_usd"] == 0.0
    assert status["spent_usd"] == 0.27


def test_cap_and_pool_limits(temp_db):
    with pytest.raises(paid.PaidError, match="per-job cap"):
        paid.reserve("j1", backend="paid", profile="p", estimated_usd=1.01)

    paid.db.set_setting("paid_monthly_usd", "0.20")
    with pytest.raises(paid.PaidError, match="pool exhausted"):
        paid.reserve("j2", backend="paid", profile="p", estimated_usd=0.30)


def test_estimate_falls_back_to_hourly_and_default():
    class Profile:
        estimate_usd = None
        max_usd = None

    class Backend:
        estimate_usd = 0.0
        hourly_usd = 0.8

    assert paid.estimate_for(Profile(), Backend()) == 0.2
    Backend.hourly_usd = 0.0
    assert paid.estimate_for(Profile(), Backend()) == paid.DEFAULT_JOB_ESTIMATE_USD


def test_max_usd_limits_reserve(temp_db):
    with pytest.raises(paid.PaidError, match="max_usd"):
        paid.reserve(
            "j1", backend="paid", profile="p", estimated_usd=0.50, max_usd=0.40
        )


def test_nsfw_gate():
    paid.check_nsfw(False, profile_allowed=False, backend_allowed=False)
    with pytest.raises(paid.PaidError, match="SFW-only"):
        paid.check_nsfw(True, profile_allowed=True, backend_allowed=False)


def test_paid_job_reserves_budget_and_blocks_nsfw(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    local = None

    with TestClient(main.app) as client:
        local = main.backends.backends["local"]
        monkeypatch.setattr(local, "kind", "remote")
        monkeypatch.setattr(local, "tier", "paid")
        monkeypatch.setattr(local, "estimate_usd", 0.40)
        monkeypatch.setattr(local, "nsfw_allowed", True)
        # This test exercises the ledger on a paid host; the local-only guard
        # is covered separately.
        monkeypatch.setattr(
            main.registry.profiles["sdxl_fast"], "modes", ["local", "paid"]
        )
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        response = client.post("/api/jobs", json={
            "profile": "sdxl_fast", "prompt": "a brass key",
            "presets": {"quality": "draft"},
        })
        assert response.status_code == 200
        assert response.json()["mode"] == "paid"
        job_id = response.json()["id"]
        row = db.paid_for_job(job_id)
        assert row and row["state"] == "reserved"
        assert row["estimated_usd"] == 0.40

        db.set_setting("rated_overlay_consent", "1")
        monkeypatch.setattr(main.registry.profiles["sdxl_fast"], "rating", "nsfw")
        monkeypatch.setattr(main.registry.profiles["sdxl_fast"], "origin", "overlay")
        monkeypatch.setattr(main.registry.profiles["sdxl_fast"], "nsfw_allowed", True)
        local.nsfw_allowed = False
        blocked = client.post("/api/jobs", json={
            "profile": "sdxl_fast", "prompt": "a brass key",
            "presets": {"quality": "draft"},
        })
        assert blocked.status_code == 409
        assert "SFW-only" in blocked.json()["detail"]

        local.nsfw_allowed = True
        db.set_setting("paid_job_cap_usd", "0.20")
        capped = client.post("/api/jobs", json={
            "profile": "sdxl_fast", "prompt": "a brass key",
            "presets": {"quality": "draft"},
        })
        assert capped.status_code == 409
        assert "per-job cap" in capped.json()["detail"]
