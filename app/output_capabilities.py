from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image

from . import presets
from .workflows import Profile, ProfileRegistry, WorkflowError, build_workflow

CONTRACT_ID = "kiyora-output-capabilities-v1"
NATIVE_HIGH_PROFILE_IDS = frozenset({
    "sdxl_fast",
    "flux3_klein",
    "sdxl_photo",
})
REVIEWED_HIGH_GRAPH = {
    "sdxl_fast": {
        "latent_node": "5",
        "latent_class": "EmptyLatentImage",
        "width_input": "width",
        "height_input": "height",
        "sampler_node": "3",
        "steps_input": "steps",
    },
    "flux3_klein": {
        "latent_node": "40",
        "latent_class": "EmptyFlux2LatentImage",
        "width_input": "width",
        "height_input": "height",
        "sampler_node": "50",
        "steps_input": "steps",
    },
    "sdxl_photo": {
        "latent_node": "5",
        "latent_class": "EmptyLatentImage",
        "width_input": "width",
        "height_input": "height",
        "sampler_node": "3",
        "steps_input": "steps",
    },
}


def _field_bounds(profile: Profile, key: str) -> dict[str, int] | None:
    for field in profile.public_fields():
        if field.get("key") != key:
            continue
        minimum = field.get("min")
        maximum = field.get("max")
        step = field.get("step")
        bounds: dict[str, int] = {}
        if isinstance(minimum, (int, float)):
            bounds["min"] = int(minimum)
        if isinstance(maximum, (int, float)):
            bounds["max"] = int(maximum)
        if isinstance(step, (int, float)):
            bounds["step"] = int(step)
        return bounds or None
    return None


def _effective_graph_values(
    profile: Profile,
    params: dict[str, Any],
) -> dict[str, Any]:
    workflow, _values = build_workflow(
        profile,
        "capability-inventory",
        "capability inventory",
        "",
        params,
    )
    reviewed = REVIEWED_HIGH_GRAPH.get(profile.id)
    if reviewed is None:
        raise WorkflowError(
            f"Profile {profile.id} has no reviewed native High graph"
        )
    expected_targets = {
        "width": (reviewed["latent_node"], reviewed["width_input"]),
        "height": (reviewed["latent_node"], reviewed["height_input"]),
        "steps": (reviewed["sampler_node"], reviewed["steps_input"]),
    }
    effective: dict[str, Any] = {}
    for key, expected in expected_targets.items():
        targets = profile.params.get(key)
        if isinstance(targets, dict):
            target_list = [targets]
        elif isinstance(targets, list) and targets:
            target_list = targets
        else:
            raise WorkflowError(
                f"Profile {profile.id} high preset has invalid {key} mapping"
            )
        values: list[Any] = []
        actual_targets: list[tuple[str, str]] = []
        for target in target_list:
            if not isinstance(target, dict):
                raise WorkflowError(
                    f"Profile {profile.id} high preset has invalid {key} mapping"
                )
            node_id = target.get("node")
            input_name = target.get("input")
            if not isinstance(node_id, (str, int)):
                raise WorkflowError(
                    f"Profile {profile.id} high preset has invalid {key} mapping"
                )
            node_key = str(node_id)
            node = workflow.get(node_key)
            inputs = node.get("inputs") if isinstance(node, dict) else None
            if (
                not isinstance(input_name, str)
                or not isinstance(inputs, dict)
                or input_name not in inputs
            ):
                raise WorkflowError(
                    f"Profile {profile.id} high preset has unproven {key} mapping"
                )
            values.append(inputs[input_name])
            actual_targets.append((node_key, input_name))
        if actual_targets != [expected]:
            raise WorkflowError(
                f"Profile {profile.id} high preset has incorrect reviewed {key} mapping"
            )
        if not values or any(value != values[0] for value in values[1:]):
            raise WorkflowError(
                f"Profile {profile.id} high preset has inconsistent {key} mapping"
            )
        effective[key] = values[0]
    latent = workflow.get(reviewed["latent_node"])
    sampler = workflow.get(reviewed["sampler_node"])
    if (
        not isinstance(latent, dict)
        or latent.get("class_type") != reviewed["latent_class"]
        or not isinstance(sampler, dict)
        or sampler.get("class_type") != "KSampler"
    ):
        raise WorkflowError(
            f"Profile {profile.id} high preset no longer uses its reviewed graph nodes"
        )
    return effective


