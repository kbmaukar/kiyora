from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import actions, config, sandbox

if TYPE_CHECKING:
    from .assistant_providers import OpenCodeProvider

IMAGE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_MESSAGE_CHARS = 20_000
SCREEN_KEEP = 20

# One source for the assistant's identity. The drawer reads it from
# /api/chat/status, and the two agent prompts repeat the same name and voice so
# a fresh session always starts as Kira.
ASSISTANT_IDENTITY = {
    "name": "Kira",
    "role": "Kiyora's studio assistant",
    "tagline": "The thread through Kiyora.",
}

# Curated on purpose: the local catalog lists 23 models, but Kiyora offers the two
# Flash tiers so the choice stays predictable and the free default is explicit.
CURATED_MODELS: tuple[dict, ...] = (
    {
        "id": "opencode/deepseek-v4.1-flash-free",
        "name": "DeepSeek V4.1 Flash Free",
        "provider": "opencode",
        "free": True,
        "context": 200_000,
        "image": True,
        "mode": "guide",
    },
    {
        "id": "opencode-go/deepseek-v4.1-flash",
        "name": "DeepSeek V4.1 Flash",
        "provider": "opencode-go",
        "free": False,
        "context": 625_000,
        "image": True,
        "mode": "admin",
    },
)
_MODEL_IDS = {item["id"] for item in CURATED_MODELS}

# .opencode/opencode.json gives the paid model a 625k window and both tiers a
# 20% buffer, so OpenCode compacts at 160k of the free 200k window and 500k of
# the paid 625k window. Kiyora's pre-flight enforces the same thresholds, keeping
# the configured 12k recent tail.
COMPACT_AT = {
    "opencode/deepseek-v4.1-flash-free": 160_000,
    "opencode-go/deepseek-v4.1-flash": 500_000,
}


class ChatError(RuntimeError):
    """The assistant could not run or returned an invalid request."""


def _opencode_bin() -> str | None:
    candidate = Path(config.OPENCODE_BIN).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which("opencode")


def available() -> bool:
    return _opencode_bin() is not None


def list_models() -> list[dict]:
    """The curated model selector offered in the drawer."""
    return [dict(item) for item in CURATED_MODELS]


def default_model(admin: bool) -> str:
    """Guide uses the free Flash tier; admin uses the paid tier by default."""
    configured = config.CHAT_MODEL_ADMIN if admin else config.CHAT_MODEL_GUIDE
    if configured in _MODEL_IDS:
        return configured
    return CURATED_MODELS[1]["id"] if admin else CURATED_MODELS[0]["id"]


def _accepts_image(model_id: str) -> bool:
    return any(item["id"] == model_id and item["image"] for item in CURATED_MODELS)


def resolve_model(requested: str | None, admin: bool, has_image: bool) -> str:
    """Validate a requested model and fall back for image-only turns."""
    model = (requested or "").strip() or default_model(admin)
    if model not in _MODEL_IDS:
        raise ChatError(f"unknown model: {model}")
    if has_image and not _accepts_image(model):
        fallback = config.CHAT_VISION_MODEL
        model = (
            fallback
            if fallback in _MODEL_IDS and _accepts_image(fallback)
            else default_model(admin)
        )
    return model


def public_status() -> dict:
    return {
        "available": available(),
        "identity": dict(ASSISTANT_IDENTITY),
        "model": default_model(False),
        "vision_model": config.CHAT_VISION_MODEL or default_model(False),
        "models": list_models(),
        "defaults": {"guide": default_model(False), "admin": default_model(True)},
        "agents": {
            "guide": config.CHAT_AGENT_GUIDE,
            "admin": config.CHAT_AGENT_ADMIN,
        },
        "timeout_s": config.CHAT_TIMEOUT_S,
        "max_image_bytes": config.CHAT_MAX_IMAGE_BYTES,
        "sandbox": sandbox.status(),
    }


