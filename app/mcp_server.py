"""Model Context Protocol server for Kiyora.

A thin adapter: every tool calls the running Kiyora HTTP API, so validation,
the single-GPU queue, the paid budget ledger and the rating policy stay in one
place. It never touches the database or ComfyUI directly, and it leaves out
destructive and service-level actions (delete, stop, restart, settings).
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from . import config

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "interrupted"})
MAX_WAIT_S = 600
POLL_S = 2.0
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
TAKE_LIMIT = 8
ANCHOR_KEYS = (
    "prompt", "negative", "seed", "media", "job_id", "upload_id", "continue_from", "profile",
)
SERVER_NAME = "kiyora"
INSTRUCTIONS = (
    "Kiyora is a local prompt-to-media studio in front of ComfyUI. Call kiyora_status first; "
    "generation needs ComfyUI to be ready. Jobs run one at a time on a single GPU, so queue "
    "sparingly and prefer wait_seconds or kiyora_wait_for_job over polling. Studio projects "
    "move draft -> lock -> produce: kiyora_studio_draft makes cheap takes, kiyora_studio_lock "
    "fixes the chosen direction, and kiyora_studio_generate_item produces items from it. "
    "Outputs are returned as file paths and URLs; use kiyora_get_output to see an image."
)


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def default_url() -> str:
    """The URL of the running UI, following `kiyora start -p PORT` when it wrote a port file."""
    explicit = os.environ.get("KIYORA_MCP_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    port = config.PORT
    with contextlib.suppress(OSError, ValueError):
        port = int((config.STATE_DIR / "kiyora-ui.port").read_text(encoding="utf-8").strip())
    host = config.HOST if config.HOST not in {"0.0.0.0", "::", ""} else "127.0.0.1"
    return f"http://{host}:{port}"


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = ""
    allow_paid: bool = False
    read_only: bool = False
    max_queue: int = 8

    @classmethod
    def from_env(cls) -> Settings:
        try:
            max_queue = int(os.environ.get("KIYORA_MCP_MAX_QUEUE", "8"))
        except ValueError:
            max_queue = 8
        return cls(
            url=default_url(),
            token=os.environ.get("KIYORA_MCP_TOKEN", "").strip() or config.UI_TOKEN,
            allow_paid=_flag("KIYORA_MCP_ALLOW_PAID"),
            read_only=_flag("KIYORA_MCP_READ_ONLY"),
            max_queue=max(1, max_queue),
        )


def slim_job(job: dict[str, Any], base_url: str = "") -> dict[str, Any]:
    """The fields an agent needs from a job snapshot, with absolute output URLs and file paths."""
    outputs = []
    for output in job.get("outputs") or []:
        rel = str(output.get("path") or "")
        path = config.OUTPUT_DIR / rel if rel else None
        outputs.append({
            "kind": output.get("kind"),
            "url": f"{base_url}{output.get('url') or ''}",
            "file": str(path) if path is not None and path.is_file() else None,
            "download_name": output.get("download_name"),
        })
    maximum = int(job.get("progress_max") or 0)
    value = int(job.get("progress_value") or 0)
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "profile": job.get("profile"),
        "prompt": job.get("prompt"),
        "title": job.get("title"),
        "error": job.get("error"),
        "progress": round(value / maximum, 3) if maximum else None,
        "eta_s": job.get("eta_s"),
        "project_id": job.get("project_id"),
        "item_id": job.get("item_id"),
        "outputs": outputs,
    }


def slim_profile(profile: dict[str, Any]) -> dict[str, Any]:
    presets = {
        axis: {
            "default": spec.get("default"),
            "options": [o.get("value") for o in spec.get("options") or []],
        }
        for axis, spec in (profile.get("presets") or {}).items()
        if isinstance(spec, dict)
    }
    fields = [
        {"key": f.get("key"), "type": f.get("type"), "default": f.get("default")}
        for f in profile.get("fields") or []
        if isinstance(f, dict)
    ]
    return {
        "id": profile.get("id"),
        "name": profile.get("name"),
        "description": profile.get("description"),
        "kind": profile.get("kind"),
        "available": bool(profile.get("available")) and bool(profile.get("enabled", True)),
        "requires_input": profile.get("requires_input"),
        "max_inputs": profile.get("max_inputs"),
        "supports_loras": profile.get("supports_loras"),
        "prompt_optional": profile.get("prompt_optional"),
        "paid": "local" not in (profile.get("modes") or ["local"]),
        "estimate_usd": profile.get("estimate_usd"),
        "presets": presets,
        "fields": fields,
    }


def slim_project(project: dict[str, Any], base_url: str = "") -> dict[str, Any]:
    settings = project.get("settings") or {}
    items = []
    for item in project.get("items") or []:
        takes = [slim_job(job, base_url) for job in (item.get("jobs") or [])[:TAKE_LIMIT]]
        items.append({
            "id": item.get("id"),
            "label": item.get("label"),
            "kind": item.get("kind"),
            "prompt": item.get("prompt"),
            "state": item.get("state"),
            "chosen_job_id": item.get("chosen_job_id"),
            "active_job_id": item.get("active_job_id"),
            "takes": takes,
        })
    anchor = project.get("anchor") or {}
    return {
        "id": project.get("id"),
        "name": project.get("name"),
        "kind": project.get("kind"),
        "template": project.get("template"),
        "stage": project.get("stage"),
        "anchor": {key: anchor[key] for key in ANCHOR_KEYS if key in anchor},
        "settings": {
            key: settings.get(key)
            for key in (
                "draft_profile", "produce_profile", "animate_profile",
                "continue_from", "description",
            )
        },
        "items": items,
    }


class KiyoraAPI:
    """Calls the Kiyora HTTP API and turns failures into tool errors."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        from mcp.server.mcpserver.exceptions import ToolError

        self.settings = settings
        self._error = ToolError
        headers = {"X-API-Token": settings.token} if settings.token else {}
        self.http = http or httpx.AsyncClient(
            base_url=settings.url, headers=headers, timeout=httpx.Timeout(30.0),
        )

    async def call(self, method: str, path: str, *, json: Any = None, params: Any = None) -> Any:
        try:
            response = await self.http.request(method, path, json=json, params=params)
        except httpx.ConnectError as exc:
            raise self._error(
                f"Kiyora is not reachable at {self.settings.url}. Start it with `kiyora start`."
            ) from exc
        except httpx.HTTPError as exc:
            raise self._error(f"Kiyora request failed: {exc}") from exc
        if response.status_code == 401:
            raise self._error("Kiyora rejected the token. Set KIYORA_MCP_TOKEN to the UI token.")
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise self._error(f"Kiyora refused the request ({response.status_code}): {detail}")
        return response.json()

    async def paid_profile_ids(self) -> set[str]:
        data = await self.call("GET", "/api/profiles", params={"mode": "paid"})
        return {
            str(p["id"]) for p in data.get("profiles", [])
            if "local" not in (p.get("modes") or ["local"])
        }

    async def require_local(self, *profile_ids: str | None) -> None:
        """Refuse remote/paid profiles unless the operator enabled them."""
        if self.settings.allow_paid:
            return
        wanted = {p for p in profile_ids if p}
        blocked = wanted & await self.paid_profile_ids() if wanted else set()
        if blocked:
            raise self._error(
                f"{', '.join(sorted(blocked))} runs on a paid backend. Paid generation is off "
                "for agents; the operator can set KIYORA_MCP_ALLOW_PAID=1 to allow it."
            )

    async def require_capacity(self, adding: int = 1) -> None:
        metrics = await self.call("GET", "/api/metrics")
        depth = int(metrics.get("queue_depth") or 0) + int(metrics.get("running") or 0)
        if depth + adding > self.settings.max_queue:
            raise self._error(
                f"The queue holds {depth} job(s) and the limit for agents is "
                f"{self.settings.max_queue}. Wait for jobs to finish or cancel some."
            )

    async def job(self, job_id: str) -> dict[str, Any]:
        return await self.call("GET", f"/api/jobs/{job_id}")

    async def wait(self, job_id: str, timeout_s: float) -> dict[str, Any]:
        deadline = time.monotonic() + min(max(timeout_s, 0), MAX_WAIT_S)
        job = await self.job(job_id)
        while job.get("status") not in TERMINAL and time.monotonic() < deadline:
            await asyncio.sleep(min(POLL_S, max(deadline - time.monotonic(), 0.05)))
            job = await self.job(job_id)
        return job

    async def finish(self, job: dict[str, Any], wait_seconds: int) -> dict[str, Any]:
        if wait_seconds > 0 and job.get("status") not in TERMINAL:
            job = await self.wait(str(job["id"]), wait_seconds)
        return slim_job(job, self.settings.url)

    async def output_bytes(self, job: dict[str, Any], index: int) -> tuple[bytes, str]:
        outputs = job.get("outputs") or []
        if not 0 <= index < len(outputs):
            raise self._error(f"Job has {len(outputs)} output(s); index {index} is out of range.")
        output = outputs[index]
        if output.get("kind") != "image":
            raise self._error(
                f"Output {index} is a {output.get('kind')}; open its file or URL instead."
            )
        response = await self.http.get(output["url"])
        if response.status_code >= 400:
            raise self._error(f"Could not read the output ({response.status_code}).")
        return response.content, str(output.get("path") or "")


