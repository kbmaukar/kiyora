from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

pytest.importorskip("mcp")

from mcp import Client

from app import agent_tools, mcp_server

PROFILES = [
    {
        "id": "sdxl_fast", "name": "SDXL (Fast)", "kind": "image", "available": True,
        "enabled": True, "modes": ["local"],
        "presets": {"quality": {"default": "standard", "options": [{"value": "draft"}]}},
        "fields": [{"key": "seed", "type": "int", "default": -1}],
    },
    {
        "id": "qwen_image_paid", "name": "Qwen Image", "kind": "image", "available": True,
        "enabled": True, "modes": ["paid"], "estimate_usd": 0.05,
    },
]


def _job(job_id: str = "j1", status: str = "queued", **extra: Any) -> dict[str, Any]:
    return {
        "id": job_id, "status": status, "profile": "sdxl_fast", "prompt": "a teapot",
        "progress_value": 5, "progress_max": 10, "outputs": [], **extra,
    }


class FakeKiyora:
    """A stand-in for the Kiyora HTTP API that records the calls it receives."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.queue = {"queue_depth": 0, "running": 0}
        self.polls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        if path == "/api/health":
            return httpx.Response(200, json={
                "app": "Kiyora", "version": "1.0.0",
                "comfy": {"state": "ready", "ok": True, "pid": 1},
                "llm": {"state": "stopped", "ok": False},
            })
        if path == "/api/metrics":
            return httpx.Response(200, json=self.queue)
        if path == "/api/profiles":
            if request.url.params.get("mode") == "paid":
                return httpx.Response(200, json={"profiles": PROFILES[1:]})
            return httpx.Response(200, json={"profiles": PROFILES[:1]})
        if path == "/api/jobs" and request.method == "POST":
            return httpx.Response(200, json=_job())
        if path == "/api/jobs/j1":
            self.polls += 1
            done = self.polls >= 2
            return httpx.Response(200, json=_job(
                status="succeeded" if done else "running",
                outputs=[{"path": "j1/a.png", "url": "/media/outputs/j1/a.png",
                          "kind": "image", "download_name": "kiyora_v1.0_x.png"}] if done else [],
            ))
        if path == "/api/jobs/missing":
            return httpx.Response(404, json={"detail": "Job not found"})
        if path == "/api/studio/projects/p1":
            return httpx.Response(200, json={
                "id": "p1", "name": "P", "kind": "image", "template": "single", "stage": "draft",
                "settings": {"draft_profile": "qwen_image_paid", "produce_profile": "flux3_edit"},
                "items": [],
            })
        if path == "/api/studio/projects/p2":
            return httpx.Response(200, json={
                "id": "p2", "settings": {"draft_profile": "sdxl_fast"}, "items": [],
            })
        if path == "/api/studio/projects/p2/draft":
            return httpx.Response(200, json={
                "item": {"id": "i1"}, "jobs": [_job("j1"), _job("j2")],
            })
        return httpx.Response(404, json={"detail": f"unhandled {path}"})


def _server(fake: FakeKiyora, **settings: Any):
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(fake), base_url="http://kiyora.test",
    )
    return mcp_server.build_server(
        mcp_server.Settings(url="http://kiyora.test", **settings), http,
    )


async def _call(server, name: str, arguments: dict[str, Any] | None = None):
    async with Client(server) as client:
        return await client.call_tool(name, arguments or {})


async def _tool_names(server) -> set[str]:
    async with Client(server) as client:
        return {tool.name for tool in (await client.list_tools()).tools}


async def test_status_reports_readiness_and_queue():
    fake = FakeKiyora()
    fake.queue = {"queue_depth": 2, "running": 1}
    result = await _call(_server(fake), "kiyora_status")
    data = result.structured_content
    assert data["comfy"] == {"state": "ready", "ok": True}
    assert data["queued"] == 2 and data["running"] == 1
    assert data["paid_enabled_for_agents"] is False


async def test_destructive_and_service_actions_are_not_exposed():
    names = await _tool_names(_server(FakeKiyora()))
    assert "kiyora_generate" in names and "kiyora_studio_draft" in names
    forbidden = ("delete", "stop", "restart", "settings", "upload", "stack")
    assert not [n for n in names if any(word in n for word in forbidden)]


async def test_read_only_mode_hides_every_write_tool():
    names = await _tool_names(_server(FakeKiyora(), read_only=True))
    assert "kiyora_status" in names and "kiyora_studio_get_project" in names
    assert not names & {
        "kiyora_generate", "kiyora_cancel_job", "kiyora_studio_draft", "kiyora_studio_lock",
    }


async def test_profiles_hide_paid_unless_enabled():
    local = await _call(_server(FakeKiyora()), "kiyora_list_profiles")
    assert [p["id"] for p in local.structured_content["profiles"]] == ["sdxl_fast"]
    both = await _call(_server(FakeKiyora(), allow_paid=True), "kiyora_list_profiles")
    by_id = {p["id"]: p for p in both.structured_content["profiles"]}
    assert by_id["qwen_image_paid"]["paid"] is True and by_id["sdxl_fast"]["paid"] is False
    assert by_id["sdxl_fast"]["presets"]["quality"]["options"] == ["draft"]


async def test_generate_queues_a_job_tagged_as_mcp():
    fake = FakeKiyora()
    result = await _call(_server(fake), "kiyora_generate", {
        "profile": "sdxl_fast", "prompt": "a teapot", "presets": {"quality": "draft"},
    })
    assert result.structured_content["id"] == "j1"
    posted = next(body for method, path, body in fake.calls if method == "POST")
    assert posted["source"] == "mcp" and posted["presets"] == {"quality": "draft"}


async def test_generate_refuses_a_paid_profile_by_default():
    fake = FakeKiyora()
    result = await _call(_server(fake), "kiyora_generate", {
        "profile": "qwen_image_paid", "prompt": "a teapot",
    })
    assert result.is_error
    assert "paid backend" in result.content[0].text
    assert not [c for c in fake.calls if c[0] == "POST"]


async def test_generate_allows_a_paid_profile_when_enabled():
    fake = FakeKiyora()
    result = await _call(_server(fake, allow_paid=True), "kiyora_generate", {
        "profile": "qwen_image_paid", "prompt": "a teapot",
    })
    assert not result.is_error
    assert [c for c in fake.calls if c[0] == "POST"]


async def test_generate_refuses_when_the_queue_is_full():
    fake = FakeKiyora()
    fake.queue = {"queue_depth": 3, "running": 1}
    result = await _call(_server(fake, max_queue=4), "kiyora_generate", {
        "profile": "sdxl_fast", "prompt": "a teapot",
    })
    assert result.is_error and "limit for agents is 4" in result.content[0].text
    assert not [c for c in fake.calls if c[0] == "POST"]


async def test_generate_can_wait_for_the_result(monkeypatch):
    monkeypatch.setattr(agent_tools, "POLL_S", 0.01)
    fake = FakeKiyora()
    result = await _call(_server(fake), "kiyora_generate", {
        "profile": "sdxl_fast", "prompt": "a teapot", "wait_seconds": 5,
    })
    data = result.structured_content
    assert data["status"] == "succeeded"
    assert data["outputs"][0]["url"] == "http://kiyora.test/media/outputs/j1/a.png"
    assert data["outputs"][0]["download_name"] == "kiyora_v1.0_x.png"


async def test_api_errors_become_tool_errors():
    result = await _call(_server(FakeKiyora()), "kiyora_get_job", {"job_id": "missing"})
    assert result.is_error and "Job not found" in result.content[0].text


async def test_studio_draft_checks_the_projects_profiles():
    fake = FakeKiyora()
    blocked = await _call(_server(fake), "kiyora_studio_draft", {
        "project_id": "p1", "prompt": "a teapot",
    })
    assert blocked.is_error and "qwen_image_paid" in blocked.content[0].text
    assert not [c for c in fake.calls if c[0] == "POST"]


async def test_studio_draft_counts_every_take_against_the_queue():
    fake = FakeKiyora()
    fake.queue = {"queue_depth": 6, "running": 0}
    refused = await _call(_server(fake, max_queue=8), "kiyora_studio_draft", {
        "project_id": "p2", "prompt": "a teapot", "count": 4,
    })
    assert refused.is_error

    fake.queue = {"queue_depth": 0, "running": 0}
    ok = await _call(_server(fake, max_queue=8), "kiyora_studio_draft", {
        "project_id": "p2", "prompt": "a teapot", "count": 2,
    })
    assert not ok.is_error
    assert [t["id"] for t in ok.structured_content["takes"]] == ["j1", "j2"]
    assert ok.structured_content["item_id"] == "i1"


def test_http_transport_refuses_a_non_loopback_host():
    with pytest.raises(SystemExit, match=r"127\.0\.0\.1"):
        mcp_server.run("streamable-http", host="0.0.0.0")
