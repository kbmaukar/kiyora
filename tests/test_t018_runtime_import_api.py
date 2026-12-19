from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FIXTURES = Path(__file__).parent / "fixtures"


def _sse_data(text: str) -> list[dict]:
    return [
        json.loads(line.removeprefix("data: ").strip())
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


@pytest.mark.parametrize(
    ("name", "confirmed", "recovering", "expected"),
    [
        ("unconfirmed", False, False, "unconfirmed"),
        ("recovering", False, True, "recovering"),
        ("confirmed", True, False, "confirmed"),
    ],
)
def test_runtime_snapshot_distinguishes_cancellation_recovery(
    temp_db_for_api,
    name,
    confirmed,
    recovering,
    expected,
):
    from app.jobs import snapshot

    job = temp_db_for_api.create_job({
        "id": f"runtime-{name}",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": confirmed,
                "recovering": recovering,
                "attempts": 2,
            },
            "runtime": {"phase": "cancelled", "completed": True},
        },
    )
    job = temp_db_for_api.get_job(job["id"])

    body = snapshot(job)

    assert body["runtime_contract"] == "kiyora-job-runtime-v1"
    assert body["cancellation"]["state"] == expected
    assert body["cancellation"]["attempts"] == 2


def test_runtime_sse_uses_versioned_fixture_shape_and_preview_url(
    temp_db_for_api,
):
    import app.main as main

    contract = json.loads(
        (FIXTURES / "job_runtime_sse.json").read_text(encoding="utf-8")
    )
    preview = contract["sampling_with_preview"]
    job = temp_db_for_api.create_job({
        "id": "runtime-sse",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
        "progress_value": preview["progress_value"],
        "progress_max": preview["progress_max"],
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={"runtime": preview["runtime"]},
    )
    job = temp_db_for_api.get_job(job["id"])

    with TestClient(main.app) as client:
        response = client.get(f"/api/jobs/{job['id']}/events")

    events = _sse_data(response.text)
    assert len(events) == 1
    assert events[0]["runtime_contract"] == contract["schema"]
    assert events[0]["preview"] == preview["preview"]


@pytest.mark.asyncio
async def test_sse_continues_through_live_recovery_until_confirmation(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import app.main as main
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    job = temp_db_for_api.create_job({
        "id": "runtime-live-recovery",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": False,
                "attempts": 6,
            },
        },
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=object(),
        prompt_id="prompt",
        runtime=JobRuntimeState(),
        attempts=6,
    )
    monkeypatch.setattr(main, "manager", worker)
    response = await main.job_events(job["id"])
    iterator = response.body_iterator
    first = json.loads((await anext(iterator)).removeprefix("data: ").strip())
    assert first["cancellation"]["state"] == "unconfirmed"
    assert first["cancellation"]["can_retry"] is True

    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": True,
                "recovering": False,
                "attempts": 7,
            },
        },
    )
    worker._runtime_recoveries.pop(job["id"])
    second = json.loads((await anext(iterator)).removeprefix("data: ").strip())
    assert second["cancellation"]["state"] == "confirmed"
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(iterator), timeout=1)


@pytest.mark.asyncio
async def test_runtime_sse_closes_historical_recovery_without_owner(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import app.main as main
    from app.jobs import JobManager

    job = temp_db_for_api.create_job({
        "id": "runtime-historical-recovery",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": True,
                "attempts": 4,
                "reason": "Interrupted by restart.",
            },
        },
    )
    monkeypatch.setattr(
        main,
        "manager",
        JobManager(main.registry, main.backends, main.lora_registry),
    )

    response = await main.job_events(job["id"])
    iterator = response.body_iterator
    body = json.loads((await anext(iterator)).removeprefix("data: ").strip())

    assert body["cancellation"]["state"] == "unconfirmed"
    assert body["cancellation"]["recovering"] is False
    assert body["cancellation"]["can_retry"] is False
    assert body["cancellation"]["attempts"] == 4
    assert body["cancellation"]["reason"] == "Interrupted by restart."
    assert body["metrics"]["prompt_cancellation"]["recovering"] is False
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(iterator), timeout=1)


