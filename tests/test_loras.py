from __future__ import annotations

import pytest

from app import loras
from app.loras import LoraEntry, LoraRegistry, apply_to_workflow, resolve, suggest


@pytest.fixture()
def registry(tmp_path, monkeypatch):
    models = tmp_path / "models" / "loras"
    models.mkdir(parents=True)
    for name in ("pixel.safetensors", "photo.safetensors", "anime.safetensors"):
        (models / name).write_bytes(b"stub")

    entries = {
        "speed-builtin": LoraEntry(
            id="speed-builtin", repo="x", file="sdxl_lightning_4step_lora.safetensors",
            profiles=["sdxl_fast"], kind="speed", builtin=True,
            path=models / "sdxl_lightning_4step_lora.safetensors",
        ),
        "pixel": LoraEntry(
            id="pixel", repo="x", file="pixel.safetensors", profiles=["sdxl_fast"],
            kind="style", tags=["pixel-art"], weight_default=0.7,
            weight_range=[0.3, 1.0], needs_clip=True, path=models / "pixel.safetensors",
        ),
        "photo": LoraEntry(
            id="photo", repo="x", file="photo.safetensors", profiles=["sdxl_fast"],
            kind="style", tags=["photoreal"], path=models / "photo.safetensors",
        ),
        "anime": LoraEntry(
            id="anime", repo="x", file="anime.safetensors", profiles=["sdxl_photo"],
            kind="style", tags=["anime"], path=models / "anime.safetensors",
        ),
    }
    reg = LoraRegistry()
    reg.entries = entries
    monkeypatch.setattr(__import__("app.loras", fromlist=["x"]), "LoraRegistry",
                        lambda: reg)
    return reg


def test_speed_lora_is_never_reintroduced(registry):
    # built-in speed LoRAs are already wired into the graph; suggesting them again
    # would stack the same weights twice
    for prompt in ("pixel art", "fast distilled", "", "photoreal"):
        picks = suggest(registry, "sdxl_fast", prompt)
        assert all(p["id"] != "speed-builtin" for p in picks)


def test_suggestion_matches_tags_and_respects_architecture(registry):
    picks = suggest(registry, "sdxl_fast", "a pixel art scene")
    assert [p["id"] for p in picks] == ["pixel"]
    # anime LoRA belongs to flux only
    assert all(p["id"] != "anime" for p in suggest(registry, "sdxl_fast", "anime"))


def test_synonyms_match(registry):
    picks = suggest(registry, "sdxl_fast", "a realistic photograph of a cat")
    assert [p["id"] for p in picks] == ["photo"]


def test_weight_is_clamped_to_range(registry):
    picks = resolve(registry, "sdxl_fast", "manual", "", [{"id": "pixel", "weight": 9.0}])
    assert picks[0]["weight"] == 1.0
    picks = resolve(registry, "sdxl_fast", "manual", "", [{"id": "pixel", "weight": 0.0}])
    assert picks[0]["weight"] == 0.3


def test_unknown_and_uninstalled_are_ignored(registry, tmp_path):
    assert resolve(registry, "sdxl_fast", "manual", "", [{"id": "nope"}]) == []
    registry.entries["pixel"].path = tmp_path / "gone.safetensors"
    assert resolve(registry, "sdxl_fast", "manual", "", [{"id": "pixel"}]) == []


def test_off_mode_selects_nothing(registry):
    assert resolve(registry, "sdxl_fast", "off", "pixel art", [{"id": "pixel"}]) == []


def test_max_two_loras(registry):
    picks = resolve(
        registry, "sdxl_fast", "manual", "",
        [{"id": "pixel"}, {"id": "photo"}, {"id": "pixel"}],
    )
    assert len(picks) <= loras.MAX_LORAS


def _sdxl_graph():
    return {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "x"}},
        "10": {"class_type": "LoraLoader", "inputs": {
            "model": ["4", 0], "clip": ["4", 1], "lora_name": "lightning",
            "strength_model": 1.0, "strength_clip": 1.0}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "p", "clip": ["10", 1]}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["10", 0]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
    }


def test_apply_inserts_and_rewires_sdxl_clip():
    graph = _sdxl_graph()
    base = {"node": "10", "model_out": 0, "clip_out": 1}
    applied = apply_to_workflow(
        graph, base,
        [{"id": "pixel", "file": "pixel.safetensors", "weight": 0.7,
          "strength_clip": 0.7, "needs_clip": True}],
    )
    assert [a["id"] for a in applied] == ["pixel"]
    assert graph["lora_0"]["class_type"] == "LoraLoader"
    assert graph["lora_0"]["inputs"]["model"] == ["10", 0]
    assert graph["lora_0"]["inputs"]["clip"] == ["10", 1]
    # consumers of the base now read the LoRA
    assert graph["3"]["inputs"]["model"] == ["lora_0", 0]
    assert graph["6"]["inputs"]["clip"] == ["lora_0", 1]
    # the base itself and the checkpoint are untouched
    assert graph["10"]["inputs"]["model"] == ["4", 0]
    assert graph["8"]["inputs"]["vae"] == ["4", 2]


def test_apply_chains_two_and_avoids_cycles():
    graph = _sdxl_graph()
    base = {"node": "10", "model_out": 0, "clip_out": 1}
    apply_to_workflow(graph, base, [
        {"id": "a", "file": "a.safetensors", "weight": 0.5, "needs_clip": True},
        {"id": "b", "file": "b.safetensors", "weight": 0.5, "needs_clip": True},
    ])
    assert graph["lora_0"]["inputs"]["model"] == ["10", 0]
    assert graph["lora_1"]["inputs"]["model"] == ["lora_0", 0]
    assert graph["lora_1"]["inputs"]["clip"] == ["lora_0", 1]
    assert graph["3"]["inputs"]["model"] == ["lora_1", 0]
    assert graph["6"]["inputs"]["clip"] == ["lora_1", 1]


def test_apply_model_only_does_not_touch_clip():
    graph = {
        "28": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["10", 0], "lora_name": "x"}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["28", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["20", 0]}},
    }
    apply_to_workflow(graph, {"node": "28", "model_out": 0},
                      [{"id": "s", "file": "s.safetensors", "weight": 0.6, "needs_clip": False}])
    assert graph["lora_0"]["class_type"] == "LoraLoaderModelOnly"
    assert graph["3"]["inputs"]["model"] == ["lora_0", 0]
    assert graph["6"]["inputs"]["clip"] == ["20", 0]


def test_apply_without_selection_is_a_noop():
    graph = _sdxl_graph()
    before = str(graph)
    assert apply_to_workflow(graph, {"node": "10", "model_out": 0}, []) == []
    assert str(graph) == before


def test_inject_triggers_adds_only_missing():
    chosen = [{"triggers": ["pixel art", "8-bit"], "append_triggers": True}]
    prompt, added = loras.inject_triggers("a pixel art forest", chosen)
    assert added == ["8-bit"]
    assert prompt == "a pixel art forest, 8-bit"


def test_inject_triggers_ignored_when_flag_off():
    chosen = [{"triggers": ["pixel art"], "append_triggers": False}]
    prompt, added = loras.inject_triggers("a forest", chosen)
    assert added == []
    assert prompt == "a forest"
