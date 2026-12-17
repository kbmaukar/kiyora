from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from app import output_capabilities, postprocess, presets
from app.workflows import ProfileRegistry, build_workflow

FIXTURE = Path(__file__).parent / "fixtures" / "output_capability_contract.json"


@pytest.fixture(scope="module")
def registry():
    value = ProfileRegistry()
    value.reload()
    return value


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _assert_subset(actual, expected):
    if isinstance(expected, dict):
        for key, value in expected.items():
            assert key in actual
            _assert_subset(actual[key], value)
        return
    assert actual == expected


def test_output_capability_fixture_matches_profile_inventory(registry):
    inventory = output_capabilities.inventory(registry)
    fixture = _fixture()
    assert inventory["contract"] == fixture["contract"]
    assert set(inventory["profiles"]) == set(registry.profiles)
    assert inventory["definitions"]["transparent_png"]

    for profile_id, expected in fixture["profiles"].items():
        actual = inventory["profiles"][profile_id]
        assert actual["enabled"] is expected["enabled"]
        for capability in (
            "transparent_png",
            "high_resolution",
            "standalone_upscale",
        ):
            if capability not in expected:
                continue
            _assert_subset(actual[capability], expected[capability])


def test_availability_is_model_and_enablement_only(registry, monkeypatch):
    profile = registry.profiles["sdxl_fast"]
    monkeypatch.setattr(profile, "missing_models", lambda: [])
    available = output_capabilities.profile_capabilities(profile)
    assert available["available_from_models"] is True
    assert available["availability_basis"] == (
        "declared model files and profile enabled flag only"
    )

    monkeypatch.setattr(
        profile,
        "missing_models",
        lambda: ["checkpoints/sd_xl_base_1.0.safetensors"],
    )
    unavailable = output_capabilities.profile_capabilities(profile)
    assert unavailable["available_from_models"] is False
    assert unavailable["high_resolution"]["supported"] is True


@pytest.mark.parametrize(
    "profile_id",
    [
        "wan_t2v",
        "wan_i2v",
        "wan_t2v_paid",
        "wan_i2v_paid",
        "vace_edit",
        "vace_edit_paid",
    ],
)
def test_video_profiles_do_not_claim_png_or_image_highres(
    registry,
    profile_id,
):
    capability = output_capabilities.profile_capabilities(
        registry.profiles[profile_id]
    )
    assert capability["transparent_png"]["operation"]["eligible"] is False
    assert capability["high_resolution"]["supported"] is False
    assert capability["standalone_upscale"]["supported"] is False


@pytest.mark.parametrize(
    ("profile_id", "aspect", "width", "height", "steps"),
    [
        ("sdxl_fast", "2:3", 1024, 1536, 4),
        ("flux3_klein", "2:3", 1024, 1472, 20),
        ("sdxl_photo", "2:3", 1024, 1472, 35),
    ],
)
def test_high_preset_is_native_first_pass_geometry(
    registry,
    profile_id,
    aspect,
    width,
    height,
    steps,
):
    capability = output_capabilities.profile_capabilities(
        registry.profiles[profile_id]
    )["high_resolution"]
    dimension = next(
        item for item in capability["dimensions"] if item["aspect"] == aspect
    )

    assert capability["supported"] is True
    assert capability["kind"] == "native_generation_preset"
    assert capability["output"].startswith("generated image")
    assert dimension["width"] == width
    assert dimension["height"] == height
    assert dimension["steps"] == steps

    profile = registry.profiles[profile_id]
    params, _chosen = presets.resolve(
        profile,
        {"seed": 7},
        {"quality": "high", "aspect": aspect},
    )
    graph, _values = build_workflow(
        profile,
        "capability-check",
        "high-resolution check",
        "",
        params,
    )
    for key, expected in (
        ("width", dimension["width"]),
        ("height", dimension["height"]),
        ("steps", dimension["steps"]),
    ):
        target = profile.params[key]
        assert graph[str(target["node"])]["inputs"][target["input"]] == expected


def test_custom_and_defaults_remain_unchanged(registry):
    for profile_id in ("sdxl_fast", "flux3_klein", "sdxl_photo"):
        profile = registry.profiles[profile_id]
        explicit, chosen = presets.resolve(
            profile,
            {"width": 900, "height": 600, "seed": 19},
            {"quality": "custom", "aspect": "custom"},
        )
        assert chosen == {"aspect": "custom", "quality": "custom"}
        assert explicit["width"] == 900
        assert explicit["height"] == 600
        assert explicit["seed"] == 19
    assert registry.profiles["sdxl_fast"].defaults["width"] == 1024
    assert registry.profiles["flux3_klein"].defaults["steps"] == 16
    assert registry.profiles["sdxl_photo"].defaults["height"] == 1280
    assert output_capabilities.profile_capabilities(
        registry.profiles["sdxl_fast"]
    )["high_resolution"]["steps"] == 4


