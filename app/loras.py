"""LoRA catalogue, selection and graph application.

Design rules:
- A LoRA is only valid for the base architecture it was trained against, so
  every entry declares the profiles it may be used with, and selection always
  filters on the active profile first.
- Selection is deterministic and recorded on the job, so a re-run reproduces
  the same image.
- Nothing is downloaded during generation; the catalogue is populated by the
  `kiyora lora add` CLI after a human reviews the candidate.
"""
from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config, overlays, rating_policy
from .logging_setup import log

# Licences we will apply without asking. Everything else needs explicit review.
ALLOWED_LICENCES = {
    "apache-2.0",
    "mit",
    "openrail",
    "openrail++",
    "creativeml-openrail-m",
    "cc-by-4.0",
    "cc0-1.0",
}

MAX_LORAS = 2

# Keyword -> tags. Deliberately small and explicit: with a handful of entries,
# rules are more accurate than embeddings, and the reason is explainable.
SYNONYMS: dict[str, list[str]] = {
    "photo": ["photoreal", "photo", "realistic"],
    "photograph": ["photoreal", "photo", "realistic"],
    "photorealistic": ["photoreal", "realistic"],
    "realistic": ["photoreal", "realistic"],
    "portrait": ["photoreal", "portrait"],
    "cinematic": ["cinematic", "photoreal"],
    "film": ["cinematic", "photoreal", "film"],
    "anime": ["anime", "illustration"],
    "manga": ["anime", "illustration"],
    "illustration": ["illustration"],
    "cartoon": ["illustration", "cartoon"],
    "pixel": ["pixel-art"],
    "pixel-art": ["pixel-art"],
    "8-bit": ["pixel-art"],
    "3d": ["3d", "render"],
    "render": ["3d", "render"],
    "product": ["product", "3d"],
    "poster": ["typography", "graphic"],
    "typography": ["typography", "graphic"],
    "logo": ["graphic", "typography", "logo", "vector"],
    "anatomy": ["anatomy", "body", "detail"],
    "body": ["anatomy", "body"],
    "comic": ["comic", "illustration"],
    "watercolor": ["watercolor", "painting"],
    "painting": ["painting", "classical", "oil"],
    "fantasy": ["fantasy"],
    "studio": ["studio", "lighting"],
    "lighting": ["lighting", "cinematic", "studio"],
    "ink": ["ink", "comic"],
    "oil": ["painting", "classical"],
    "pixar": ["3d", "animation", "pixar"],
    "raw": ["photoreal", "photo", "raw"],
    "detail": ["detail", "texture"],
}

KIND_PRIORITY = {"speed": 0, "control": 1, "style": 2, "detail": 3}


@dataclass
class LoraEntry:
    id: str
    repo: str
    file: str
    profiles: list[str]
    kind: str = "style"
    triggers: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    weight_default: float = 0.8
    weight_range: list[float] = field(default_factory=lambda: [0.0, 1.0])
    needs_clip: bool = False
    append_triggers: bool = False
    licence: str = ""
    revision: str = ""
    sha256: str = ""
    format: str = ""
    builtin: bool = False
    enabled: bool = True
    notes: str = ""
    path: Path | None = None
    rating: str = "public"
    origin: str = "core"

    def installed(self) -> bool:
        return self.builtin or (self.path is not None and self.path.exists())

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "repo": self.repo,
            "file": self.file,
            "profiles": self.profiles,
            "kind": self.kind,
            "triggers": self.triggers,
            "tags": self.tags,
            "weight_default": self.weight_default,
            "weight_range": self.weight_range,
            "needs_clip": self.needs_clip,
            "append_triggers": self.append_triggers,
            "licence": self.licence,
            "format": self.format,
            "builtin": self.builtin,
            "installed": self.installed(),
            "enabled": self.enabled,
            "notes": self.notes,
        }


