from __future__ import annotations

import pytest

from app import presets
from app.workflows import ProfileRegistry, WorkflowError


@pytest.fixture(scope="module")
def registry():
    reg = ProfileRegistry()
    reg.reload()
    return reg


@pytest.mark.parametrize("size", [768, 1024, 1216, 1280])
@pytest.mark.parametrize("ratio", [(1, 1), (3, 2), (2, 3), (16, 9), (9, 16)])
def test_dims_stay_in_range_and_keep_ratio(size, ratio):
    width, height = presets.compute_dims(size, ratio)
    assert 512 <= width <= 1536
    assert 512 <= height <= 1536
    assert width % 64 == 0 and height % 64 == 0
    actual = width / height
    expected = ratio[0] / ratio[1]
    assert abs(actual - expected) / expected < 0.08


def test_dims_reject_bad_ratio():
    with pytest.raises(WorkflowError):
        presets.compute_dims(1024, (0, 1))


def test_options_are_exposed(registry):
    public = registry.profiles["sdxl_fast"].public()["presets"]
    assert set(public) == {"aspect", "quality"}
    values = [o["value"] for o in public["quality"]["options"]]
    assert values == ["draft", "standard", "high", "custom"]
    assert public["quality"]["options"][-1]["free"] is True
    assert [o["value"] for o in public["aspect"]["options"]][-1] == "custom"


def test_wan_i2v_defaults_to_a_480p_draft(registry):
    profile = registry.profiles["wan_i2v"]
    params, chosen = presets.resolve(profile, {}, {})
    assert chosen["quality"] == "draft"
    assert (params["width"], params["height"]) == (848, 480)
    assert params["steps"] == 8
    assert params["length"] == 25


def test_wan_t2v_defaults_to_a_480p_draft(registry):
    profile = registry.profiles["wan_t2v"]
    params, chosen = presets.resolve(profile, {}, {})
    assert chosen["quality"] == "draft"
    assert (params["width"], params["height"]) == (848, 480)
    assert params["steps"] == 8
    assert params["length"] == 25


def test_preset_options_expose_params_for_the_ui(registry):
    quality = registry.profiles["wan_t2v_paid"].public()["presets"]["quality"]
    final = next(item for item in quality["options"] if item["value"] == "final")
    assert final["params"] == {"steps": 20, "length": 81}


def test_paid_wan_defaults_to_a_480p_draft(registry):
    for profile_id in ("wan_t2v_paid", "wan_i2v_paid"):
        profile = registry.profiles[profile_id]
        params, chosen = presets.resolve(profile, {}, {})
        assert chosen["quality"] == "draft"
        assert (params["width"], params["height"]) == (848, 480)
        assert params["steps"] == 20
        assert params["length"] == 25
        assert params["cfg"] == 3.5


def test_paid_wan_final_is_720p_and_five_seconds(registry):
    for profile_id in ("wan_t2v_paid", "wan_i2v_paid"):
        profile = registry.profiles[profile_id]
        params, _ = presets.resolve(profile, {}, {"quality": "final"})
        assert (params["width"], params["height"]) == (1280, 720)
        assert params["length"] == 81


def test_sdxl_photo_defaults(registry):
    profile = registry.profiles["sdxl_photo"]
    params, chosen = presets.resolve(profile, {}, {})
    assert chosen["quality"] == "standard"
    assert (params["width"], params["height"]) == (832, 1280)
    assert params["steps"] == 30


def test_wan_i2v_final_is_720p(registry):
    profile = registry.profiles["wan_i2v"]
    params, _ = presets.resolve(profile, {}, {"quality": "final", "aspect": "9:16"})
    assert (params["width"], params["height"]) == (720, 1280)
    assert params["steps"] == 20


def test_custom_aspect_leaves_dimensions_to_the_fields(registry):
    profile = registry.profiles["wan_i2v"]
    params, chosen = presets.resolve(
        profile, {"width": 900, "height": 600}, {"aspect": "custom"}
    )
    assert chosen["aspect"] == "custom"
    assert (params["width"], params["height"]) == (900, 600)
    assert params["steps"] == 8


def test_custom_quality_drops_sampler_params(registry):
    profile = registry.profiles["wan_i2v"]
    params, _ = presets.resolve(profile, {}, {"quality": "custom"})
    assert "size" not in params
    assert "steps" not in params and "length" not in params
    assert params["cfg"] == 5.0


def test_creativity_only_where_legitimate(registry):
    # distilled profiles must not advertise a CFG knob
    assert "creativity" not in registry.profiles["sdxl_fast"].public()["presets"]
    assert "creativity" not in registry.profiles["flux3_klein"].public()["presets"]
    # undistilled ones do
    assert "creativity" in registry.profiles["wan_t2v"].public()["presets"]
    assert "creativity" in registry.profiles["wan_i2v"].public()["presets"]


def test_resolve_applies_quality_and_aspect(registry):
    profile = registry.profiles["sdxl_fast"]
    params, chosen = presets.resolve(profile, {}, {"quality": "high", "aspect": "3:2"})
    assert chosen == {"aspect": "3:2", "quality": "high"}
    assert params["width"] == 1536 and params["height"] == 1024
    assert params.get("steps", True)


def test_explicit_params_beat_presets(registry):
    profile = registry.profiles["sdxl_fast"]
    params, _ = presets.resolve(profile, {"width": 900}, {"quality": "high"})
    assert params["width"] == 900


def test_steps_come_from_quality_where_supported(registry):
    flux = registry.profiles["flux3_klein"]
    params, _ = presets.resolve(flux, {}, {"quality": "high"})
    assert params["steps"] == 20
    params, _ = presets.resolve(flux, {}, {"quality": "draft"})
    assert params["steps"] == 12


def test_creativity_maps_to_guidance(registry):
    wan = registry.profiles["wan_i2v"]
    params, _ = presets.resolve(wan, {}, {"creativity": "adventurous"})
    assert params["cfg"] == 7.0
    params, _ = presets.resolve(wan, {}, {"creativity": "faithful"})
    assert params["cfg"] == 3.5


def test_unknown_option_rejected(registry):
    profile = registry.profiles["sdxl_fast"]
    with pytest.raises(WorkflowError):
        presets.resolve(profile, {}, {"quality": "ultra"})


def test_profile_without_presets_is_passthrough(registry):
    import dataclasses

    bare = dataclasses.replace(registry.profiles["sdxl_fast"], presets={})
    params, chosen = presets.resolve(bare, {"a": 1}, {"quality": "draft"})
    assert chosen == {}
    assert params == {"a": 1}
