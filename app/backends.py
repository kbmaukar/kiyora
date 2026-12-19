"""ComfyUI backends.

A backend is anything that speaks the ComfyUI HTTP API. The local GPU is the
default; a remote backend lets large models run on rented/HF infrastructure
while Kiyora keeps its own queue, history and metrics.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from . import config, overlays, rating_policy
from .comfy import ComfyClient
from .logging_setup import log

DEFAULT_ID = "local"


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


@dataclass
class Backend:
    id: str
    label: str
    url: str
    kind: str = "remote"          # "local" | "remote"
    token: str = ""
    check_models: bool = True
    enabled: bool = True
    notes: str = ""
    tier: str = "standard"        # "standard" | "paid"
    hourly_usd: float = 0.0
    estimate_usd: float = 0.0
    max_usd: float = 0.0
    nsfw_allowed: bool = True
    rating: str = "public"
    origin: str = "core"
    _client: ComfyClient | None = None

    @property
    def is_local(self) -> bool:
        return self.kind == "local"

    @property
    def is_paid(self) -> bool:
        return self.tier == "paid"

    def client(self) -> ComfyClient:
        if self._client is None:
            headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
            self._client = ComfyClient(self.url, headers=headers)
        return self._client

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "url": self.url,
            "check_models": self.check_models,
            "enabled": self.enabled,
            "notes": self.notes,
            "has_token": bool(self.token),
            "tier": self.tier,
            "hourly_usd": self.hourly_usd,
            "estimate_usd": self.estimate_usd,
            "max_usd": self.max_usd,
            "nsfw_allowed": self.nsfw_allowed,
            "rating": self.rating,
        }

    def describe(self) -> str:
        return f"{self.id} ({self.url})"


class BackendRegistry:
    def __init__(self) -> None:
        self.backends: dict[str, Backend] = {}
        self.default_id: str = DEFAULT_ID

    def load(self) -> dict[str, Backend]:
        entries: list[dict[str, Any]] | None = None
        raw_by_id: dict[str, dict[str, Any]] = {}
        origin_by_id: dict[str, str] = {}
        plan = overlays.load_plan()
        overlays.validate_resource(plan, "backends")
        overlay_paths = [
            root if root.is_file() else root / "backends.json"
            for root in plan.roots("backends")
        ]
        env_selected = config.path_from_environment("KIYORA_BACKENDS_FILE")
        if env_selected and not overlay_paths:
            paths = [config.BACKENDS_FILE]
            base_path = None
        elif env_selected:
            base_path = config.BACKENDS_FILE_BASE
            paths = [base_path, *overlay_paths, config.BACKENDS_FILE]
        else:
            base_path = config.BACKENDS_FILE
            paths = [base_path, *overlay_paths]
        if overlay_paths and (base_path is None or not base_path.is_file()):
            raw_by_id[DEFAULT_ID] = {
                "id": DEFAULT_ID,
                "label": "Local GPU",
                "kind": "local",
                "url": config.COMFY_URL,
                "check_models": True,
            }
        overlay_sources = {path.resolve() for path in overlay_paths}
        for path in paths:
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                file_entries = data.get("backends") if isinstance(data, dict) else None
                if not isinstance(file_entries, list):
                    raise ValueError("backends must be an array")
                if data.get("default"):
                    if not isinstance(data["default"], str):
                        raise ValueError("default must be a string")
                    self.default_id = data["default"].strip()
                for raw in file_entries:
                    if not isinstance(raw, dict) or not raw.get("id"):
                        raise ValueError("backend id is required")
                    rating = raw.get("rating", "public")
                    if (
                        not isinstance(rating, str)
                        or rating not in {"public", "sfw", "nsfw"}
                    ):
                        raise ValueError("backend rating must be public, sfw or nsfw")
                    if not rating_policy.current().allows(
                        rating,
                        (
                            "overlay"
                            if path.resolve() in overlay_sources
                            else (
                                "environment"
                                if config.path_from_environment("KIYORA_BACKENDS_FILE")
                                else "core"
                            )
                        ),
                    ):
                        raw = {**raw, "enabled": False}
                    raw_by_id[str(raw["id"])] = raw
                    origin_by_id[str(raw["id"])] = (
                        "overlay"
                        if path.resolve() in overlay_sources
                        else (
                            "environment"
                            if config.path_from_environment("KIYORA_BACKENDS_FILE")
                            else "core"
                        )
                    )
            except Exception as exc:
                if path.resolve() in overlay_sources:
                    raise overlays.OverlayError(
                        f"{path}: invalid backend registry: {exc}"
                    ) from exc
                log.exception("backends_file_invalid path=%s error=%s", path, exc)
        entries = list(raw_by_id.values()) or None

        if not entries:
            entries = [{
                "id": DEFAULT_ID,
                "label": "Local GPU",
                "kind": "local",
                "url": config.COMFY_URL,
                "check_models": True,
            }]

        backends: dict[str, Backend] = {}
        for entry in entries:
            try:
                backend_id = str(entry.get("id") or "").strip()
                url = str(entry.get("url") or "").strip().rstrip("/")
                if not backend_id or not url:
                    raise ValueError("backend needs 'id' and 'url'")
                token = str(entry.get("token") or "").strip()
                token_env = str(entry.get("token_env") or "").strip()
                if not token and token_env:
                    token = os.getenv(token_env, "").strip()
                kind = str(entry.get("kind") or "remote").strip().lower()
                tier = str(entry.get("tier") or ("local" if kind == "local" else "standard"))
                tier = tier.strip().lower()
                if tier == "premium":  # legacy name for the paid tier
                    tier = "paid"
                backends[backend_id] = Backend(
                    id=backend_id,
                    label=str(entry.get("label") or backend_id),
                    url=url,
                    kind=kind,
                    token=token,
                    check_models=bool(entry.get("check_models", True)),
                    enabled=bool(entry.get("enabled", True)),
                    notes=str(entry.get("notes") or ""),
                    tier=tier,
                    hourly_usd=_float(entry.get("hourly_usd")),
                    estimate_usd=_float(entry.get("estimate_usd")),
                    max_usd=_float(entry.get("max_usd")),
                    nsfw_allowed=bool(entry.get("nsfw_allowed", True)),
                    rating=str(entry.get("rating") or "public"),
                    origin=origin_by_id.get(backend_id, "core"),
                )
            except Exception as exc:
                log.warning("backend_entry_skipped entry=%s error=%s", entry, exc)

        if not backends:
            backends[DEFAULT_ID] = Backend(
                id=DEFAULT_ID, label="Local GPU", kind="local",
                url=config.COMFY_URL, check_models=True, tier="local",
            )
        selected_default = backends.get(self.default_id)
        if selected_default is None or not selected_default.enabled:
            enabled = next((backend for backend in backends.values() if backend.enabled), None)
            if enabled is not None:
                if selected_default is not None:
                    log.warning(
                        "backend_default_disabled requested=%s fallback=%s",
                        selected_default.id,
                        enabled.id,
                    )
                self.default_id = enabled.id
            elif overlay_paths:
                raise overlays.OverlayError("no enabled backend is available for default")
            else:
                self.default_id = next(iter(backends))
        self.backends = backends
        log.info("backends_loaded default=%s ids=%s", self.default_id, sorted(backends))
        return backends

    def resolve(
        self,
        backend_id: str | None,
        *,
        policy: rating_policy.RatingPolicy | None = None,
    ) -> Backend:
        backend = self.backends.get(backend_id or self.default_id)
        if backend is None:
            raise KeyError(f"Unknown backend: {backend_id}")
        if not backend.enabled:
            raise KeyError(f"Backend is disabled: {backend.id}")
        try:
            (policy or rating_policy.current()).require(
                backend,
                label=f"Backend {backend.id}",
            )
        except rating_policy.RatingPolicyError as exc:
            raise KeyError(str(exc)) from exc
        return backend

    def get(self, backend_id: str) -> Backend | None:
        return self.backends.get(backend_id)

    def default(self) -> Backend:
        return self.resolve(None)

    def public_list(self) -> list[dict[str, Any]]:
        policy = rating_policy.current()
        return [
            b.public()
            for b in self.backends.values()
            if b.enabled and policy.allows(b.rating, b.origin)
        ]

    async def close(self) -> None:
        for backend in self.backends.values():
            if backend._client is not None:
                await backend._client.close()