class LoraRegistry:
    def __init__(self) -> None:
        self.entries: dict[str, LoraEntry] = {}
        self.base_entries: dict[str, LoraEntry] = {}
        self._sources: dict[str, Path] = {}
        self._overlay_sources: set[Path] = set()
        self._overlay_files: set[Path] = set()
        self.writable = True
        self.path: Path = config.LORA_REGISTRY

    def load(self) -> dict[str, LoraEntry]:
        entries: dict[str, LoraEntry] = {}
        base_entries: dict[str, LoraEntry] = {}
        sources: dict[str, Path] = {}
        plan = overlays.load_plan()
        overlays.validate_resource(plan, "loras")
        overlay_paths = [
            root / "registry.json" for root in plan.roots("loras")
        ]
        self._overlay_sources = {path.resolve() for path in overlay_paths}
        self._overlay_files = set()
        self.writable = self.path.resolve() not in self._overlay_sources
        env_selected = config.path_from_environment("KIYORA_LORA_REGISTRY")
        base_path = (
            config.LORA_REGISTRY_BASE
            if env_selected
            else self.path
        )
        if env_selected and not overlay_paths:
            paths = [self.path]
        elif env_selected:
            paths = [base_path, *overlay_paths, self.path]
        else:
            paths = [base_path, *overlay_paths]
        existing = [path for path in paths if path.is_file()]
        if not existing:
            log.warning("lora_registry_missing path=%s", self.path)
            self.entries = entries
            self.base_entries = base_entries
            self._sources = sources
            self._overlay_sources = set()
            self._overlay_files = set()
            return entries
        for registry_path in existing:
            try:
                data = json.loads(registry_path.read_text(encoding="utf-8"))
            except Exception as exc:
                if registry_path.resolve() in self._overlay_sources:
                    raise overlays.OverlayError(
                        f"{registry_path}: invalid LoRA registry: {exc}"
                    ) from exc
                log.exception("lora_registry_invalid path=%s error=%s", registry_path, exc)
                continue
            for raw in data.get("loras", []):
                try:
                    entry = self._entry(
                        raw,
                        origin=(
                            "overlay"
                            if registry_path.resolve() in self._overlay_sources
                            else (
                                "environment"
                                if config.path_from_environment("KIYORA_LORA_REGISTRY")
                                else "core"
                            )
                        ),
                    )
                    entries[entry.id] = entry
                    sources[entry.id] = registry_path.resolve()
                    if (
                        registry_path.resolve() in self._overlay_sources
                        and entry.path is not None
                    ):
                        self._overlay_files.add(entry.path.resolve())
                    if (
                        self.writable
                        and registry_path.resolve() == self.path.resolve()
                    ):
                        base_entries[entry.id] = entry
                except Exception as exc:
                    if registry_path.resolve() in self._overlay_sources:
                        raise overlays.OverlayError(
                            f"{registry_path}: invalid LoRA entry: {exc}"
                        ) from exc
                    log.warning(
                        "lora_entry_skipped path=%s entry=%s error=%s",
                        registry_path,
                        raw,
                        exc,
                    )
        self.entries = entries
        self.base_entries = base_entries
        self._sources = sources
        log.info("loras_loaded count=%s ids=%s", len(entries), sorted(entries))
        return entries

    def is_overlay_owned(self, lora_id: str) -> bool:
        return self._sources.get(lora_id) in self._overlay_sources

    def is_overlay_file(self, path: Path | None) -> bool:
        return path is not None and path.resolve() in self._overlay_files

    def can_write(self) -> bool:
        plan = overlays.load_plan()
        overlay_paths = {
            (root / "registry.json").resolve()
            for root in plan.roots("loras")
        }
        return self.writable and self.path.resolve() not in overlay_paths

    def can_remove_mutable(self, lora_id: str) -> bool:
        return self.writable and lora_id in self.base_entries

    def set_mutable(self, entry: LoraEntry) -> bool:
        if not self.writable or self.is_overlay_owned(entry.id):
            return False
        self.base_entries[entry.id] = entry
        self.entries[entry.id] = entry
        self._sources[entry.id] = self.path.resolve()
        return True

    def remove_mutable(self, lora_id: str) -> bool:
        if not self.can_remove_mutable(lora_id):
            return False
        self.base_entries.pop(lora_id, None)
        self.entries.pop(lora_id, None)
        self._sources.pop(lora_id, None)
        return True

    @staticmethod
    def _entry(raw: dict[str, Any], *, origin: str = "core") -> LoraEntry:
        return LoraEntry(
                    id=str(raw["id"]),
                    repo=str(raw.get("repo", "")),
                    file=str(raw["file"]),
                    profiles=[str(p) for p in raw.get("profiles", [])],
                    kind=str(raw.get("kind", "style")),
                    triggers=[str(t) for t in raw.get("triggers", [])],
                    tags=[str(t) for t in raw.get("tags", [])],
                    weight_default=float(raw.get("weight_default", 0.8)),
                    weight_range=[
                        float(x) for x in raw.get("weight_range", [0.0, 1.0])
                    ],
                    needs_clip=bool(raw.get("needs_clip", False)),
                    append_triggers=bool(raw.get("append_triggers", False)),
                    licence=str(raw.get("licence", "")),
                    revision=str(raw.get("revision", "")),
                    sha256=str(raw.get("sha256", "")),
                    format=str(raw.get("format", "")),
                    builtin=bool(raw.get("builtin", False)),
                    enabled=(
                        bool(raw.get("enabled", True))
                        and rating_policy.current().allows(
                            str(raw.get("rating") or "public"),
                            origin,
                        )
                    ),
                    notes=str(raw.get("notes", "")),
                    path=config.MODELS_DIR / "loras" / str(raw["file"]),
                    rating=str(raw.get("rating") or "public"),
                    origin=origin,
                )

    def for_profile(
        self,
        profile_id: str,
        *,
        policy: rating_policy.RatingPolicy | None = None,
    ) -> list[LoraEntry]:
        selected = policy or rating_policy.current()
        return [
            e for e in self.entries.values()
            if (
                e.enabled
                and profile_id in e.profiles
                and selected.allows(e.rating, e.origin)
            )
        ]

    def get(
        self,
        lora_id: str,
        *,
        policy: rating_policy.RatingPolicy | None = None,
        enforce: bool = True,
    ) -> LoraEntry | None:
        entry = self.entries.get(lora_id)
        if (
            entry is not None
            and enforce
            and not (policy or rating_policy.current()).allows(
                entry.rating,
                entry.origin,
            )
        ):
            return None
        return entry

    def public_list(self, profile_id: str | None = None) -> list[dict[str, Any]]:
        items = self.for_profile(profile_id) if profile_id else [
            item
            for item in self.entries.values()
            if rating_policy.current().allows(item.rating, item.origin)
        ]
        return [e.public() for e in sorted(items, key=lambda e: (KIND_PRIORITY.get(e.kind, 9), e.id))]