def _native_highres(profile: Profile) -> dict[str, Any]:
    quality = (profile.presets or {}).get("quality") or {}
    options = quality.get("options") or {}
    if (
        profile.kind != "image"
        or profile.utility
        or not profile.enabled
        or "high" not in options
        or "width" not in profile.params
        or "height" not in profile.params
    ):
        return {
            "supported": False,
            "kind": "none",
            "reason": (
                "Profile has no supported native high-resolution generation preset"
            ),
        }

    aspect = (profile.presets or {}).get("aspect") or {}
    aspect_options = aspect.get("options") or {}
    selections: list[dict[str, Any]] = []
    for aspect_id, option in aspect_options.items():
        if option.get("free") or "ratio" not in option:
            continue
        params, _chosen = presets.resolve(
            profile,
            {},
            {"quality": "high", "aspect": aspect_id},
        )
        width = params.get("width")
        height = params.get("height")
        if not isinstance(width, int) or not isinstance(height, int):
            continue
        effective = _effective_graph_values(profile, params)
        effective_width = effective.get("width")
        effective_height = effective.get("height")
        effective_steps = effective.get("steps")
        if (
            effective_width != width
            or effective_height != height
            or not isinstance(effective_steps, int)
        ):
            raise WorkflowError(
                f"Profile {profile.id} high preset graph does not match resolved "
                "width/height/steps"
            )
        selections.append({
            "aspect": aspect_id,
            "width": width,
            "height": height,
            "steps": effective_steps,
        })
    if not selections:
        raise WorkflowError(
            f"Profile {profile.id} declares a high preset without dimensions"
        )
    default_aspect = aspect.get("default")
    default_dimensions = next(
        (
            {
                "aspect": item["aspect"],
                "width": item["width"],
                "height": item["height"],
            }
            for item in selections
            if item["aspect"] == default_aspect
        ),
        None,
    )
    return {
        "supported": True,
        "kind": "native_generation_preset",
        "preset": "high",
        "output": "generated image at the requested dimensions; no second pass",
        "dimensions": selections,
        "default_aspect_dimensions": default_dimensions,
        "steps": next(
            (
                item["steps"]
                for item in selections
                if item["aspect"] == default_aspect
            ),
            None,
        ),
        "grid": dict((profile.presets or {}).get("grid") or {}),
        "width_bounds": _field_bounds(profile, "width"),
        "height_bounds": _field_bounds(profile, "height"),
    }


def _upscale(profile: Profile) -> dict[str, Any]:
    if profile.id != "upscale":
        return {"supported": False, "kind": "none"}
    field = next(
        (
            item
            for item in profile.public_fields()
            if item.get("key") == "upscale_model"
        ),
        {},
    )
    return {
        "supported": True,
        "kind": "standalone_postprocess_upscale",
        "is_highres_generation": False,
        "models": list(field.get("options") or []),
        "default": profile.defaults.get("upscale_model"),
        "factors": {
            "RealESRGAN_x2.pth": 2,
            "RealESRGAN_x4.pth": 4,
        },
        "availability_note": (
            "requires_models currently declares RealESRGAN_x4.pth only; "
            "selected x2 availability is not independently proven by this contract"
        ),
    }


def _transparent(profile: Profile) -> dict[str, Any]:
    if profile.id == "remove_bg":
        return {
            "operation": {
                "eligible": True,
                "kind": "direct_utility",
                "format": "PNG",
                "requested_mode": "RGBA",
                "dimensions": "same as source",
            },
            "runtime": {
                "status": "unrun",
                "dependency": "rembg with U2Net data",
                "may_download": True,
            },
            "artifact": {
                "status": "unproven",
                "qualified_transparency": None,
            },
        }
    if profile.kind == "image" and profile.enabled and not profile.utility:
        return {
            "operation": {
                "eligible": True,
                "kind": "existing_output_postprocess",
                "format": "PNG",
                "requested_mode": "RGBA",
                "dimensions": "same as selected output",
            },
            "runtime": {
                "status": "unrun",
                "dependency": "rembg with U2Net data",
                "may_download": True,
            },
            "artifact": {
                "status": "unproven",
                "qualified_transparency": None,
            },
        }
    return {
        "operation": {
            "eligible": False,
            "kind": "none",
        },
        "runtime": {"status": "not_applicable", "may_download": False},
        "artifact": {"status": "not_applicable", "qualified_transparency": None},
        "reason": (
            "Profile is disabled, non-image, or has no existing transparent output path"
        ),
    }