def test_unsupported_image_profiles_do_not_claim_highres(registry):
    inventory = output_capabilities.inventory(registry)["profiles"]
    for profile_id in ("sdxl_edit", "flux3_edit", "sdxl_inpaint"):
        assert inventory[profile_id]["high_resolution"]["supported"] is False
    assert inventory["sdxl_inpaint"]["enabled"] is False
    assert inventory["upscale"]["high_resolution"]["supported"] is False
    assert inventory["upscale"]["standalone_upscale"]["is_highres_generation"] is False


def test_remove_background_writes_real_rgba_png_with_alpha(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "source.png"
    destination = tmp_path / "result.png"
    Image.new("RGB", (24, 16), (20, 40, 60)).save(source)

    class FakeRembg:
        @staticmethod
        def remove(image, *, session):
            assert session == "offline-session"
            assert image.mode == "RGBA"
            result = image.copy()
            alpha = Image.new("L", result.size, 255)
            alpha.putpixel((0, 0), 0)
            alpha.putpixel((1, 0), 128)
            result.putalpha(alpha)
            return result

    import sys
    import types

    module = types.SimpleNamespace(remove=FakeRembg.remove)
    monkeypatch.setitem(sys.modules, "rembg", module)
    monkeypatch.setattr(postprocess, "_session", lambda: "offline-session")

    result = postprocess.remove_background(source, destination)

    assert result == {
        "path": destination,
        "width": 24,
        "height": 16,
        "mode": "RGBA",
    }
    with Image.open(destination) as image:
        assert image.format == "PNG"
        assert image.mode == "RGBA"
        assert image.size == (24, 16)
        assert image.getpixel((0, 0))[3] == 0
        assert image.getpixel((1, 0))[3] == 128
        assert image.getpixel((2, 0))[3] == 255
        assert image.getchannel("A").getextrema() == (0, 255)
    evidence = output_capabilities.transparent_artifact(destination)
    assert evidence["qualified_transparency"] is True
    assert evidence["alpha_extrema"] == [0, 255]


def test_artifact_evidence_distinguishes_rgb_opaque_and_transparent_png(tmp_path):
    rgb = tmp_path / "rgb.png"
    opaque = tmp_path / "opaque-rgba.png"
    transparent = tmp_path / "transparent-rgba.png"
    Image.new("RGB", (24, 16), (20, 40, 60)).save(rgb)
    Image.new("RGBA", (24, 16), (20, 40, 60, 255)).save(opaque)
    transparent_image = Image.new("RGBA", (24, 16), (20, 40, 60, 255))
    transparent_image.putpixel((0, 0), (20, 40, 60, 0))
    transparent_image.save(transparent)

    evidence = {
        "rgb_png": output_capabilities.transparent_artifact(rgb),
        "opaque_rgba_png": output_capabilities.transparent_artifact(opaque),
        "transparent_rgba_png": output_capabilities.transparent_artifact(
            transparent
        ),
    }
    expected = _fixture()["artifact_evidence"]
    for key, values in expected.items():
        for field, value in values.items():
            assert evidence[key][field] == value


def test_all_native_high_shapes_match_emitted_graph(registry):
    checked = 0
    for profile_id in ("sdxl_fast", "flux3_klein", "sdxl_photo"):
        profile = registry.profiles[profile_id]
        capability = output_capabilities.profile_capabilities(profile)[
            "high_resolution"
        ]
        for dimension in capability["dimensions"]:
            params, _chosen = presets.resolve(
                profile,
                {"seed": 7},
                {"quality": "high", "aspect": dimension["aspect"]},
            )
            graph, _ = build_workflow(
                profile,
                "capability-shape",
                "native high check",
                "",
                params,
            )
            for key in ("width", "height", "steps"):
                target = profile.params[key]
                assert (
                    graph[str(target["node"])]["inputs"][target["input"]]
                    == dimension[key]
                )
            checked += 1
    assert checked == 15


def test_unmapped_sampler_steps_fail_closed(registry):
    from copy import deepcopy

    profile = replace(
        registry.profiles["sdxl_fast"],
        id="synthetic-unmapped-steps",
        params={
            key: value
            for key, value in registry.profiles["sdxl_fast"].params.items()
            if key != "steps"
        },
        workflow=deepcopy(registry.profiles["sdxl_fast"].workflow),
    )
    profile.workflow["3"]["inputs"]["steps"] = 7

    with pytest.raises(
        output_capabilities.WorkflowError,
        match="no reviewed native High graph",
    ):
        output_capabilities.profile_capabilities(profile)


def test_upscale_contract_is_post_output_not_highres_generation(registry):
    capability = output_capabilities.profile_capabilities(
        registry.profiles["upscale"]
    )
    standalone = capability["standalone_upscale"]
    assert standalone["supported"] is True
    assert standalone["is_highres_generation"] is False
    assert standalone["factors"] == {
        "RealESRGAN_x2.pth": 2,
        "RealESRGAN_x4.pth": 4,
    }
    assert "x2 availability" in standalone["availability_note"]
    assert "upscale_models/RealESRGAN_x4.pth" in (
        registry.profiles["upscale"].requires_models
    )
    assert "upscale_models/RealESRGAN_x2.pth" not in (
        registry.profiles["upscale"].requires_models
    )
