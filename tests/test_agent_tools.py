"""The tool policy and serialization, exercised without the MCP SDK.

`tests/test_mcp_server.py` covers the SDK boundary; everything the tools decide
(paid gating, queue limit, project checks, result shape) is checked here.
"""
from __future__ import annotations

from typing import Any

import pytest
from fake_kiyora import FakeKiyora, client
from pydantic import ValidationError

from app import agent_tools
from app.agent_tools import AgentAPI, AgentToolError, Settings


@pytest.fixture
async def fake():
    return FakeKiyora()


@pytest.fixture
async def make_api(fake):
    clients = []

    def make(**settings: Any) -> AgentAPI:
        http = client(fake)
        clients.append(http)
        return AgentAPI(Settings(url="http://kiyora.test", **settings), http)

    yield make
    for http in clients:
        await http.aclose()


async def run(api: AgentAPI, name: str, **arguments: Any) -> Any:
    return await agent_tools.get_tool(name).invoke(api, arguments)


async def test_status_reports_readiness_and_queue(fake, make_api):
    fake.queue = {"queue_depth": 2, "running": 1}
    data = await run(make_api(), "kiyora_status")
    assert data["comfy"] == {"state": "ready", "ok": True}
    assert data["queued"] == 2 and data["running"] == 1
    assert data["paid_enabled_for_agents"] is False


def test_registry_leaves_out_destructive_actions_and_honours_read_only():
    everything = {t.name for t in agent_tools.tools(Settings(url=""))}
    forbidden = ("delete", "stop", "restart", "settings", "upload", "stack")
    assert not [n for n in everything if any(word in n for word in forbidden)]
    read_only = {t.name for t in agent_tools.tools(Settings(url="", read_only=True))}
    assert "kiyora_status" in read_only and "kiyora_studio_get_project" in read_only
    assert not read_only & {"kiyora_generate", "kiyora_cancel_job", "kiyora_studio_lock"}
    kira = {t.name for t in agent_tools.tools(Settings(url=""), kira=True)}
    assert "kiyora_status" not in kira and "kiyora_generate" in kira


async def test_invoke_validates_arguments_and_fills_defaults(make_api):
    with pytest.raises(ValidationError):
        await run(make_api(), "kiyora_generate", profile="sdxl_fast")
    with pytest.raises(ValidationError):
        await run(make_api(), "kiyora_generate", profile="sdxl_fast", prompt="x", extra=1)
    schema = agent_tools.get_tool("kiyora_generate").input_schema
    assert schema["required"] == ["profile", "prompt"]
    assert "api" not in schema["properties"]


async def test_profiles_hide_paid_unless_enabled(make_api):
    local = await run(make_api(), "kiyora_list_profiles")
    assert [p["id"] for p in local["profiles"]] == ["sdxl_fast"]
    both = await run(make_api(allow_paid=True), "kiyora_list_profiles")
    by_id = {p["id"]: p for p in both["profiles"]}
    assert by_id["qwen_image_paid"]["paid"] is True and by_id["sdxl_fast"]["paid"] is False
    assert by_id["sdxl_fast"]["presets"]["quality"]["options"] == ["draft"]


async def test_generate_queues_a_job_tagged_with_its_source(fake, make_api):
    result = await run(
        make_api(), "kiyora_generate",
        profile="sdxl_fast", prompt="a teapot", presets={"quality": "draft"},
    )
    assert result["id"] == "j1"
    assert fake.posts[0]["source"] == "mcp" and fake.posts[0]["presets"] == {"quality": "draft"}


async def test_generate_refuses_a_paid_profile_by_default(fake, make_api):
    with pytest.raises(AgentToolError, match="paid backend"):
        await run(make_api(), "kiyora_generate", profile="qwen_image_paid", prompt="x")
    assert not fake.posts
    await run(make_api(allow_paid=True), "kiyora_generate", profile="qwen_image_paid", prompt="x")
    assert fake.posts


async def test_generate_refuses_when_the_queue_is_full(fake, make_api):
    fake.queue = {"queue_depth": 3, "running": 1}
    with pytest.raises(AgentToolError, match="limit for agents is 4"):
        await run(make_api(max_queue=4), "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert not fake.posts


async def test_generate_can_wait_for_the_result(monkeypatch, make_api):
    monkeypatch.setattr(agent_tools, "POLL_S", 0.01)
    data = await run(
        make_api(), "kiyora_generate", profile="sdxl_fast", prompt="x", wait_seconds=5,
    )
    assert data["status"] == "succeeded"
    assert data["outputs"][0]["url"] == "http://kiyora.test/media/outputs/j1/a.png"
    assert data["outputs"][0]["download_name"] == "kiyora_v1.0_x.png"


async def test_api_errors_become_tool_errors(make_api):
    with pytest.raises(AgentToolError, match="Job not found"):
        await run(make_api(), "kiyora_get_job", job_id="missing")


async def test_studio_draft_checks_the_projects_profiles(fake, make_api):
    with pytest.raises(AgentToolError, match="qwen_image_paid"):
        await run(make_api(), "kiyora_studio_draft", project_id="p1", prompt="x")
    assert not fake.posts


async def test_studio_draft_counts_every_take_against_the_queue(fake, make_api):
    fake.queue = {"queue_depth": 6, "running": 0}
    with pytest.raises(AgentToolError):
        await run(make_api(max_queue=8), "kiyora_studio_draft", project_id="p2", prompt="x", count=4)
    fake.queue = {"queue_depth": 0, "running": 0}
    data = await run(make_api(max_queue=8), "kiyora_studio_draft", project_id="p2", prompt="x", count=2)
    assert [t["id"] for t in data["takes"]] == ["j1", "j2"] and data["item_id"] == "i1"