def resolve_agent_for_runtime(agent: str, root: Path) -> str:
    """Resolve stock agent aliases in the checkout available to this run."""
    configured = config.LEGACY_STOCK_AGENTS.get(
        (agent or "").strip(),
        (agent or "").strip(),
    )
    legacy = next(
        (
            old
            for old, current in config.LEGACY_STOCK_AGENTS.items()
            if current == configured
        ),
        None,
    )
    if legacy is None:
        return configured
    agents_dir = root / ".opencode" / "agents"
    if (agents_dir / f"{configured}.md").is_file():
        return configured
    if (agents_dir / f"{legacy}.md").is_file():
        return legacy
    return configured


def job_suggestions(latest: dict | None) -> list[dict[str, str]]:
    """Prompt chips derived from job history.

    Service-health chips are added by the drawer from its live health poll;
    these two need the database and benefit from the persisted rerun streak,
    so they are computed here instead of from the recent-jobs window.
    """
    if not latest:
        return []
    items: list[dict[str, str]] = []
    if latest.get("status") == "failed":
        job_id = str(latest.get("id") or "")
        items.append({
            "kind": "job_failed",
            "label": "Fix the last failure",
            "q": f"Explain why job {job_id[:8]} failed and give me the exact fix.",
        })
    streak = int(latest.get("rerun_streak") or 0)
    if streak >= 2:
        items.append({
            "kind": "rerun_streak",
            "label": "Stop rerunning",
            "q": f"The last {streak} runs were consecutive reruns. "
                 "Help me stabilise the prompt and settings.",
        })
    return items


def context_info(model_id: str | None, tokens: int | None) -> dict:
    """Shape one context-usage reading for the drawer and the pre-flight."""
    item = next((m for m in CURATED_MODELS if m["id"] == model_id), CURATED_MODELS[0])
    limit = int(item["context"])
    return {
        "model": item["id"],
        "tokens": int(tokens or 0),
        "limit": limit,
        "compact_at": COMPACT_AT.get(item["id"], int(limit * 0.75)),
    }


def usage_tokens(tokens: dict | None) -> int:
    """Context tokens from a step_finish payload, including cache reads."""
    payload = tokens if isinstance(tokens, dict) else {}
    cache = payload.get("cache")
    if not isinstance(cache, dict):
        cache = {}
    return int(payload.get("input") or 0) + int(cache.get("read") or 0)


def needs_compaction(model_id: str | None, tokens: int | None) -> bool:
    threshold = context_info(model_id, 0)["compact_at"]
    return bool(threshold and tokens and int(tokens) >= threshold)


