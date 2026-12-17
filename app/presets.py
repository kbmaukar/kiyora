"""Output presets: quality / aspect / creativity -> real sampler parameters.

Presets are declared per profile in its manifest, because the levers differ:

- Distilled models (SDXL Lightning, FLUX 2 Unlocked, FLUX 3 Klein, Qwen Omni)
  are locked to CFG 1.0 and a small step count, so "creativity" is not a valid
  knob there and is not offered. Quality instead maps to resolution (and step
  count where the profile allows a range).
- Undistilled profiles (Wan, VACE) do have a guidance/CFG lever, so
  creativity maps to it.

Precedence is: manifest defaults < preset values < explicit advanced fields, so
anything typed in Advanced always wins.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # avoid a circular import at module load
    from .workflows import Profile

AXES = ("aspect", "quality", "creativity")
MIN_DIM = 256
MAX_DIM = 2048


def _error(message: str):
    from .workflows import WorkflowError
    return WorkflowError(message)


def compute_dims(
    size: int,
    ratio: tuple[int, int],
    step: int = 64,
    min_dim: int = 512,
    max_dim: int = 1536,
) -> tuple[int, int]:
    """Fit `size`² pixels to an aspect ratio, snapped to `step` and clamped.

    Clamping scales both edges together so the aspect ratio survives.
    """
    rw, rh = ratio
    if rw <= 0 or rh <= 0:
        raise _error("Aspect ratio must be positive")
    r = rw / rh
    width = size * math.sqrt(r)
    height = size / math.sqrt(r)

    longest = max(width, height)
    if longest > max_dim:
        width *= max_dim / longest
        height *= max_dim / longest
    shortest = min(width, height)
    if shortest < min_dim:
        width *= min_dim / shortest
        height *= min_dim / shortest

    def snap(value: float) -> int:
        snapped = int(round(value / step) * step)
        return max(min_dim, min(max_dim, snapped))

    return snap(width), snap(height)


def options_for(profile: Profile) -> dict[str, Any]:
    """Public description of the axes this profile supports, for the UI."""
    presets = profile.presets or {}
    out: dict[str, Any] = {}
    for axis in AXES:
        spec = presets.get(axis)
        if not spec:
            continue
        options = []
        for key, option in (spec.get("options") or {}).items():
            item: dict[str, Any] = {
                "value": key,
                "label": option.get("label", key),
            }
            if "size" in option:
                item["size"] = option["size"]
            if "ratio" in option:
                item["ratio"] = option["ratio"]
            if option.get("params"):
                # The UI mirrors these into Advanced when the axis changes.
                item["params"] = dict(option["params"])
            if option.get("free"):
                item["free"] = True
            options.append(item)
        out[axis] = {
            "label": spec.get("label", axis.title()),
            "default": spec.get("default"),
            "options": options,
        }
    return out


def resolve(
    profile: Profile,
    params: dict[str, Any],
    selections: dict[str, str] | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Merge preset values under explicit params. Returns (params, chosen)."""
    presets = profile.presets or {}
    if not presets:
        return dict(params), {}

    selections = {k: v for k, v in (selections or {}).items() if v}
    chosen: dict[str, str] = {}
    preset_params: dict[str, Any] = {}
    size: int | None = None
    ratio: tuple[int, int] = (1, 1)
    # A free/custom axis contributes nothing. Size-based presets need an
    # explicit ratio before they can derive dimensions, and a profile with no
    # aspect axis falls back to a square.
    ratio_chosen = "aspect" not in presets
    grid = presets.get("grid") or {}

    for axis in AXES:
        spec = presets.get(axis)
        if not spec:
            continue
        options = spec.get("options") or {}
        if not options:
            continue
        picked = selections.get(axis) or spec.get("default")
        if picked not in options:
            if axis in selections:
                raise _error(
                    f"{axis}: '{picked}' is not available for {profile.id} "
                    f"(choose from {', '.join(options)})"
                )
            picked = next(iter(options))
        option = options[picked]
        chosen[axis] = picked
        if option.get("free"):
            continue
        if "size" in option:
            size = int(option["size"])
        if "ratio" in option:
            ratio = (int(option["ratio"][0]), int(option["ratio"][1]))
            ratio_chosen = True
        for key, value in (option.get("params") or {}).items():
            preset_params[key] = value

    merged = dict(params)
    if size is not None and ratio_chosen:
        width, height = compute_dims(
            size,
            ratio,
            step=int(grid.get("step", 64)),
            min_dim=int(grid.get("min", 512)),
            max_dim=int(grid.get("max", 1536)),
        )
        preset_params.setdefault("width", width)
        preset_params.setdefault("height", height)

    for key, value in preset_params.items():
        merged.setdefault(key, value)
    return merged, chosen