@pytest.mark.asyncio
async def test_runtime_sse_closes_cancelled_queued_job_without_owner(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import app.main as main
    from app.jobs import JobManager

    job = temp_db_for_api.create_job({
        "id": "runtime-queued-cancelled",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    monkeypatch.setattr(
        main,
        "manager",
        JobManager(main.registry, main.backends, main.lora_registry),
    )

    response = await main.job_events(job["id"])
    iterator = response.body_iterator
    body = json.loads((await anext(iterator)).removeprefix("data: ").strip())

    assert body["status"] == "cancelled"
    assert body["cancellation"]["state"] is None
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(iterator), timeout=1)


@pytest.mark.asyncio
async def test_runtime_sse_covers_cancel_to_recovery_handoff(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import app.main as main
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    job = temp_db_for_api.create_job({
        "id": "runtime-cancel-handoff",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    monkeypatch.setattr(main, "manager", worker)
    cancel_wait = asyncio.Event()
    cancel_task = asyncio.create_task(cancel_wait.wait())
    worker._cancel_operations[job["id"]] = cancel_task

    response = await main.job_events(job["id"])
    iterator = response.body_iterator
    first = json.loads((await anext(iterator)).removeprefix("data: ").strip())
    assert first["cancellation"]["state"] == "recovering"
    assert first["cancellation"]["can_retry"] is False

    pending = asyncio.create_task(anext(iterator))
    await asyncio.sleep(0)
    assert not pending.done()

    worker._cancel_operations.pop(job["id"])
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=object(),
        prompt_id="prompt",
        runtime=JobRuntimeState(),
    )
    worker._runtime_recovery_tasks[job["id"]] = cancel_task
    worker._record_runtime_recovery(
        job["id"],
        {
            "confirmed": False,
            "recovering": True,
            "attempts": 1,
            "reason": "Cancellation requires reconciliation.",
        },
    )
    second = json.loads(
        (await asyncio.wait_for(pending, timeout=2))
        .removeprefix("data: ")
        .strip()
    )
    assert second["cancellation"]["state"] == "recovering"

    cancel_wait.set()
    await cancel_task


def test_runtime_recovery_retry_is_gated_and_reports_started(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    job = temp_db_for_api.create_job({
        "id": "runtime-recovery",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": False,
                "attempts": 6,
            },
        },
    )
    job = temp_db_for_api.get_job(job["id"])
    calls = []

    async def retry(job_id):
        calls.append(job_id)
        return True

    monkeypatch.setattr(main.manager, "retry_runtime_recovery", retry)
    monkeypatch.setattr(
        main.manager,
        "runtime_recovery_retry_eligible",
        lambda job_id: job_id == job["id"],
    )
    with TestClient(main.app) as client:
        started = client.post(f"/api/jobs/{job['id']}/runtime/recovery")
        missing = client.post("/api/jobs/missing/runtime/recovery")

    assert started.status_code == 200
    assert started.json()["recovery_started"] is True
    assert started.json()["job"]["cancellation"]["state"] == "unconfirmed"
    assert calls == [job["id"]]
    assert missing.status_code == 404


def test_runtime_snapshot_can_retry_only_with_live_recovery_owner(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    job = temp_db_for_api.create_job({
        "id": "runtime-owner",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": False,
                "attempts": 8,
            },
        },
    )
    retry_eligible = False
    monkeypatch.setattr(
        main.manager,
        "runtime_recovery_retry_eligible",
        lambda job_id: retry_eligible and job_id == job["id"],
    )

    with TestClient(main.app) as client:
        absent = client.get(f"/api/jobs/{job['id']}").json()
        retry_eligible = True
        retained = client.get(f"/api/jobs/{job['id']}").json()

    assert absent["cancellation"]["can_retry"] is False
    assert retained["cancellation"]["can_retry"] is True


@pytest.mark.asyncio
async def test_runtime_recovery_retry_rejects_active_confirmed_cleanup_unchanged(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import httpx

    import app.main as main
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    job = temp_db_for_api.create_job({
        "id": "runtime-confirmed-cleanup",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": True,
                "attempts": 2,
                "reason": "Needs confirmation.",
            },
        },
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=object(),
        prompt_id="prompt",
        runtime=JobRuntimeState(),
        attempts=2,
    )
    cleanup_started = asyncio.Event()
    finish_cleanup = asyncio.Event()

    async def confirm_stop(*args, **kwargs):
        return {
            "confirmed": True,
            "pending_removed": True,
            "running_interrupted": True,
            "verified": True,
            "reason": "Confirmed.",
        }

    async def recover_runtime(*args, **kwargs):
        cleanup_started.set()
        await finish_cleanup.wait()
        return None

    monkeypatch.setattr(worker, "_cancel_owned_prompt", confirm_stop)
    monkeypatch.setattr(worker, "_recover_runtime", recover_runtime)
    monkeypatch.setattr(main, "manager", worker)
    assert worker._start_runtime_recovery(job["id"]) is True
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    before = dict(
        temp_db_for_api.get_job(job["id"])["metrics"]["prompt_cancellation"]
    )
    assert before["confirmed"] is True
    assert before["recovering"] is False
    assert worker.runtime_recovery_retry_eligible(job["id"]) is False

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            f"/api/jobs/{job['id']}/runtime/recovery"
        )

    assert response.status_code == 409
    after = dict(
        temp_db_for_api.get_job(job["id"])["metrics"]["prompt_cancellation"]
    )
    assert after == before

    finish_cleanup.set()
    await asyncio.wait_for(
        worker._runtime_recovery_tasks[job["id"]],
        timeout=2,
    )


@pytest.mark.asyncio
async def test_runtime_recovery_retry_rejects_duplicate_active_attempt(
    temp_db_for_api,
    monkeypatch,
):
    import asyncio

    import httpx

    import app.main as main
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    job = temp_db_for_api.create_job({
        "id": "runtime-active-duplicate",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "prompt_cancellation": {
                "confirmed": False,
                "recovering": False,
                "attempts": 1,
            },
        },
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=object(),
        prompt_id="prompt",
        runtime=JobRuntimeState(),
        attempts=1,
    )
    attempt_started = asyncio.Event()
    finish_attempt = asyncio.Event()

    async def cancel_owned(*args, **kwargs):
        attempt_started.set()
        await finish_attempt.wait()
        return {
            "confirmed": True,
            "pending_removed": True,
            "running_interrupted": True,
            "verified": True,
        }

    async def recover_runtime(*args, **kwargs):
        return None

    monkeypatch.setattr(worker, "_cancel_owned_prompt", cancel_owned)
    monkeypatch.setattr(worker, "_recover_runtime", recover_runtime)
    monkeypatch.setattr(main, "manager", worker)
    assert worker._start_runtime_recovery(job["id"]) is True
    await asyncio.wait_for(attempt_started.wait(), timeout=2)
    before = dict(
        temp_db_for_api.get_job(job["id"])["metrics"]["prompt_cancellation"]
    )
    assert before["confirmed"] is False
    assert before["recovering"] is True

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            f"/api/jobs/{job['id']}/runtime/recovery"
        )

    assert response.status_code == 409
    after = dict(
        temp_db_for_api.get_job(job["id"])["metrics"]["prompt_cancellation"]
    )
    assert after == before

    finish_attempt.set()
    await asyncio.wait_for(
        worker._runtime_recovery_tasks[job["id"]],
        timeout=2,
    )


def test_runtime_preview_url_is_routable_and_terminal_only_after_cleanup(
    temp_db_for_api,
):
    import app.main as main

    contract = json.loads(
        (FIXTURES / "job_runtime_sse.json").read_text(encoding="utf-8")
    )
    preview = contract["sampling_with_preview"]["preview"]
    path = main.config.OUTPUT_DIR / preview["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"preview-png")
    job = temp_db_for_api.create_job({
        "id": "runtime-sse",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
        "output_subdir": "runtime-sse",
    })
    temp_db_for_api.update_job(
        job["id"],
        metrics={
            "runtime": {
                "preview_path": preview["path"],
                "preview_kind": preview["kind"],
            },
        },
    )

    with TestClient(main.app) as client:
        response = client.get(preview["url"])

    assert response.status_code == 200
    assert response.content == b"preview-png"


class FakeBackend:
    def __init__(self, definitions):
        self.definitions = definitions

    def client(self):
        return self

    async def object_info(self, *, timeout=None):
        return self.definitions


def test_workflow_import_uses_configured_backend_node_definitions(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    definitions = json.loads(
        (FIXTURES / "workflow_import_nodes.json").read_text(encoding="utf-8")
    )
    workflow = json.loads(
        (FIXTURES / "workflow_import_api.json").read_text(encoding="utf-8")
    )
    seen = []

    def resolve(backend_id):
        seen.append(backend_id)
        return FakeBackend(definitions)

    monkeypatch.setattr(main.backends, "resolve", resolve)
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": workflow,
            "backend": "local",
            "profile_id": "candidate-import",
            "name": "Imported candidate",
            "rating": "public",
        })

    assert response.status_code == 200
    body = response.json()
    assert seen == ["local"]
    assert body["candidate"]["enabled"] is False
    assert body["candidate"]["executable"] is False
    assert body["candidate"]["install_requested"] is False
    assert body["candidate"]["validation"]["models"][
        "server_validation_required"
    ] is True
    assert body["inputs"]


def test_workflow_import_reports_missing_nodes_without_raw_workflow_leak(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: FakeBackend({}),
    )
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": {
                "1": {
                    "class_type": "MissingNode",
                    "inputs": {},
                }
            },
            "profile_id": "missing-node",
            "name": "Missing node",
        })

    assert response.status_code == 200
    body = response.json()
    assert body["candidate"] is None
    assert body["diagnostics"][0]["code"] == "NODE_TYPE_MISSING"
    assert body["graph"] is None