def _parse_usage(raw: str) -> dict | None:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None
    window = data.get("window")
    if not isinstance(window, dict):
        window = {}
    model = window.get("model")
    if not isinstance(model, dict):
        model = {}
    model_id = None
    if model.get("id"):
        model_id = f"{model.get('providerID')}/{model.get('id')}"

    def _int(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    tokens = window.get("measured")
    if tokens is None:
        tokens = data.get("estimatedTotal")
    return {
        "tokens": _int(tokens),
        "limit": _int(window.get("limit")),
        "trigger": _int(window.get("compactionTrigger")),
        "reserve": _int(window.get("reserve")),
        "compacted": bool(data.get("compacted")),
        "compactions": _int(data.get("compactionCount")),
        "model": model_id,
    }


def _decode_image(payload: dict) -> Path:
    """Persist a data-URL image from the browser and return its path."""
    raw = str(payload.get("data") or "")
    if not raw:
        raise ChatError("empty image payload")
    if raw.startswith("data:"):
        header, _, raw = raw.partition(",")
        mime = header[5:].split(";")[0].lower()
    else:
        mime = str(payload.get("mime") or "image/jpeg").lower()
    raw = "".join(raw.split())
    if len(raw) * 3 // 4 > config.CHAT_MAX_IMAGE_BYTES:
        raise ChatError("image is too large")
    try:
        blob = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise ChatError("image is not valid base64") from exc
    if not blob:
        raise ChatError("empty image")
    if len(blob) > config.CHAT_MAX_IMAGE_BYTES:
        raise ChatError("image is too large")
    if not (
        blob.startswith(b"\xff\xd8\xff")
        or blob.startswith(b"\x89PNG\r\n\x1a\n")
        or (blob.startswith(b"RIFF") and blob[8:12] == b"WEBP")
    ):
        raise ChatError("image must be a JPEG, PNG or WebP image")
    if mime not in IMAGE_EXTENSIONS:
        mime = "image/jpeg" if blob.startswith(b"\xff\xd8\xff") else (
            "image/png" if blob.startswith(b"\x89PNG") else "image/webp"
        )
    extension = IMAGE_EXTENSIONS.get(mime, ".jpg")
    target = config.CHAT_DIR / "screens" / f"{uuid.uuid4().hex}{extension}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob)
    _prune_screens()
    return target


def _prune_screens() -> None:
    screens = sorted(
        (config.CHAT_DIR / "screens").glob("*"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for stale in screens[SCREEN_KEEP:]:
        with contextlib.suppress(OSError):
            stale.unlink()


def write_ui_state(state: dict) -> Path:
    """Write the live UI snapshot the assistant reads before answering."""
    text = render_ui_state(state)
    path = config.CHAT_DIR / "ui-state.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(text)
    temp.replace(path)
    return path


def render_ui_state(state: dict) -> str:
    """Render one turn's snapshot without reading shared chat state."""
    payload = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "note": (
            "Live snapshot produced by the Kiyora backend immediately before "
            "this assistant message. Read it for current service, job and screen state."
        ),
        **state,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def _visible_chat_dir(
    policy: sandbox.Policy | None,
    fallback_root: Path | None = None,
) -> Path:
    if policy is not None:
        return sandbox.chat_mount(policy)
    if fallback_root is not None:
        return fallback_root / "data" / "chat"
    return config.CHAT_DIR


def _mode_banner(
    mode: str,
    nsfw: bool,
    policy: sandbox.Policy | None = None,
    fallback_root: Path | None = None,
) -> str:
    """One-line capability banner prepended to each message."""
    adult = "on" if nsfw else "off"
    scope = policy.describe() if policy else "off"
    chat_path = _visible_chat_dir(policy, fallback_root)
    if mode == "admin" and policy is not None and policy.mode == "workspace":
        return (
            "[mode: admin · sandbox: throwaway clone — edit, test and commit only "
            "inside the clone; the real repo and data are read-only; use the "
            f"kiyora_* tools for services; live chat state: {chat_path}; "
            f"nsfw: {adult} · {scope}]"
        )
    if mode == "admin":
        return (
            "[mode: admin · sandbox: repository read-only — inspect, diagnose and "
            "propose patches; do not write the repo; use /tmp for scratch and the "
            f"kiyora_* tools for services; live chat state: {chat_path}; "
            f"nsfw: {adult} · {scope}]"
        )
    return (
        "[mode: guide — live UI state only; no repository, no shell, no logs. "
        f"Read {chat_path}/ui-state.json and {chat_path}/catalog.json, use the "
        f"kiyora_* tools, and act on service failures; nsfw: {adult} · "
        f"sandbox: {scope}]"
    )


def compose_prompt(
    text: str,
    mode: str,
    nsfw: bool,
    policy: sandbox.Policy | None = None,
    fallback_root: Path | None = None,
) -> str:
    """Attach the one-line mode banner so the model needs no file lookup."""
    return f"{_mode_banner(mode, nsfw, policy, fallback_root)}\n\n{text}"


def _clean_prompt_text(text: str) -> str:
    """Remove fences, quotes and a leading 'Prompt:' from a rewrite."""
    value = (text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if value.lower().startswith("prompt:"):
        value = value[7:].strip()
    return value


def _tool_detail(part: dict) -> str:
    state = part.get("state") or {}
    payload = state.get("input") or {}
    for key in ("command", "filePath", "file_path", "path", "pattern", "url", "query", "description", "service", "job_id", "op"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().replace("\n", " ")[:160]
    title = part.get("title") or state.get("title")
    return str(title or "")[:160]


def _short_error(value) -> str:
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, dict):
        return str(value.get("message") or value.get("name") or value)[:500]
    return str(value)[:500]


def _request_id(value: str | None) -> str:
    """Accept a client-supplied handle so Stop works before the first event."""
    if value:
        cleaned = value.strip()
        if 8 <= len(cleaned) <= 64 and all(
            char.isalnum() or char in "-_" for char in cleaned
        ):
            return cleaned
    return uuid.uuid4().hex


async def _opencode_api(
    method: str,
    path: str,
    *,
    body: dict | None = None,
    timeout: float = 15.0,
) -> str | None:
    """Call the shared OpenCode service through the CLI and return its stdout."""
    binary = _opencode_bin()
    if not binary:
        return None
    command = [binary, "api", method, path]
    if body is not None:
        command += ["--data", json.dumps(body)]
    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=4 * 1024 * 1024,
        )
        out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        if process.returncode not in (0, None):
            return None
        return out.decode("utf-8", "replace")
    except (OSError, TimeoutError):
        return None
    finally:
        if process is not None and process.returncode is None:
            with contextlib.suppress(OSError, ProcessLookupError):
                process.kill()


async def session_usage(session_id: str) -> dict | None:
    """Measured context usage for a session, or None when it is unknown."""
    if not session_id:
        return None
    raw = await _opencode_api(
        "get", f"/api/experimental/session/{session_id}/context/usage"
    )
    if not raw:
        return None
    return _parse_usage(raw)


async def compact_session(
    session_id: str,
    *,
    wait: bool = False,
    timeout: float = 20.0,
    interval: float = 0.4,
) -> dict | None:
    """Queue a compaction; optionally wait for it to land.

    OpenCode delivers a compaction before the next model call, so the pre-flight
    queues it and lets the prompt run. The manual action waits briefly for the
    measured context to drop so the drawer can update immediately.
    """
    if not session_id:
        return None
    before = await session_usage(session_id) if wait else None
    if wait and before and before["compacted"] and before["tokens"] == 0:
        # Nothing has been added since the last summary; a new request would be
        # a no-op and only make the caller wait for the timeout.
        return before
    raw = await _opencode_api(
        "post",
        f"/api/session/{session_id}/compact",
        body={"delivery": "steer"},
        timeout=30.0,
    )
    if raw is None:
        return None
    if not wait:
        return {"queued": True, "compacted": False, "tokens": None}

    deadline = time.monotonic() + timeout
    usage = before
    before_count = (before or {}).get("compactions")
    before_tokens = (before or {}).get("tokens")
    while time.monotonic() < deadline:
        await asyncio.sleep(interval)
        latest = await session_usage(session_id)
        if latest is None:
            continue
        usage = latest
        newly_compacted = bool(latest["compacted"]) and not bool(
            (before or {}).get("compacted")
        )
        more_compactions = (
            before_count is not None and latest["compactions"] > before_count
        )
        dropped = before_tokens is not None and latest["tokens"] < before_tokens
        if newly_compacted or more_compactions or dropped:
            return latest
    # The POST succeeded, so the summary is queued even if usage never reported
    # back within the wait budget.
    return usage or {"queued": True, "compacted": False, "tokens": None}


def _terminate(process: asyncio.subprocess.Process | None) -> None:
    if process is None or process.returncode is not None:
        return
    try:
        os.killpg(process.pid, 15)
    except (OSError, ProcessLookupError):
        with contextlib.suppress(ProcessLookupError):
            process.kill()


async def _interrupt_session(session_id: str) -> None:
    """Tell the shared OpenCode service to stop, not just the CLI process."""
    binary = _opencode_bin()
    if not binary:
        return
    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            binary,
            "api",
            "post",
            f"/api/session/{session_id}/interrupt",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(process.wait(), timeout=8)
    except TimeoutError:
        if process is not None and process.returncode is None:
            with contextlib.suppress(OSError, ProcessLookupError):
                process.kill()
    except OSError:
        pass


class ChatManager:
    """Streaming OpenCode manager and optional provider-compatibility source."""

    def __init__(self) -> None:
        # request_id -> {process, session_id, cancelled}
        self._inflight: dict[str, dict] = {}
        self._interrupts: set[asyncio.Task] = set()
        # Last measured input tokens per session, so the pre-flight normally
        # avoids an extra CLI round trip.
        self._usage: dict[str, int] = {}

    def remember_usage(self, session_id: str | None, tokens: int | None) -> None:
        # A measured zero is meaningful after a compaction; keep it so the next
        # pre-flight does not compact again.
        if session_id and tokens is not None:
            self._usage[session_id] = max(0, int(tokens))

    def as_provider(self) -> OpenCodeProvider:
        """Expose the current OpenCode path without changing the active default."""
        from .assistant_providers import (
            OpenCodeProvider,
            ProviderCapabilities,
            ProviderModel,
        )

        capabilities = ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            vision=True,
            tool_calls=True,
            repository_tools=True,
            session_context=True,
        )
        models = (
            ProviderModel(
                id=item["id"],
                name=item["name"],
                provider=OpenCodeProvider.provider_id,
                context_limit=item["context"],
                compact_at=COMPACT_AT.get(item["id"]),
                capabilities=capabilities,
            )
            for item in CURATED_MODELS
        )
        return OpenCodeProvider(self, models=models, available=available)

    async def rewrite_prompt(
        self,
        prompt: str,
        style: str | None = None,
        *,
        model: str | None = None,
        request_id: str | None = None,
    ) -> str:
        """Run Kira's dedicated prompt writer once, without touching chat state."""
        message = (
            "Rewrite the following idea as one prompt for a text-to-image or "
            "video model. Return only the prompt.\n\n"
            + (prompt or "").strip()
        )
        if style and style.strip():
            message += "\n\nStyle direction: " + style.strip()

        parts: list[str] = []
        error: str | None = None
        async for event in self.stream(
            message=message,
            session_id=None,
            admin=False,
            image_payload=None,
            ui_state={},
            model=model or config.CHAT_MODEL_GUIDE,
            request_id=request_id,
            agent=config.CHAT_AGENT_PROMPT,
            ephemeral=True,
        ):
            if event["type"] == "delta":
                parts.append(event.get("text") or "")
            elif event["type"] == "error":
                error = event.get("error") or "Kira returned an error"
            elif event["type"] == "stopped":
                error = "Kira prompt rewrite was cancelled"

        text = _clean_prompt_text("".join(parts))
        if error:
            raise ChatError(error)
        if not text:
            raise ChatError("Kira returned an empty prompt")
        return text

    async def stream(
        self,
        *,
        message: str,
        session_id: str | None,
        admin: bool,
        image_payload: dict | None,
        ui_state: dict,
        model: str | None = None,
        request_id: str | None = None,
        agent: str | None = None,
        ephemeral: bool = False,
        workspace: bool = False,
    ) -> AsyncIterator[dict]:
        binary = _opencode_bin()
        if not binary:
            raise ChatError(
                "opencode CLI not found. Install it or set KIYORA_OPENCODE_BIN."
            )
        text = (message or "").strip()
        if not text:
            raise ChatError("message is required")
        if len(text) > MAX_MESSAGE_CHARS:
            raise ChatError(f"message is too long (max {MAX_MESSAGE_CHARS} characters)")

        attachments: list[Path] = []
        if image_payload:
            attachments.append(_decode_image(image_payload))

        mode = "admin" if admin else "guide"
        nsfw = bool((ui_state.get("settings") or {}).get("nsfw_enabled"))
        chosen_model = resolve_model(model, admin, bool(attachments))
        chosen_agent = agent or (
            config.CHAT_AGENT_ADMIN if admin else config.CHAT_AGENT_GUIDE
        )

        policy: sandbox.Policy | None = None
        fallback_root: Path | None = None
        if not ephemeral:
            # A stable id from the first turn gives every mode one sandbox root
            # for the whole conversation, before OpenCode has assigned one.
            if not session_id:
                session_id = f"ses_{uuid.uuid4().hex}"
            try:
                policy = await asyncio.to_thread(
                    sandbox.resolve_policy,
                    admin=admin,
                    workspace=workspace and admin,
                    session_id=session_id,
                )
            except sandbox.SandboxError as exc:
                raise ChatError(str(exc)) from exc
            normalized_agent = config.LEGACY_STOCK_AGENTS.get(
                (chosen_agent or "").strip(),
                (chosen_agent or "").strip(),
            )
            if policy is None and not admin and normalized_agent == "kira-guide":
                fallback_root = await asyncio.to_thread(
                    sandbox.ensure_guide_root,
                    session_id,
                )

        runtime_root = (
            policy.root
            if policy is not None
            else fallback_root if fallback_root is not None
            else config.ASSETS_DIR
        )
        chosen_agent = resolve_agent_for_runtime(chosen_agent, runtime_root)

        if not ephemeral:
            visible_chat = _visible_chat_dir(policy, fallback_root)
            state = dict(ui_state)
            state["catalog"] = str(visible_chat / "catalog.json")
            state["assistant"] = {
                "agent": chosen_agent,
                "mode": mode,
                "admin": admin,
                "model": chosen_model,
                "nsfw": nsfw,
                "sandbox": None if policy is None else {
                    "mode": policy.mode,
                    "root": str(policy.root),
                },
                "attachments": [
                    str(
                        visible_chat
                        / path.relative_to(config.CHAT_DIR)
                    )
                    for path in attachments
                ],
            }
            write_ui_state(state)
            if fallback_root is not None:
                catalog_path = config.CHAT_DIR / "catalog.json"
                if not catalog_path.is_file():
                    raise ChatError(f"chat catalog is missing: {catalog_path}")
                catalog_content = catalog_path.read_bytes()
                attachment_content = [
                    (
                        path.relative_to(config.CHAT_DIR),
                        path.read_bytes(),
                    )
                    for path in attachments
                ]
                await asyncio.to_thread(
                    sandbox.stage_guide_chat,
                    fallback_root,
                    render_ui_state(state).encode("utf-8"),
                    catalog_content,
                    attachment_content,
                )

            # The mode travels with the message so the model never has to go
            # looking for it in a file. Keep it one line; it is part of the prompt.
            text = compose_prompt(text, mode, nsfw, policy, fallback_root)
        handle = _request_id(request_id)
        while handle in self._inflight:
            handle = uuid.uuid4().hex

        action_token = None
        if not ephemeral:
            action_token = actions.issue(
                mode=mode,
                admin=admin,
                workspace=bool(workspace and admin),
                session_id=session_id,
                request_id=handle,
            )

        command = [
            binary,
            "run",
            "--format",
            "json",
            "--agent",
            chosen_agent,
            "--model",
            chosen_model,
            "--archived",
        ]
        if policy is not None:
            # Tool execution must stay in this process, not the shared daemon.
            command.append("--standalone")
        if session_id:
            command += ["--session", session_id]
        if admin:
            command += ["--auto"]
        for path in attachments:
            shown = path
            if policy is not None or fallback_root is not None:
                shown = _visible_chat_dir(policy, fallback_root) / path.relative_to(
                    config.CHAT_DIR
                )
            command += ["--file", str(shown)]
        command.append(text)

        if policy is not None:
            command = sandbox.wrap(command, policy)
            env = sandbox.child_env()
            workdir = str(policy.root)
        elif fallback_root is not None:
            env = os.environ.copy()
            env["PATH"] = f"{os.path.dirname(binary)}:{env.get('PATH', '')}"
            env.setdefault("NO_COLOR", "1")
            workdir = str(fallback_root)
        else:
            env = os.environ.copy()
            env["PATH"] = f"{os.path.dirname(binary)}:{env.get('PATH', '')}"
            env.setdefault("NO_COLOR", "1")
            workdir = str(config.ASSETS_DIR)
        if action_token:
            # The plugin reads these; they are the only way it can reach Kiyora.
            env["KIYORA_CHAT_ACTION_URL"] = (
                f"http://127.0.0.1:{config.PORT}/api/chat/action"
            )
            env["KIYORA_CHAT_ACTION_TOKEN"] = action_token

        entry: dict = {"process": None, "session_id": session_id, "cancelled": False}
        self._inflight[handle] = entry

        process: asyncio.subprocess.Process | None = None
        stderr_task: asyncio.Task | None = None
        try:
            yield {"type": "start", "request_id": handle}
            # Let the UI show the mode and model the server actually applied.
            yield {"type": "mode", "mode": mode, "admin": admin, "nsfw": nsfw,
                   "model": chosen_model,
                   "sandbox": None if policy is None else policy.mode}

            if session_id and not entry["cancelled"]:
                known_tokens = self._usage.get(session_id)
                if known_tokens is None:
                    usage = await session_usage(session_id)
                    known_tokens = (usage or {}).get("tokens")
                if needs_compaction(chosen_model, known_tokens):
                    threshold = context_info(chosen_model, 0)["compact_at"]
                    yield {
                        "type": "compacting",
                        "tokens": int(known_tokens or 0),
                        "compact_at": threshold,
                        "model": chosen_model,
                    }
                    # OpenCode steers the summary ahead of the queued prompt.
                    queued = await compact_session(session_id)
                    if queued is None:
                        yield {
                            "type": "compact_failed",
                            "error": "could not queue context compaction",
                        }
                    else:
                        self._usage.pop(session_id, None)
                    if entry["cancelled"]:
                        yield {
                            "type": "stopped",
                            "session_id": session_id,
                            "request_id": handle,
                        }
                        return

            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=workdir,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=8 * 1024 * 1024,
                    env=env,
                    start_new_session=True,
                )
            except OSError as exc:
                raise ChatError(f"could not start opencode: {exc}") from exc

            entry["process"] = process
            if entry["cancelled"]:
                _terminate(process)

            stderr_chunks: list[str] = []

            async def drain_stderr() -> None:
                assert process is not None and process.stderr is not None
                while True:
                    line = await process.stderr.readline()
                    if not line:
                        break
                    stderr_chunks.append(line.decode("utf-8", "replace").rstrip())
                    del stderr_chunks[:-20]

            stderr_task = asyncio.create_task(drain_stderr())
            emitted_session = session_id
            seen_parts: set[str] = set()
            text_parts: list[str] = []
            reported_error = False
            tokens: dict = {}
            cost = 0.0
            timed_out = False
            deadline = time.monotonic() + config.CHAT_TIMEOUT_S

            assert process.stdout is not None
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    yield {
                        "type": "error",
                        "error": f"the assistant timed out after {config.CHAT_TIMEOUT_S}s",
                    }
                    break
                try:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=remaining)
                except TimeoutError:
                    timed_out = True
                    yield {
                        "type": "error",
                        "error": f"the assistant timed out after {config.CHAT_TIMEOUT_S}s",
                    }
                    break
                if not line:
                    break
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                event_type = event.get("type")
                part = event.get("part") or {}
                sid = event.get("sessionID") or part.get("sessionID")
                if sid and sid != emitted_session:
                    emitted_session = sid
                    entry["session_id"] = sid
                    yield {"type": "session", "session_id": sid}
                    if entry["cancelled"]:
                        task = asyncio.create_task(_interrupt_session(sid))
                        self._interrupts.add(task)
                        task.add_done_callback(self._interrupts.discard)
                if event_type == "text":
                    part_id = part.get("id")
                    if part_id and part_id in seen_parts:
                        continue
                    if part_id:
                        seen_parts.add(part_id)
                    chunk = part.get("text") or ""
                    if chunk:
                        text_parts.append(chunk)
                        yield {"type": "delta", "text": chunk}
                elif event_type == "tool_use":
                    yield {
                        "type": "tool",
                        "tool": part.get("tool") or "tool",
                        "detail": _tool_detail(part),
                        "status": (part.get("state") or {}).get("status") or "running",
                    }
                elif event_type == "step_finish":
                    tokens = part.get("tokens") or tokens
                    cost += float(part.get("cost") or 0)
                elif event_type == "error":
                    reported_error = True
                    yield {
                        "type": "error",
                        "error": _short_error(event.get("error") or part or event),
                    }

            if timed_out:
                return
            await process.wait()
            if entry["cancelled"]:
                if tokens:
                    self.remember_usage(emitted_session, usage_tokens(tokens))
                yield {
                    "type": "stopped",
                    "session_id": emitted_session,
                    "request_id": handle,
                }
            elif process.returncode not in (0, None) and not text_parts:
                if not reported_error:
                    detail = "\n".join(stderr_chunks[-6:]).strip()
                    yield {
                        "type": "error",
                        "error": f"opencode exited with {process.returncode}"
                        + (f": {detail}" if detail else ""),
                    }
            elif not text_parts:
                if not reported_error:
                    detail = "\n".join(stderr_chunks[-6:]).strip()
                    yield {
                        "type": "error",
                        "error": "the assistant returned no text"
                        + (f": {detail}" if detail else ""),
                    }
            else:
                # input + cache.read matches the session endpoint's measured
                # value and avoids another CLI round trip on every reply.
                context_tokens = usage_tokens(tokens)
                if tokens:
                    self.remember_usage(emitted_session, context_tokens)
                yield {
                    "type": "done",
                    "session_id": emitted_session,
                    "tokens": tokens,
                    "cost": round(cost, 6),
                    "context": context_info(chosen_model, context_tokens),
                }
        finally:
            self._inflight.pop(handle, None)
            actions.revoke(action_token)
            _terminate(process)
            if process is not None and process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except TimeoutError:
                    with contextlib.suppress(OSError, ProcessLookupError):
                        os.killpg(process.pid, 9)
            if stderr_task is not None and not stderr_task.done():
                stderr_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await stderr_task

    async def cancel(self, request_id: str) -> bool:
        """Stop a run so the assistant is free for the next prompt."""
        entry = self._inflight.get(request_id)
        if entry is None:
            return False
        entry["cancelled"] = True
        _terminate(entry.get("process"))
        if entry.get("session_id"):
            # The CLI process may die while the shared service keeps generating.
            task = asyncio.create_task(_interrupt_session(entry["session_id"]))
            self._interrupts.add(task)
            task.add_done_callback(self._interrupts.discard)
        return True

    async def stop_all(self) -> None:
        interrupts = []
        for entry in list(self._inflight.values()):
            entry["cancelled"] = True
            _terminate(entry.get("process"))
            if entry.get("session_id"):
                interrupts.append(
                    asyncio.create_task(_interrupt_session(entry["session_id"]))
                )
        pending = list(self._interrupts)
        pending.extend(interrupts)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