def _keywords(prompt: str) -> set[str]:
    cleaned = "".join(c.lower() if c.isalnum() else " " for c in prompt)
    return {w for w in cleaned.split() if len(w) > 2}


def score(entry: LoraEntry, prompt: str) -> tuple[float, list[str]]:
    """Return a relevance score and the reasons behind it."""
    words = _keywords(prompt)
    lowered = prompt.lower()
    reasons: list[str] = []
    value = 0.0
    for tag in entry.tags:
        if tag.lower() in lowered:
            value += 2.0
            reasons.append(f"mentions '{tag}'")
        for word in words:
            if tag.lower() in SYNONYMS.get(word, []):
                value += 1.0
                reasons.append(f"keyword '{word}' → tag '{tag}'")
                break
    for trigger in entry.triggers:
        if trigger.lower() in lowered:
            value += 1.5
            reasons.append(f"trigger '{trigger}' present")
    if entry.kind == "speed":
        value += 0.25
    return value, reasons


def suggest(
    registry: LoraRegistry,
    profile_id: str,
    prompt: str,
    limit: int = MAX_LORAS,
) -> list[dict[str, Any]]:
    """Rank catalogue entries for a prompt. Never applies them."""
    ranked: list[tuple[float, LoraEntry, list[str]]] = []
    for entry in registry.for_profile(profile_id):
        if entry.builtin or not entry.installed():
            continue
        value, reasons = score(entry, prompt)
        if value > 0:
            ranked.append((value, entry, reasons))
    ranked.sort(key=lambda item: (-item[0], KIND_PRIORITY.get(item[1].kind, 9)))
    out = []
    for value, entry, reasons in ranked[:limit]:
        out.append({
            "id": entry.id,
            "weight": clamp_weight(entry, entry.weight_default),
            "score": round(value, 2),
            "reason": ", ".join(dict.fromkeys(reasons)) or "catalogue match",
            "kind": entry.kind,
        })
    return out