def downscale(data: bytes, max_side: int) -> bytes:
    """A JPEG small enough to hand to a model as an image."""
    from PIL import Image as PILImage

    with PILImage.open(io.BytesIO(data)) as image:
        image = image.convert("RGB")
        image.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=85)
        return buffer.getvalue()


def build_server(
    settings: Settings | None = None,
    http: httpx.AsyncClient | None = None,
) -> Any:
    from mcp.server.mcpserver import Image, MCPServer
    from mcp.types import ToolAnnotations

    settings = settings or Settings.from_env()
    api = KiyoraAPI(settings, http)
    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS)
    read = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    write = ToolAnnotations(
        read_only_hint=False, destructive_hint=False, open_world_hint=False,
    )

    def tool(annotations: Any, *, writes: bool = False):
        """Register a tool, skipping the writing ones in read-only mode."""
        def register(func: Any) -> Any:
            if writes and settings.read_only:
                return func
            return server.tool(annotations=annotations)(func)
        return register

    @tool(read)
    async def kiyora_status() -> dict[str, Any]:
        """Report whether Kiyora, ComfyUI and the prompt LLM are ready, and the queue depth."""
        health = await api.call("GET", "/api/health")
        metrics = await api.call("GET", "/api/metrics")
        return {
            "app": health.get("app"),
            "version": health.get("version"),
            "comfy": {k: (health.get("comfy") or {}).get(k) for k in ("state", "ok")},
            "llm": {k: (health.get("llm") or {}).get(k) for k in ("state", "ok")},
            "queued": metrics.get("queue_depth"),
            "running": metrics.get("running"),
            "paid_enabled_for_agents": settings.allow_paid,
            "read_only": settings.read_only,
        }

    @tool(read)
    async def kiyora_list_profiles(
        kind: str | None = None, include_unavailable: bool = False,
    ) -> dict[str, Any]:
        """List workflow profiles (models) with their presets, fields and input limits.

        kind filters by image, video or utility. Profiles whose models are missing are
        hidden unless include_unavailable is true.
        """
        data = await api.call("GET", "/api/profiles")
        profiles = [slim_profile(p) for p in data.get("profiles", [])]
        if settings.allow_paid:
            paid = await api.call("GET", "/api/profiles", params={"mode": "paid"})
            known = {p["id"] for p in profiles}
            profiles += [
                slim_profile(p) for p in paid.get("profiles", []) if p.get("id") not in known
            ]
        if kind:
            profiles = [p for p in profiles if p["kind"] == kind]
        if not include_unavailable:
            profiles = [p for p in profiles if p["available"]]
        return {"profiles": profiles}

    @tool(read)
    async def kiyora_list_jobs(status: str | None = None, limit: int = 20) -> dict[str, Any]:
        """List recent jobs, newest first. status may be queued, running, succeeded, failed or cancelled."""
        params: dict[str, Any] = {"limit": min(max(limit, 1), 50)}
        if status:
            params["status"] = status
        data = await api.call("GET", "/api/jobs", params=params)
        return {
            "total": data.get("total"),
            "jobs": [slim_job(job, settings.url) for job in data.get("jobs", [])],
        }

    @tool(read)
    async def kiyora_get_job(job_id: str) -> dict[str, Any]:
        """Get one job's status, progress, error and output paths."""
        return slim_job(await api.job(job_id), settings.url)

    @tool(read)
    async def kiyora_wait_for_job(job_id: str, timeout_seconds: int = 120) -> dict[str, Any]:
        """Wait until a job finishes or the timeout (max 600 s) passes, then return its state."""
        return slim_job(await api.wait(job_id, timeout_seconds), settings.url)

    @tool(read)
    async def kiyora_get_output(job_id: str, index: int = 0, max_size: int = 1024) -> Any:
        """Return an image output of a job as a picture, scaled to at most max_size pixels."""
        job = await api.job(job_id)
        data, _ = await api.output_bytes(job, index)
        return Image(data=downscale(data, min(max(max_size, 64), 2048)), format="jpeg")

    @tool(read)
    async def kiyora_studio_templates() -> dict[str, Any]:
        """List Studio starter templates (id, name, media kind, item labels)."""
        data = await api.call("GET", "/api/studio/templates")
        return {"templates": [
            {
                "id": t.get("id"),
                "name": t.get("name"),
                "kind": t.get("kind"),
                "description": t.get("description"),
                "items": [i.get("label") for i in t.get("items") or []],
                "draft_prompt": t.get("draft_prompt"),
            }
            for t in data.get("templates", [])
        ]}

    @tool(read)
    async def kiyora_studio_list_projects() -> dict[str, Any]:
        """List Studio projects with their stage (draft, locked, producing) and media kind."""
        data = await api.call("GET", "/api/studio/projects")
        projects = data.get("projects", data) if isinstance(data, dict) else data
        return {"projects": [
            {key: p.get(key) for key in ("id", "name", "kind", "template", "stage", "updated_at")}
            for p in projects
        ]}

    @tool(read)
    async def kiyora_studio_get_project(project_id: str) -> dict[str, Any]:
        """Get a Studio project: locked direction, settings, board items and their takes."""
        return slim_project(
            await api.call("GET", f"/api/studio/projects/{project_id}"), settings.url,
        )

    @tool(write, writes=True)
    async def kiyora_generate(
        profile: str,
        prompt: str,
        negative: str = "",
        presets: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        input_ids: list[str] | None = None,
        wait_seconds: int = 0,
    ) -> dict[str, Any]:
        """Queue one generation job.

        presets picks values from the profile's preset axes (for example
        {"quality": "draft", "aspect": "16:9"}); params sets profile fields such as seed.
        input_ids are upload ids for edit profiles (see kiyora_use_output_as_input).
        With wait_seconds > 0 the call waits that long for the result (max 600).
        """
        await api.require_local(profile)
        await api.require_capacity()
        job = await api.call("POST", "/api/jobs", json={
            "profile": profile,
            "prompt": prompt,
            "negative": negative,
            "presets": presets or {},
            "params": params or {},
            "inputs": input_ids or [],
            "input_id": (input_ids or [None])[0],
            "source": "mcp",
        })
        return await api.finish(job, wait_seconds)

    @tool(write, writes=True)
    async def kiyora_revise_job(
        job_id: str, revision: str, profile: str | None = None, wait_seconds: int = 0,
    ) -> dict[str, Any]:
        """Use a finished output as the reference and apply a text revision to it."""
        await api.require_local(profile)
        await api.require_capacity()
        payload: dict[str, Any] = {"revision": revision}
        if profile:
            payload["profile"] = profile
        job = await api.call("POST", f"/api/jobs/{job_id}/revise", json=payload)
        return await api.finish(job, wait_seconds)

    @tool(write, writes=True)
    async def kiyora_use_output_as_input(job_id: str) -> dict[str, Any]:
        """Register a job's first output as a reference upload and return its id for input_ids."""
        upload = await api.call("POST", f"/api/jobs/{job_id}/use-as-input")
        return {key: upload.get(key) for key in ("id", "kind", "original_name")}

    @tool(write, writes=True)
    async def kiyora_cancel_job(job_id: str) -> dict[str, Any]:
        """Cancel a queued or running job."""
        return slim_job(await api.call("POST", f"/api/jobs/{job_id}/cancel"), settings.url)

    @tool(write, writes=True)
    async def kiyora_studio_create_project(
        name: str, template: str = "single", settings_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a Studio project from a template (see kiyora_studio_templates)."""
        project = await api.call("POST", "/api/studio/projects", json={
            "name": name, "template": template, "settings": settings_override or {},
        })
        return slim_project(project, settings.url)

    @tool(write, writes=True)
    async def kiyora_studio_add_items(
        project_id: str, items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Add board items. Each item is an object like {"label": "Front", "prompt": "..."}."""
        project = await api.call(
            "POST", f"/api/studio/projects/{project_id}/items", json={"items": items},
        )
        return slim_project(project, settings.url)

    async def _require_project_local(project_id: str, *extra: str | None) -> None:
        if settings.allow_paid:
            return
        project = await api.call("GET", f"/api/studio/projects/{project_id}")
        project_settings = project.get("settings") or {}
        await api.require_local(
            *extra,
            *(project_settings.get(k) for k in ("draft_profile", "produce_profile", "animate_profile")),
        )

    @tool(write, writes=True)
    async def kiyora_studio_draft(
        project_id: str, prompt: str, count: int = 4, profile: str | None = None,
        wait_seconds: int = 0,
    ) -> dict[str, Any]:
        """Draft cheap takes (1-8, random seeds) of a prompt so a direction can be chosen."""
        count = min(max(count, 1), 8)
        await _require_project_local(project_id, profile)
        await api.require_capacity(count)
        data = await api.call("POST", f"/api/studio/projects/{project_id}/draft", json={
            "prompt": prompt, "count": count, "profile": profile,
        })
        jobs = [await api.finish(job, wait_seconds) for job in data.get("jobs", [])]
        return {"item_id": (data.get("item") or {}).get("id"), "takes": jobs}

    @tool(write, writes=True)
    async def kiyora_studio_lock(
        project_id: str, job_id: str, continue_from: str | None = None,
    ) -> dict[str, Any]:
        """Lock a finished take as the project's direction. continue_from is edit, seed or animate."""
        project = await api.call("POST", f"/api/studio/projects/{project_id}/lock", json={
            "job_id": job_id, "continue_from": continue_from,
        })
        return slim_project(project, settings.url)

    @tool(write, writes=True)
    async def kiyora_studio_generate_item(
        project_id: str, item_id: str, prompt_revision: str = "",
        params: dict[str, Any] | None = None, wait_seconds: int = 0,
    ) -> dict[str, Any]:
        """Produce a take for a board item from the locked direction.

        prompt_revision adds extra direction to the item's prompt; params overrides item params.
        """
        await _require_project_local(project_id)
        await api.require_capacity()
        payload: dict[str, Any] = {"params": params or {}}
        if prompt_revision.strip():
            payload["revision"] = prompt_revision.strip()
        job = await api.call(
            "POST", f"/api/studio/projects/{project_id}/items/{item_id}/generate", json=payload,
        )
        return await api.finish(job, wait_seconds)

    @tool(write, writes=True)
    async def kiyora_studio_accept(project_id: str, item_id: str, job_id: str) -> dict[str, Any]:
        """Accept a finished take as the item's chosen result; it becomes the continuity reference."""
        project = await api.call(
            "POST", f"/api/studio/projects/{project_id}/items/{item_id}/accept",
            json={"job_id": job_id},
        )
        return slim_project(project, settings.url)

    return server


def run(transport: str = "stdio", host: str = "127.0.0.1", port: int = 7861) -> None:
    """Serve over stdio (default) or streamable HTTP, which stays on loopback."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if transport == "stdio":
        build_server().run("stdio")
        return
    if host not in LOOPBACK:
        raise SystemExit("The HTTP transport has no authentication; bind to 127.0.0.1 only.")
    build_server().run("streamable-http", host=host, port=port)