def transparent_artifact(path: str | Path) -> dict[str, Any]:
    with Image.open(path) as image:
        alpha = "A" in image.getbands()
        alpha_extrema = image.getchannel("A").getextrema() if alpha else None
        qualified = bool(
            image.format == "PNG"
            and alpha
            and alpha_extrema is not None
            and alpha_extrema[0] < 255
        )
        return {
            "format": image.format,
            "mode": image.mode,
            "width": image.width,
            "height": image.height,
            "has_alpha_channel": alpha,
            "alpha_extrema": list(alpha_extrema) if alpha_extrema else None,
            "qualified_transparency": qualified,
        }


def profile_capabilities(profile: Profile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "kind": profile.kind,
        "enabled": profile.enabled,
        "utility": profile.utility,
        "available_from_models": profile.available(),
        "requires_models": list(profile.requires_models),
        "availability_basis": "declared model files and profile enabled flag only",
        "transparent_png": _transparent(profile),
        "high_resolution": _native_highres(profile),
        "standalone_upscale": _upscale(profile),
    }


def native_high_api_metadata(profile: Profile, *, mode: str) -> dict[str, Any]:
    if (
        profile.id not in NATIVE_HIGH_PROFILE_IDS
        or profile.origin != "core"
        or mode != "local"
        or "local" not in profile.modes
    ):
        raise WorkflowError(
            f"Profile {profile.id} has no reviewed native High metadata"
        )
    capability = _native_highres(profile)
    if capability.get("supported") is not True:
        raise WorkflowError(
            f"Profile {profile.id} failed native High capability verification"
        )
    return {
        "contract": CONTRACT_ID,
        "supported": True,
        "kind": "native_generation_preset",
        "preset": "high",
        "declared_model_availability": profile.available(),
        "availability_basis": "declared model files and profile enabled flag only",
        "gpu_fit_status": "unverified",
        "warning": "High can require substantially more VRAM; this metadata does not claim runtime size-specific fit.",
        "dimensions": capability["dimensions"],
        "default_aspect_dimensions": capability["default_aspect_dimensions"],
        "steps": capability["steps"],
        "grid": capability["grid"],
        "width_bounds": capability["width_bounds"],
        "height_bounds": capability["height_bounds"],
    }


def public_native_high_metadata(
    profile: Profile,
    *,
    mode: str,
) -> dict[str, Any] | None:
    if (
        profile.id not in NATIVE_HIGH_PROFILE_IDS
        or profile.origin != "core"
        or mode != "local"
        or "local" not in profile.modes
    ):
        return None
    try:
        return native_high_api_metadata(profile, mode=mode)
    except (KeyError, TypeError, ValueError, WorkflowError) as exc:
        return {
            "contract": CONTRACT_ID,
            "supported": False,
            "kind": "native_generation_preset",
            "preset": "high",
            "declared_model_availability": profile.available(),
            "availability_basis": "declared model files and profile enabled flag only",
            "gpu_fit_status": "unverified",
            "warning": "High capability metadata is unavailable; the profile remains listed without this feature.",
            "error": {
                "code": "NATIVE_HIGH_METADATA_INVALID",
                "message": str(exc),
            },
        }


def inventory(registry: ProfileRegistry) -> dict[str, Any]:
    profiles = list(registry.profiles.values())
    return {
        "contract": CONTRACT_ID,
        "profiles": {
            profile.id: profile_capabilities(profile)
            for profile in sorted(profiles, key=lambda item: item.id)
        },
        "definitions": {
            "transparent_png": (
                "A file with an alpha-capable PNG mode and at least one "
                "non-opaque alpha value; an RGB PNG does not qualify."
            ),
            "native_highres": (
                "A profile's own generation workflow samples the requested "
                "larger dimensions directly; no standalone upscale is counted."
            ),
            "standalone_upscale": (
                "A separate post-output job enlarges an existing image with "
                "Real-ESRGAN; it is not a highres generation pass."
            ),
        },
    }
