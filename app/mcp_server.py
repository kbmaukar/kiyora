"""Model Context Protocol server for Kiyora.

A thin adapter over `agent_tools`: every tool calls the running Kiyora HTTP API,
so validation, the single-GPU queue, the paid budget ledger and the rating
policy stay in one place. It never touches the database or ComfyUI directly,
and it leaves out destructive and service-level actions.
"""
from __future__ import annotations

import contextlib
import functools
import io
import logging
import os
from typing import Any

import httpx

from . import config
from .agent_tools import (
    AgentAPI,
    AgentToolError,
    Settings,
    build_tools,
)

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
SERVER_NAME = "kiyora"
INSTRUCTIONS = (
    "Kiyora is a local prompt-to-media studio in front of ComfyUI. Call kiyora_status first; "
    "generation needs ComfyUI to be ready. Jobs run one at a time on a single GPU, so queue "
    "sparingly and prefer wait_seconds or kiyora_wait_for_job over polling. Studio projects "
    "move draft -> lock -> produce: kiyora_studio_draft makes cheap takes, kiyora_studio_lock "
    "fixes the chosen direction, and kiyora_studio_generate_item produces items from it. "
    "Outputs are returned as file paths and URLs; use kiyora_get_output to see an image."
)

__all__ = ["Settings", "build_server", "default_url", "run", "settings_from_env"]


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


def settings_from_env() -> Settings:
    try:
        max_queue = int(os.environ.get("KIYORA_MCP_MAX_QUEUE", "8"))
    except ValueError:
        max_queue = 8
    return Settings(
        url=default_url(),
        token=os.environ.get("KIYORA_MCP_TOKEN", "").strip() or config.UI_TOKEN,
        allow_paid=_flag("KIYORA_MCP_ALLOW_PAID"),
        read_only=_flag("KIYORA_MCP_READ_ONLY"),
        max_queue=max(1, max_queue),
    )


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
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    settings = settings or settings_from_env()
    api = AgentAPI(settings, http)
    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS)

    def translated(func: Any) -> Any:
        @functools.wraps(func)
        async def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return await func(*args, **kwargs)
            except AgentToolError as exc:
                raise ToolError(str(exc)) from exc
        return call

    for tool in build_tools(api, settings):
        server.add_tool(
            translated(tool.func),
            name=tool.name,
            description=tool.description,
            annotations=ToolAnnotations(
                read_only_hint=not tool.writes,
                destructive_hint=False if tool.writes else None,
                open_world_hint=False,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    async def kiyora_get_output(job_id: str, index: int = 0, max_size: int = 1024) -> Any:
        """Return an image output of a job as a picture, scaled to at most max_size pixels."""
        try:
            job = await api.job(job_id)
            data, _ = await api.output_bytes(job, index)
        except AgentToolError as exc:
            raise ToolError(str(exc)) from exc
        return Image(data=downscale(data, min(max(max_size, 64), 2048)), format="jpeg")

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
