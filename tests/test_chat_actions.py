from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import actions


def _token(**kwargs) -> str:
    values = {
        "mode": "guide",
        "admin": False,
        "workspace": False,
        "session_id": "ses_test",
        "request_id": "req_test",
    }
    values.update(kwargs)
    return actions.issue(**values)


def test_action_token_is_bound_and_revocable():
    token = _token()
    context = actions.resolve(token)
    assert context is not None
    assert context.mode == "guide"
    assert context.request_id == "req_test"
    assert actions.allows(context, "start")
    assert not actions.allows(context, "stop")
    actions.revoke(token)
    assert actions.resolve(token) is None
    assert actions.resolve("nope") is None


def test_action_endpoint_rejects_a_missing_token(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        response = client.post("/api/chat/action", json={"op": "status"})
    assert response.status_code == 401


def test_action_endpoint_rejects_a_non_tool_op(temp_db_for_api):
    import app.main as main

    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "stop", "service": "comfy"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 403
    actions.revoke(token)


def test_action_endpoint_starts_a_service(temp_db_for_api, monkeypatch):
    import app.main as main

    started: list[str] = []

    async def fake_start(service_id: str):
        started.append(service_id)
        return {"id": service_id, "state": "starting", "ok": False}

    async def fake_status():
        return {
            "services": {
                "comfy": {"id": "comfy", "state": "starting", "ok": False},
                "llm": {"id": "llm", "state": "running", "ok": True},
            },
            "on": True,
            "ready": False,
            "summary": "starting",
        }

    monkeypatch.setattr(main.stack_manager, "start", fake_start)
    monkeypatch.setattr(main.stack_manager, "all_status", fake_status)
    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "start", "service": "comfy"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 200
    assert started == ["comfy"]
    assert response.json()["services"]["comfy"]["state"] == "starting"
    actions.revoke(token)


def test_action_endpoint_retries_only_a_finished_job(temp_db_for_api, monkeypatch):
    import app.main as main

    called: list[str] = []

    async def fake_retry(job_id: str, payload=None):
        called.append(job_id)
        return {"id": "new_job", "status": "queued"}

    monkeypatch.setattr(main, "retry_job", fake_retry)
    token = _token()
    with TestClient(main.app) as client:
        monkeypatch.setattr(
            main.db, "get_job",
            lambda job_id: {
                "id": job_id,
                "status": "failed",
                "profile": "sdxl_fast",
                "backend": "local",
                "params": {},
            },
        )
        ok = client.post(
            "/api/chat/action",
            json={"op": "retry", "job_id": "job_1"},
            headers={"X-Kiyora-Chat-Token": token},
        )
        monkeypatch.setattr(
            main.db, "get_job",
            lambda job_id: {
                "id": job_id,
                "status": "running",
                "profile": "sdxl_fast",
                "backend": "local",
                "params": {},
            },
        )
        busy = client.post(
            "/api/chat/action",
            json={"op": "retry", "job_id": "job_2"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert ok.status_code == 200
    assert called == ["job_1"]
    assert busy.status_code == 409
    actions.revoke(token)


def test_action_endpoint_refuses_free_with_active_work(temp_db_for_api, monkeypatch):
    import app.main as main

    token = _token(mode="admin", admin=True)
    monkeypatch.setattr(
        main.db, "metrics_summary",
        lambda: {"counts": {"running": 1, "queued": 0}},
    )
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "free"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 409
    actions.revoke(token)


def test_action_endpoint_does_not_expose_raw_service_logs(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main

    log = tmp_path / "comfyui.log"
    log.write_text("one\ntwo\nthree\n")
    monkeypatch.setattr(main.stack, "STATE_DIR", tmp_path)
    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "logs", "service": "comfy", "lines": 2},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 200
    assert response.json() == {
        "service": "comfy",
        "log_available": False,
        "detail": "Raw service logs are available only through the host operator CLI.",
    }
    actions.revoke(token)


@pytest.mark.parametrize("mode", ["guide", "admin"])
def test_every_mode_can_use_the_safe_ops(mode):
    token = _token(mode=mode, admin=mode == "admin", workspace=False)
    context = actions.resolve(token)
    assert context is not None
    for op in ("status", "doctor", "logs", "start", "free", "retry"):
        assert actions.allows(context, op)
    actions.revoke(token)