def test_workflow_import_rejects_unknown_backend_without_client_runtime_url(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: (_ for _ in ()).throw(KeyError("Unknown backend")),
    )
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": {},
            "backend": "attacker-controlled-url",
            "profile_id": "candidate",
            "name": "Candidate",
        })

    assert response.status_code == 404


def test_workflow_import_masks_node_definition_failures(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app.comfy import ComfyError

    class FailingBackend(FakeBackend):
        async def object_info(self, *, timeout=None):
            raise ComfyError(
                "raw upstream detail",
                status_code=500,
                detail="http://secret.invalid/object_info?token=secret",
            )

    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: FailingBackend({}),
    )
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": {},
            "profile_id": "candidate",
            "name": "Candidate",
        })

    assert response.status_code == 503
    assert "secret" not in response.text
    assert "raw upstream" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "connect",
        "timeout",
        "decode",
        "shape",
    ],
)
async def test_object_info_normalizes_real_transport_and_decode_failures(
    failure,
):
    import httpx

    from app.comfy import ComfyClient, ComfyError

    def handler(request):
        if failure == "connect":
            raise httpx.ConnectError("secret endpoint", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("secret endpoint", request=request)
        if failure == "decode":
            return httpx.Response(200, content=b"not-json", request=request)
        return httpx.Response(200, json=[], request=request)

    client = ComfyClient("https://renderer.invalid")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://renderer.invalid",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ComfyError) as exc:
            await client.object_info(timeout=1)
    finally:
        await client.close()

    assert "secret" not in str(exc.value)
    assert "renderer.invalid" not in str(exc.value)


def test_workflow_import_requires_server_rating_policy(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    definitions = json.loads(
        (FIXTURES / "workflow_import_nodes.json").read_text(encoding="utf-8")
    )
    workflow = json.loads(
        (FIXTURES / "workflow_import_api.json").read_text(encoding="utf-8")
    )
    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: FakeBackend(definitions),
    )
    db.set_setting("rated_overlay_consent", "0")
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": workflow,
            "profile_id": "rated-candidate",
            "name": "Rated candidate",
            "rating": "nsfw",
        })

    assert response.status_code == 404


def test_workflow_import_rejects_invalid_candidate_contract(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    definitions = json.loads(
        (FIXTURES / "workflow_import_nodes.json").read_text(encoding="utf-8")
    )
    workflow = json.loads(
        (FIXTURES / "workflow_import_api.json").read_text(encoding="utf-8")
    )
    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: FakeBackend(definitions),
    )
    with TestClient(main.app) as client:
        response = client.post("/api/workflows/import", json={
            "workflow": workflow,
            "profile_id": "candidate",
            "name": "Candidate",
            "kind": "audio",
        })

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == (
        "OVERLAY_PROFILE_KIND_UNSUPPORTED"
    )
