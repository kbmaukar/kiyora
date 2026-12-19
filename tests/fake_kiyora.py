"""A stand-in for the Kiyora HTTP API, shared by the agent-tool and MCP tests."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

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


def job(job_id: str = "j1", status: str = "queued", **extra: Any) -> dict[str, Any]:
    return {
        "id": job_id, "status": status, "profile": "sdxl_fast", "prompt": "a teapot",
        "progress_value": 5, "progress_max": 10, "outputs": [], **extra,
    }


class FakeKiyora:
    """Records the calls it receives and answers the few routes the tools use."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.queue = {"queue_depth": 0, "running": 0}
        self.polls = 0
        self.polled: list[str] = []
        self.fail_reads = False
        self.agent_policy: int | None = 1
        self.queue_status: int | None = None  # force an HTTP error on /api/queue
        self.queue_unreachable = False
        self.draft_partial = False
        self.read_delay = 0.0

    @property
    def posts(self) -> list[Any]:
        return [body for method, _, body in self.calls if method == "POST"]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        self.headers.append(request.headers)
        if path == "/api/health":
            return httpx.Response(200, json={
                "app": "Kiyora", "version": "1.0.0",
                "comfy": {"state": "ready", "ok": True, "pid": 1},
                "llm": {"state": "stopped", "ok": False},
            })
        if path == "/api/queue":
            if self.queue_unreachable:
                raise httpx.ConnectError("connection refused", request=request)
            if self.queue_status:
                return httpx.Response(self.queue_status, json={"detail": "nope"})
            if self.agent_policy is None:  # an older server without the route
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(200, json={
                "queued": self.queue["queue_depth"], "running": self.queue["running"],
                "agent_policy": self.agent_policy,
            })
        if path == "/api/metrics":
            return httpx.Response(200, json=self.queue)
        if path == "/api/profiles":
            if request.url.params.get("mode") == "paid":
                return httpx.Response(200, json={"profiles": PROFILES[1:]})
            return httpx.Response(200, json={"profiles": PROFILES[:1]})
        if path == "/api/jobs" and request.method == "POST":
            return httpx.Response(200, json=job())
        if path in {"/api/jobs/j1", "/api/jobs/j2"}:
            job_id = path.rsplit("/", 1)[1]
            if self.fail_reads:
                raise httpx.ReadTimeout("status read timed out", request=request)
            if self.read_delay:
                await asyncio.sleep(self.read_delay)
            self.polls += 1
            self.polled.append(job_id)
            done = self.polls >= 2
            return httpx.Response(200, json=job(
                job_id,
                status="succeeded" if done else "running",
                outputs=[{"path": f"{job_id}/a.png", "url": f"/media/outputs/{job_id}/a.png",
                          "kind": "image", "download_name": "kiyora_v1.0_x.png"}] if done else [],
            ))
        if path == "/api/jobs/missing":
            return httpx.Response(404, json={"detail": "Job not found"})
        if path == "/api/studio/projects/p2/draft":
            if self.draft_partial:
                return httpx.Response(502, json={
                    "detail": "Renderer lost (1 of 2 takes queued; the draft item and its "
                              "queued takes stay on the board)",
                    "partial": True, "item": {"id": "i1"}, "jobs": [job("j1")], "remaining": 1,
                })
            return httpx.Response(200, json={
                "item": {"id": "i1"}, "jobs": [job("j1"), job("j2")],
            })
        return httpx.Response(404, json={"detail": f"unhandled {path}"})


def client(fake: FakeKiyora) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(fake), base_url="http://kiyora.test")
