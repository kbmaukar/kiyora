from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient


def test_free_memory_reports_deltas(monkeypatch):
    from app import stack

    calls = {"vram": 0, "post": None}

    async def vram_free(url):
        calls["vram"] += 1
        return 1000 if calls["vram"] == 1 else 4000

    async def post_free(url, *, timeout=10.0):
        calls["post"] = url

    snapshots = iter([
        {"gpu": {"vram_used_mb": 6000}, "ram": {"available_mb": 2000}},
        {"gpu": {"vram_used_mb": 2000}, "ram": {"available_mb": 9000}},
    ])

    monkeypatch.setattr(stack, "_comfy_vram_free_mb", vram_free)
    monkeypatch.setattr(stack, "_post_comfy_free", post_free)
    monkeypatch.setattr(stack, "_read_pid", lambda service: None)
    monkeypatch.setattr(stack, "_find_pids", lambda service: [])
    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: next(snapshots))

    result = asyncio.run(stack.StackManager().free_memory())

    assert calls["post"] == stack.SERVICES["comfy"].url
    assert result["unloaded"] is True
    assert result["vram_freed_mb"] == 3000
    assert result["ram_freed_mb"] == 7000
    assert result["vram_used_after_mb"] == 2000
    assert result["llm_stopped"] is False


def test_free_memory_can_stop_the_llm(monkeypatch):
    from app import stack

    stopped = []
    calls = {"vram": 0}

    async def vram_free(url):
        calls["vram"] += 1
        return 1000 if calls["vram"] == 1 else 4000

    async def post_free(url, *, timeout=10.0):
        return None

    async def stop(service_id):
        stopped.append(service_id)
        return {"id": service_id, "state": "stopped", "managed_stopped": True}

    snapshot = {"gpu": {"vram_used_mb": 1000}, "ram": {"available_mb": 5000}}
    monkeypatch.setattr(stack, "_comfy_vram_free_mb", vram_free)
    monkeypatch.setattr(stack, "_post_comfy_free", post_free)
    monkeypatch.setattr(stack, "_read_pid", lambda service: None)
    monkeypatch.setattr(stack, "_find_pids", lambda service: [])
    monkeypatch.setattr(stack, "_rss_mb", lambda pid: None)
    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: snapshot)

    manager = stack.StackManager()
    monkeypatch.setattr(manager, "stop", stop)
    result = asyncio.run(manager.free_memory(include_llm=True))

    assert stopped == ["llm"]
    assert result["llm_stopped"] is True


def test_api_free_action(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = []

    async def free_memory(*, include_llm=False):
        seen.append(include_llm)
        return {"ok": True, "unloaded": True, "llm_stopped": include_llm}

    monkeypatch.setattr(main.stack_manager, "free_memory", free_memory)

    with TestClient(main.app) as client:
        body = client.post("/api/stack", json={"action": "free"}).json()
        assert body["ok"] is True
        assert seen == [False]

        client.post("/api/stack", json={"action": "free", "llm": True})
        assert seen == [False, True]

        assert client.post("/api/stack", json={"action": "free", "service": "comfy"}).status_code == 400


def test_api_free_is_blocked_while_a_job_is_active(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    called = {"free": False}

    async def free_memory(*, include_llm=False):
        called["free"] = True
        return {"ok": True}

    monkeypatch.setattr(main.stack_manager, "free_memory", free_memory)

    with TestClient(main.app) as client:
        db.create_job({
            "id": "activejob", "profile": "sdxl_fast", "prompt": "still rendering",
            "status": "running", "created_at": db.now_iso(),
        })
        blocked = client.post("/api/stack", json={"action": "free"})
        assert blocked.status_code == 409
        assert "queued or running" in blocked.json()["detail"]
        assert called["free"] is False

        forced = client.post("/api/stack", json={"action": "free", "force": True})
        assert forced.status_code == 200
        assert forced.json()["deferred"] is True
        assert called["free"] is True