def clamp_weight(entry: LoraEntry, weight: float) -> float:
    low, high = entry.weight_range
    return round(min(max(float(weight), low), high), 3)


def resolve(
    registry: LoraRegistry,
    profile_id: str,
    mode: str,
    prompt: str,
    manual: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Turn a mode + optional manual picks into a concrete, recorded list."""
    mode = (mode or "off").lower()
    if mode == "off":
        return []
    if mode == "auto":
        picks = suggest(registry, profile_id, prompt)
        return [_expand(registry, p["id"], p["weight"]) for p in picks if _expand(registry, p["id"], p["weight"])]
    # suggest / manual: the UI sends the concrete selection it displayed.
    out: list[dict[str, Any]] = []
    for item in manual or []:
        lora_id = str(item.get("id") or "")
        expanded = _expand(registry, lora_id, item.get("weight"))
        if expanded:
            out.append(expanded)
    return out[:MAX_LORAS]


def _expand(registry: LoraRegistry, lora_id: str, weight: Any = None) -> dict[str, Any] | None:
    entry = registry.get(lora_id)
    if not entry or not entry.enabled or entry.builtin or not entry.installed():
        return None
    chosen = entry.weight_default if weight is None else weight
    try:
        chosen = clamp_weight(entry, float(chosen))
    except (TypeError, ValueError):
        chosen = entry.weight_default
    return {
        "id": entry.id,
        "file": entry.file,
        "weight": chosen,
        "strength_clip": chosen if entry.needs_clip else None,
        "needs_clip": entry.needs_clip,
        "kind": entry.kind,
        "sha256": entry.sha256,
        "triggers": entry.triggers,
        "append_triggers": entry.append_triggers,
        "rating": entry.rating,
        "origin": entry.origin,
    }


def lora_bases(lora_base: Any) -> list[dict[str, Any]]:
    """Normalise a manifest's `lora_base` to a list of bases.

    A profile with one model declares a dict; a graph that runs the same LoRA
    stack on several models (Wan 2.2's high/low noise pair) declares a list, so
    the chain is inserted once per base and each base's consumers are repointed.
    """
    if isinstance(lora_base, dict):
        return [lora_base]
    if isinstance(lora_base, (list, tuple)):
        return [base for base in lora_base if isinstance(base, dict)]
    return []


def apply_to_workflow(
    workflow: dict[str, Any],
    lora_base: dict[str, Any] | list[dict[str, Any]] | None,
    chosen: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Chain LoraLoader nodes after each `lora_base` and repoint its consumers."""
    chosen = [c for c in chosen if c]
    bases = lora_bases(lora_base)
    if not chosen or not bases:
        if chosen and not bases:
            log.warning("lora_base_undefined selected=%s", [c.get("id") for c in chosen])
        return []

    # One base keeps the historical `lora_0` ids; several are namespaced so the
    # two chains cannot collide.
    multi = len(bases) > 1
    applied: list[dict[str, Any]] = []
    for base_index, base in enumerate(bases):
        base_node = str(base["node"])
        if base_node not in workflow:
            log.warning("lora_base_missing node=%s", base_node)
            continue
        model_out = int(base.get("model_out", 0))
        clip_out = base.get("clip_out")
        src_model = [base_node, model_out]
        src_clip = [base_node, int(clip_out)] if clip_out is not None else None

        for index, item in enumerate(chosen):
            node_id = f"lora_{base_index}_{index}" if multi else f"lora_{index}"
            with_clip = bool(item.get("needs_clip")) and src_clip is not None
            inputs: dict[str, Any] = {
                "model": src_model,
                "lora_name": item["file"],
                "strength_model": item["weight"],
            }
            if with_clip:
                inputs["clip"] = src_clip
                inputs["strength_clip"] = item.get("strength_clip") or item["weight"]
            workflow[node_id] = {
                "class_type": "LoraLoader" if with_clip else "LoraLoaderModelOnly",
                "inputs": inputs,
            }
            src_model = [node_id, 0]
            if with_clip:
                src_clip = [node_id, 1]
            if base_index == 0:
                applied.append(item)

        # Repoint everything that consumed this base's outputs.
        for _node_id, node in workflow.items():
            if _node_id.startswith("lora_"):
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for key, value in list(inputs.items()):
                if not (
                    isinstance(value, list)
                    and len(value) == 2
                    and isinstance(value[0], str)
                ):
                    continue
                if value[0] == base_node and value[1] == model_out:
                    inputs[key] = src_model
                elif (
                    src_clip is not None
                    and value[0] == base_node
                    and value[1] == int(clip_out)
                ):
                    inputs[key] = src_clip

    if applied:
        log.info(
            "lora_applied bases=%s loras=%s nodes=%s",
            [str(base.get("node")) for base in bases],
            [item.get("id") for item in applied],
            [node_id for node_id in workflow if node_id.startswith("lora_")],
        )
    return applied


# ---------------------------------------------------------------- file helpers

def detect_format(path: Path) -> str:
    """Best-effort key-format sniff so we can warn about diffusers-format files."""
    try:
        with path.open("rb") as handle:
            header_len = struct.unpack("<Q", handle.read(8))[0]
            if header_len <= 0 or header_len > 100 * 1024 * 1024:
                return "unknown"
            header = json.loads(handle.read(header_len))
    except Exception:
        return "unknown"
    keys = [k for k in header if k != "__metadata__"]
    joined = "\n".join(keys[:4000])
    if "lora_unet_" in joined or "lora_te" in joined:
        return "kohya"
    if "diffusion_model." in joined or joined.startswith("lora."):
        return "comfy"
    if "unet." in joined or "text_encoder." in joined or "transformer." in joined:
        return "diffusers"
    return "unknown"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inject_triggers(prompt: str, chosen: Iterable[dict[str, Any]]) -> tuple[str, list[str]]:
    """Append trigger words for entries that need them, without duplicating."""
    lowered = prompt.lower()
    added: list[str] = []
    for item in chosen:
        if not item.get("append_triggers"):
            continue
        for trigger in item.get("triggers") or []:
            if trigger.lower() not in lowered and trigger not in added:
                added.append(trigger)
    if not added:
        return prompt, []
    return f"{prompt.rstrip().rstrip(',')}, {', '.join(added)}", added


def save_registry(registry: LoraRegistry) -> None:
    if not registry.can_write():
        raise overlays.OverlayError(
            f"{registry.path.resolve()}: selected LoRA registry is overlay-owned and read-only"
        )
    payload = {"version": 1, "loras": []}
    for entry in sorted(registry.base_entries.values(), key=lambda e: e.id):
        payload["loras"].append({
            "id": entry.id,
            "repo": entry.repo,
            "file": entry.file,
            "profiles": entry.profiles,
            "kind": entry.kind,
            "triggers": entry.triggers,
            "tags": entry.tags,
            "weight_default": entry.weight_default,
            "weight_range": entry.weight_range,
            "needs_clip": entry.needs_clip,
            "licence": entry.licence,
            "revision": entry.revision,
            "sha256": entry.sha256,
            "format": entry.format,
            "builtin": entry.builtin,
            "enabled": entry.enabled,
            "notes": entry.notes,
        })
    registry.path.parent.mkdir(parents=True, exist_ok=True)
    registry.path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
