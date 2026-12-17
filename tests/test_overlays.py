from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import backends, config, lora_cli, loras, overlays, studio, workflows
from app.model_catalog import CatalogError, load_catalog


def _manifest(root: Path, overlay_id: str = "private") -> Path:
    root.mkdir(parents=True)
    (root / "overlay.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "id": overlay_id,
                "name": overlay_id.title(),
                "version": "1.0.0",
                "requires_core": "0.1.0",
                "workflows": "workflows",
                "loras": "loras",
                "studio": "studio",
                "models": "models/catalog.json",
                "backends": "backends",
            }
        ),
        encoding="utf-8",
    )
    return root


def _workflow(root: Path, profile_id: str, *, name: str, rating: str = "public"):
    path = root / "workflows" / profile_id
    path.mkdir(parents=True)
    manifest = {
        "id": profile_id,
        "name": name,
        "kind": "image",
        "utility": "probe",
        "rating": rating,
        "enabled": True,
    }
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _empty_overlay(root: Path, overlay_id: str = "private") -> Path:
    root = _manifest(root, overlay_id)
    (root / "workflows").mkdir(parents=True, exist_ok=True)
    (root / "loras").mkdir(parents=True, exist_ok=True)
    (root / "loras" / "registry.json").write_text('{"loras":[]}', encoding="utf-8")
    (root / "studio" / "templates").mkdir(parents=True, exist_ok=True)
    (root / "models").mkdir(parents=True, exist_ok=True)
    (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
    (root / "backends").mkdir(parents=True, exist_ok=True)
    (root / "backends" / "backends.json").write_text(
        '{"backends":[]}', encoding="utf-8"
    )
    return root


def _alternate_catalog(payload: dict) -> dict:
    bundle_ids = {item["id"]: f"alternate-{item['id']}" for item in payload["bundles"]}
    variant_ids = {
        variant["id"]: f"alternate-{variant['id']}"
        for bundle in payload["bundles"]
        for variant in bundle["variants"]
    }
    result = json.loads(json.dumps(payload))
    for bundle in result["bundles"]:
        bundle["id"] = bundle_ids[bundle["id"]]
        for variant in bundle["variants"]:
            variant["id"] = variant_ids[variant["id"]]
            variant["fallback_variant_ids"] = [
                variant_ids[item] for item in variant["fallback_variant_ids"]
            ]
    return result


def _workflow_only_overlay(root: Path) -> Path:
    overlay = _empty_overlay(root)
    manifest_path = overlay / "overlay.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for resource in ("loras", "models", "backends", "studio"):
        manifest[resource] = None
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _workflow(overlay, "overlay-only", name="Overlay Only")
    return overlay


def test_no_overlay_preserves_all_builtin_registry_behavior(monkeypatch):
    monkeypatch.setattr(config, "OVERLAY_ROOTS", ())
    profiles = workflows.ProfileRegistry().reload()
    assert "sdxl_fast" in profiles
    assert studio.load_templates()


def test_workflow_overlay_add_override_precedence_and_rating(tmp_path, monkeypatch):
    base = tmp_path / "base"
    overlay1 = _manifest(tmp_path / "one", "one")
    overlay2 = _manifest(tmp_path / "two", "two")
    _workflow(base, "base", name="Base")
    _workflow(overlay1, "base", name="Overlay One")
    _workflow(overlay1, "added", name="Added")
    _workflow(overlay1, "rated", name="Rated", rating="nsfw")
    _workflow(overlay2, "base", name="Overlay Two")
    for root in (overlay1, overlay2):
        (root / "loras").mkdir(exist_ok=True)
        (root / "loras" / "registry.json").write_text('{"loras":[]}')
        (root / "studio" / "templates").mkdir(parents=True)
        (root / "models").mkdir(exist_ok=True)
        (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
        (root / "backends").mkdir(exist_ok=True)
        (root / "backends" / "backends.json").write_text(
            '{"backends":[]}'
        )
    monkeypatch.setattr(config, "WORKFLOWS_DIR", base)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay1, overlay2))

    profiles = workflows.ProfileRegistry().reload()

    assert profiles["base"].name == "Overlay Two"
    assert profiles["added"].name == "Added"
    assert profiles["rated"].enabled is False
    assert profiles["rated"].available() is False


def test_overlay_workflow_opt_in_does_not_enable_rated_core(tmp_path, monkeypatch):
    from app.rating_policy import RatingPolicy

    base = tmp_path / "base"
    overlay = _workflow_only_overlay(tmp_path / "overlay")
    _workflow(base, "core-rated", name="Core Rated", rating="nsfw")
    _workflow(overlay, "overlay-rated", name="Overlay Rated", rating="nsfw")
    monkeypatch.setattr(config, "WORKFLOWS_DIR", base / "workflows")
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))
    monkeypatch.setattr(
        workflows.rating_policy,
        "current",
        lambda: RatingPolicy(True),
    )

    profiles = workflows.ProfileRegistry().reload()

    assert profiles["core-rated"].enabled is False
    assert profiles["core-rated"].origin == "core"
    assert profiles["overlay-rated"].enabled is True
    assert profiles["overlay-rated"].origin == "overlay"


def test_lora_studio_backend_stable_id_precedence(tmp_path, monkeypatch):
    root = _manifest(tmp_path / "overlay")
    lora_dir = root / "loras"
    lora_dir.mkdir()
    (lora_dir / "registry.json").write_text(
        json.dumps({
            "loras": [
                {
                    "id": "shared",
                    "file": "shared.safetensors",
                    "profiles": ["sdxl_fast"],
                    "rating": "nsfw",
                },
                {
                    "id": "public",
                    "file": "public.safetensors",
                    "profiles": ["sdxl_fast"],
                },
            ]
        }),
        encoding="utf-8",
    )
    (root / "studio" / "templates").mkdir(parents=True)
    (root / "studio" / "templates" / "overlay.json").write_text(
        json.dumps({"id": "free", "name": "Overlay Free", "items": []}),
        encoding="utf-8",
    )
    (root / "models").mkdir()
    (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
    (root / "backends").mkdir()
    (root / "backends" / "backends.json").write_text(
        json.dumps({
            "default": "local",
            "backends": [
                {"id": "local", "url": "http://127.0.0.1:8188", "kind": "local"},
                {
                    "id": "shared",
                    "url": "https://gpu.example",
                    "rating": "nsfw",
                },
            ],
        }),
        encoding="utf-8",
    )
    (root / "workflows").mkdir()
    base_loras = tmp_path / "base-loras.json"
    base_loras.write_text(json.dumps({
        "loras": [{"id": "shared", "file": "base.safetensors", "profiles": []}]
    }))
    base_backends = tmp_path / "base-backends.json"
    base_backends.write_text(json.dumps({
        "default": "local",
        "backends": [{
            "id": "local", "url": "http://127.0.0.1:8188", "kind": "local"
        }],
    }))
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root,))
    monkeypatch.setattr(config, "LORA_REGISTRY", base_loras)
    monkeypatch.setattr(config, "BACKENDS_FILE", base_backends)
    monkeypatch.setattr(config, "STUDIO_TEMPLATES_DIR", config.ASSETS_DIR / "studio/templates")

    lora_registry = loras.LoraRegistry()
    loaded_loras = lora_registry.load()
    loaded_templates = {item["id"]: item for item in studio.load_templates()}
    loaded_backends = backends.BackendRegistry().load()

    assert loaded_loras["shared"].file == "shared.safetensors"
    assert loaded_loras["shared"].enabled is False
    assert loaded_loras["shared"].origin == "overlay"
    assert loaded_loras["public"].enabled is True
    assert loaded_templates["free"]["name"] == "Overlay Free"
    assert loaded_backends["shared"].url == "https://gpu.example"
    assert loaded_backends["shared"].enabled is False
    assert loaded_backends["shared"].origin == "overlay"


def test_model_catalog_overlay_merges_by_bundle_and_variant(tmp_path, monkeypatch):
    root = _manifest(tmp_path / "overlay")
    for directory in ("workflows", "loras", "studio/templates", "backends"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "loras" / "registry.json").write_text('{"loras":[]}')
    (root / "backends" / "backends.json").write_text('{"backends":[]}')
    base = json.loads(config.MODEL_CATALOG.read_text(encoding="utf-8"))
    image = next(item for item in base["bundles"] if item["id"] == "starter-image-sdxl")
    variant = image["variants"][0]
    variant["id"] = "starter-image-overlay"
    variant["name"] = "Overlay Image"
    variant["default"] = False
    variant["rating"] = "nsfw"
    variant["fallback_variant_ids"] = ["starter-image-ssd-1b"]
    image["variants"] = [variant]
    (root / "models").mkdir()
    (root / "models" / "catalog.json").write_text(
        json.dumps({
            "schema_version": 1,
            "generated_at": "2026-12-16T00:00:00Z",
            "bundles": [image],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root,))

    catalog = load_catalog()

    assert catalog.bundle("starter-image-sdxl") is not None
    assert catalog.variant("starter-image-overlay")[1].origin == "overlay"
    assert catalog.variant("starter-image-overlay") is not None
    assert catalog.variant("starter-image-overlay")[1].available is False
    assert catalog.variant("starter-image-sdxl-4step") is not None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", 1.0),
        ("id", "Bad ID"),
        ("version", "latest"),
        ("workflows", "../escape"),
        ("requires_core", "999.0.0"),
    ],
)
def test_overlay_manifest_rejects_invalid_contract(tmp_path, field, value):
    root = _manifest(tmp_path / field)
    for resource in ("workflows", "loras", "studio", "models", "backends"):
        path = root / resource
        path.mkdir(exist_ok=True)
    manifest_path = root / "overlay.json"
    data = json.loads(manifest_path.read_text())
    data[field] = value
    manifest_path.write_text(json.dumps(data))

    with pytest.raises(overlays.OverlayError):
        overlays.load_overlay(root)


def test_overlay_ids_must_be_unique(tmp_path):
    first = _manifest(tmp_path / "first", "same")
    second = _manifest(tmp_path / "second", "same")
    for root in (first, second):
        for resource in ("workflows", "loras", "studio", "models", "backends"):
            (root / resource).mkdir(exist_ok=True)
        (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())

    with pytest.raises(overlays.OverlayError, match="duplicate"):
        overlays.load_plan((first, second))


def test_doctor_overlay_reports_validation_error(tmp_path, monkeypatch, capsys):
    root = _manifest(tmp_path / "overlay")
    (root / "workflows").mkdir()
    (root / "loras").mkdir()
    (root / "studio").mkdir()
    (root / "models").mkdir()
    (root / "backends").mkdir()
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root,))
    from app import cli

    async def asyncio_result(value):
        return value

    async def stack_status():
        return {}

    monkeypatch.setattr(cli, "_stack_status", stack_status)

    result = cli.main(["doctor", "--overlay"])

    assert result == 1
    output = json.loads(capsys.readouterr().out)
    assert output["overlay_error"]


def test_overlay_loads_from_installed_package_fixture(tmp_path, monkeypatch):
    package = tmp_path / "site-packages" / "app" / "resources"
    root = _manifest(tmp_path / "overlay")
    for resource in ("workflows", "loras", "studio/templates", "models", "backends"):
        (root / resource).mkdir(parents=True, exist_ok=True)
    (root / "loras" / "registry.json").write_text('{"loras":[]}')
    (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
    (root / "backends" / "backends.json").write_text('{"backends":[]}')
    package.mkdir(parents=True)
    monkeypatch.setattr(config, "ASSETS_DIR", package)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root,))

    assert overlays.validate_content()["overlays"][0]["root"] == str(root)


def test_lora_save_keeps_overlay_entries_out_of_base(tmp_path, monkeypatch):
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps({
            "loras": [
                {
                    "id": "shared",
                    "file": "base.safetensors",
                    "profiles": ["sdxl_fast"],
                }
            ]
        }),
        encoding="utf-8",
    )
    overlay = _empty_overlay(tmp_path / "overlay")
    (overlay / "loras" / "registry.json").write_text(
        json.dumps({
            "loras": [
                {
                    "id": "shared",
                    "file": "overlay.safetensors",
                    "profiles": ["sdxl_fast"],
                },
                {
                    "id": "overlay-only",
                    "file": "overlay-only.safetensors",
                    "profiles": ["sdxl_fast"],
                },
                {
                    "id": "file-owner",
                    "file": "collision.safetensors",
                    "profiles": ["sdxl_fast"],
                },
            ]
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "LORA_REGISTRY", base)
    monkeypatch.setattr(config, "LORA_REGISTRY_BASE", base)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    registry = loras.LoraRegistry()
    registry.load()
    loras.save_registry(registry)
    saved = json.loads(base.read_text(encoding="utf-8"))

    assert {item["id"] for item in saved["loras"]} == {"shared"}
    assert saved["loras"][0]["file"] == "base.safetensors"
    monkeypatch.setattr(config, "OVERLAY_ROOTS", ())
    reloaded = loras.LoraRegistry().load()
    assert set(reloaded) == {"shared"}


def test_lora_mutations_refuse_overlay_winners(tmp_path, monkeypatch):
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps({
            "loras": [
                {
                    "id": "shared",
                    "file": "base.safetensors",
                    "profiles": ["sdxl_fast"],
                }
            ]
        }),
        encoding="utf-8",
    )
    overlay = _empty_overlay(tmp_path / "overlay")
    (overlay / "loras" / "registry.json").write_text(
        json.dumps({
            "loras": [
                {
                    "id": "shared",
                    "file": "overlay.safetensors",
                    "profiles": ["sdxl_fast"],
                },
                {
                    "id": "overlay-only",
                    "file": "overlay-only.safetensors",
                    "profiles": ["sdxl_fast"],
                },
                {
                    "id": "file-owner",
                    "file": "collision.safetensors",
                    "profiles": ["sdxl_fast"],
                },
            ]
        }),
        encoding="utf-8",
    )
    model_dir = tmp_path / "models"
    (model_dir / "loras").mkdir(parents=True)
    overlay_file = model_dir / "loras" / "overlay-only.safetensors"
    shared_file = model_dir / "loras" / "overlay.safetensors"
    collision_file = model_dir / "loras" / "collision.safetensors"
    overlay_file.write_bytes(b"overlay")
    shared_file.write_bytes(b"shared")
    collision_file.write_bytes(b"collision")
    source = tmp_path / "overlay-only.safetensors"
    source.write_bytes(b"source")
    monkeypatch.setattr(config, "LORA_REGISTRY", base)
    monkeypatch.setattr(config, "LORA_REGISTRY_BASE", base)
    monkeypatch.setattr(config, "MODELS_DIR", model_dir)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))
    before = base.read_text(encoding="utf-8")

    assert (
        lora_cli.cmd_remove(SimpleNamespace(id="overlay-only", yes=True)) == 1
    )
    assert (
        lora_cli.cmd_remove(SimpleNamespace(id="shared", yes=True)) == 1
    )
    add_local_args = SimpleNamespace(
        path=str(source),
        id="overlay-only",
        profiles="sdxl_fast",
        kind="style",
        triggers="",
        tags="",
        weight=0.8,
        min_weight=0.0,
        max_weight=1.0,
        needs_clip=False,
        append_triggers=False,
        notes="",
    )
    assert lora_cli.cmd_add_local(add_local_args) == 1
    add_collision_args = SimpleNamespace(
        **{
            **vars(add_local_args),
            "id": "collision",
        }
    )
    assert lora_cli.cmd_add_local(add_collision_args) == 1
    monkeypatch.setattr(
        lora_cli,
        "_get",
        lambda *args, **kwargs: pytest.fail("overlay refusal must happen before network"),
    )
    assert (
        lora_cli.cmd_add(
            SimpleNamespace(
                id="overlay-only",
                file=None,
                repo="owner/model",
            )
        )
        == 1
    )
    assert overlay_file.read_bytes() == b"overlay"
    assert shared_file.read_bytes() == b"shared"
    assert collision_file.read_bytes() == b"collision"
    assert base.read_text(encoding="utf-8") == before


def test_lora_remove_refuses_inherited_base_under_env_override(
    tmp_path, monkeypatch
):
    base = tmp_path / "base.json"
    env = tmp_path / "env.json"
    base.write_text(
        '{"loras":[{"id":"base-only","file":"base-only.safetensors"}]}',
        encoding="utf-8",
    )
    env.write_text('{"loras":[]}', encoding="utf-8")
    model_file = tmp_path / "models" / "loras" / "base-only.safetensors"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"base")
    before = base.read_text(encoding="utf-8")
    monkeypatch.setenv("KIYORA_LORA_REGISTRY", str(env))
    monkeypatch.setattr(config, "LORA_REGISTRY_BASE", base)
    monkeypatch.setattr(config, "LORA_REGISTRY", env)
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "OVERLAY_ROOTS", ())

    assert lora_cli.cmd_remove(SimpleNamespace(id="base-only", yes=True)) == 1
    assert base.read_text(encoding="utf-8") == before
    assert model_file.exists()


def test_valid_partial_catalog_and_doctor_use_effective_merge(
    tmp_path, monkeypatch
):
    overlay = _empty_overlay(tmp_path / "overlay")
    payload = json.loads(config.MODEL_CATALOG.read_text(encoding="utf-8"))
    payload["bundles"] = [payload["bundles"][0]]
    (overlay / "models" / "catalog.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))
    from app import cli

    def forbidden_stack():
        raise AssertionError("overlay doctor must not probe services")

    monkeypatch.setattr(cli, "_stack_status", forbidden_stack)

    assert load_catalog().defaults().keys() == {"image", "video"}
    assert cli.main(["doctor", "--overlay"]) == 0


def test_invalid_effective_catalog_fallback_fails_runtime_and_doctor(
    tmp_path, monkeypatch
):
    overlay = _empty_overlay(tmp_path / "overlay")
    payload = json.loads(config.MODEL_CATALOG.read_text(encoding="utf-8"))
    payload["bundles"] = [payload["bundles"][0]]
    payload["bundles"][0]["variants"][0]["fallback_variant_ids"] = ["missing"]
    (overlay / "models" / "catalog.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    with pytest.raises(CatalogError, match="unknown variant"):
        load_catalog()
    with pytest.raises(CatalogError, match="unknown variant"):
        overlays.validate_content()


@pytest.mark.parametrize(
    ("resource", "mutation", "message"),
    [
        ("workflows", "regular-file", "directory"),
        ("loras", "missing-file", "file must be a non-empty string"),
        ("backends", "missing-url", r"backends\[0\]\.url"),
    ],
)
def test_overlay_runtime_validation_rejects_malformed_resources(
    tmp_path, monkeypatch, resource, mutation, message
):
    overlay = _empty_overlay(tmp_path / "overlay")
    if mutation == "regular-file":
        (overlay / "workflows").rmdir()
        (overlay / "workflows").write_text("not a directory", encoding="utf-8")
    elif mutation == "missing-file":
        (overlay / "loras" / "registry.json").write_text(
            '{"loras":[{"id":"bad"}]}', encoding="utf-8"
        )
    elif mutation == "missing-url":
        (overlay / "backends" / "backends.json").write_text(
            '{"backends":[{"id":"bad"}]}', encoding="utf-8"
        )
    manifest = json.loads((overlay / "overlay.json").read_text(encoding="utf-8"))
    (overlay / "overlay.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    with pytest.raises(overlays.OverlayError, match=message):
        if resource == "workflows":
            workflows.ProfileRegistry().reload()
        elif resource == "loras":
            loras.LoraRegistry().load()
        else:
            backends.BackendRegistry().load()


def test_overlay_manifest_rejects_coerced_identifier_and_name(tmp_path):
    for field, value in (("id", 7), ("name", 7)):
        root = _empty_overlay(tmp_path / field)
        manifest = json.loads((root / "overlay.json").read_text(encoding="utf-8"))
        manifest[field] = value
        (root / "overlay.json").write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(overlays.OverlayError, match="non-empty string"):
            overlays.load_overlay(root)


def test_direct_environment_registry_overrides_win_overlay_collisions(
    tmp_path, monkeypatch
):
    overlay = _empty_overlay(tmp_path / "overlay")
    base_loras = tmp_path / "base-loras.json"
    env_loras = tmp_path / "env-loras.json"
    base_backends = tmp_path / "base-backends.json"
    env_backends = tmp_path / "env-backends.json"
    base_catalog = tmp_path / "base-catalog.json"
    env_catalog = tmp_path / "env-catalog.json"
    base_loras.write_text('{"loras":[{"id":"shared","file":"base.safetensors"}]}')
    env_loras.write_text('{"loras":[{"id":"shared","file":"env.safetensors"}]}')
    base_backends.write_text(
        '{"backends":[{"id":"shared","url":"http://base.example"}]}'
    )
    env_backends.write_text(
        '{"backends":[{"id":"shared","url":"http://env.example"}]}'
    )
    base_payload = json.loads(config.MODEL_CATALOG.read_text(encoding="utf-8"))
    base_catalog.write_text(json.dumps(base_payload), encoding="utf-8")
    overlay_payload = json.loads(json.dumps(base_payload))
    overlay_payload["bundles"] = [overlay_payload["bundles"][0]]
    overlay_payload["bundles"][0]["variants"][0]["name"] = "Overlay winner"
    (overlay / "models" / "catalog.json").write_text(
        json.dumps(overlay_payload), encoding="utf-8"
    )
    env_payload = json.loads(json.dumps(base_payload))
    env_payload["bundles"] = [env_payload["bundles"][0]]
    env_payload["bundles"][0]["variants"][0]["name"] = "Environment winner"
    env_catalog.write_text(json.dumps(env_payload), encoding="utf-8")
    (overlay / "loras" / "registry.json").write_text(
        '{"loras":[{"id":"shared","file":"overlay.safetensors"}]}'
    )
    (overlay / "backends" / "backends.json").write_text(
        '{"backends":[{"id":"shared","url":"http://overlay.example"}]}'
    )

    monkeypatch.setenv("KIYORA_LORA_REGISTRY", str(env_loras))
    monkeypatch.setenv("KIYORA_BACKENDS_FILE", str(env_backends))
    monkeypatch.setenv("KIYORA_MODEL_CATALOG", str(env_catalog))
    monkeypatch.setattr(config, "LORA_REGISTRY_BASE", base_loras)
    monkeypatch.setattr(config, "LORA_REGISTRY", env_loras)
    monkeypatch.setattr(config, "BACKENDS_FILE_BASE", base_backends)
    monkeypatch.setattr(config, "BACKENDS_FILE", env_backends)
    monkeypatch.setattr(config, "MODEL_CATALOG_BASE", base_catalog)
    monkeypatch.setattr(config, "MODEL_CATALOG", env_catalog)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    assert loras.LoraRegistry().load()["shared"].file == "env.safetensors"
    assert (
        backends.BackendRegistry().load()["shared"].url
        == "http://env.example"
    )
    assert (
        load_catalog().variant("starter-image-sdxl-4step")[1].name
        == "Environment winner"
    )


@pytest.mark.parametrize("mixed_overlay", [False, True])
def test_environment_catalog_replaces_defaults_without_model_overlays(
    tmp_path, monkeypatch, mixed_overlay
):
    payload = _alternate_catalog(
        json.loads(config.MODEL_CATALOG.read_text(encoding="utf-8"))
    )
    selected = tmp_path / "selected-catalog.json"
    selected.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("KIYORA_MODEL_CATALOG", str(selected))
    monkeypatch.setattr(config, "MODEL_CATALOG", selected)
    monkeypatch.setattr(config, "MODEL_CATALOG_BASE", config.ASSETS_DIR / "models/catalog.json")
    monkeypatch.setattr(
        config,
        "OVERLAY_ROOTS",
        (_workflow_only_overlay(tmp_path / "overlay"),)
        if mixed_overlay
        else (),
    )

    loaded = load_catalog()

    assert loaded == load_catalog(selected)
    assert loaded.bundle("starter-image-sdxl") is None
    assert loaded.bundle("alternate-starter-image-sdxl") is not None
    assert set(loaded.defaults()) == {"image", "video"}


def test_environment_registries_replace_without_matching_resource_overlays(
    tmp_path, monkeypatch
):
    base_loras = tmp_path / "base-loras.json"
    env_loras = tmp_path / "env-loras.json"
    base_backends = tmp_path / "base-backends.json"
    env_backends = tmp_path / "env-backends.json"
    base_loras.write_text(
        '{"loras":[{"id":"base-only","file":"base.safetensors"}]}',
        encoding="utf-8",
    )
    env_loras.write_text(
        '{"loras":[{"id":"env-only","file":"env.safetensors"}]}',
        encoding="utf-8",
    )
    base_backends.write_text(
        '{"backends":[{"id":"base-only","url":"http://base.example"}]}',
        encoding="utf-8",
    )
    env_backends.write_text(
        '{"default":"env-only","backends":['
        '{"id":"env-only","url":"http://env.example"}]}',
        encoding="utf-8",
    )
    overlay = _workflow_only_overlay(tmp_path / "overlay")
    monkeypatch.setenv("KIYORA_LORA_REGISTRY", str(env_loras))
    monkeypatch.setenv("KIYORA_BACKENDS_FILE", str(env_backends))
    monkeypatch.setattr(config, "LORA_REGISTRY_BASE", base_loras)
    monkeypatch.setattr(config, "LORA_REGISTRY", env_loras)
    monkeypatch.setattr(config, "BACKENDS_FILE_BASE", base_backends)
    monkeypatch.setattr(config, "BACKENDS_FILE", env_backends)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    assert set(loras.LoraRegistry().load()) == {"env-only"}
    backend_registry = backends.BackendRegistry()
    assert set(backend_registry.load()) == {"env-only"}
    assert backend_registry.default().id == "env-only"


@pytest.mark.parametrize(
    ("from_env", "alias"),
    [(True, False), (False, False), (True, True)],
    ids=["env-exact-path", "toml-exact-path", "env-symlink-alias"],
)
def test_selected_registry_cannot_write_or_mutate_overlay_file(
    tmp_path, monkeypatch, from_env, alias
):
    overlay = _empty_overlay(tmp_path / "overlay")
    overlay_registry = overlay / "loras" / "registry.json"
    original = (
        '{"loras":[{"id":"overlay-only","file":"overlay.safetensors",'
        '"rating":"nsfw","profiles":["sdxl_fast"]}]}\n'
    )
    overlay_registry.write_text(original, encoding="utf-8")
    selected = overlay_registry
    if alias:
        selected = tmp_path / "selected.json"
        selected.symlink_to(overlay_registry)
    if from_env:
        monkeypatch.setenv("KIYORA_LORA_REGISTRY", str(selected))
    else:
        monkeypatch.delenv("KIYORA_LORA_REGISTRY", raising=False)
    monkeypatch.setattr(config, "LORA_REGISTRY", selected)
    monkeypatch.setattr(
        config,
        "LORA_REGISTRY_BASE",
        tmp_path / "base.json" if from_env else selected,
    )
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    with pytest.raises(overlays.OverlayError, match="overlay-owned and read-only"):
        loras.save_registry(loras.LoraRegistry())

    registry = loras.LoraRegistry()
    registry.load()
    assert registry.writable is False
    with pytest.raises(overlays.OverlayError, match="overlay-owned and read-only"):
        loras.save_registry(registry)

    source = tmp_path / "source.safetensors"
    source.write_bytes(b"source")
    args = SimpleNamespace(
        path=str(source),
        id="new-entry",
        profiles="sdxl_fast",
        kind="style",
        triggers="",
        tags="",
        weight=0.8,
        min_weight=0.0,
        max_weight=1.0,
        needs_clip=False,
        append_triggers=False,
        notes="",
    )
    assert lora_cli.cmd_add_local(args) == 1
    assert lora_cli.cmd_remove(SimpleNamespace(id="overlay-only", yes=True)) == 1
    assert overlay_registry.read_text(encoding="utf-8") == original
    assert not (tmp_path / "models" / "loras" / "new-entry.safetensors").exists()


def test_overlay_backends_keep_implicit_local_and_choose_enabled_default(
    tmp_path, monkeypatch
):
    overlay = _empty_overlay(tmp_path / "overlay")
    (overlay / "backends" / "backends.json").write_text(
        json.dumps({
            "default": "rated",
            "backends": [
                {
                    "id": "rated",
                    "url": "http://rated.example",
                    "rating": "nsfw",
                },
                {"id": "remote", "url": "http://remote.example"},
            ],
        }),
        encoding="utf-8",
    )
    missing_base = tmp_path / "missing" / "backends.json"
    monkeypatch.setattr(config, "BACKENDS_FILE", missing_base)
    monkeypatch.setattr(config, "BACKENDS_FILE_BASE", missing_base)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    registry = backends.BackendRegistry()
    loaded = registry.load()

    assert set(loaded) == {"local", "rated", "remote"}
    assert registry.default().id == "local"
    assert loaded["rated"].enabled is False
    assert loaded["remote"].enabled is True
    assert overlays.validate_content()["ok"] is True


@pytest.mark.parametrize("rating", [7, None, "", "private"])
def test_overlay_backends_reject_malformed_ratings(tmp_path, monkeypatch, rating):
    overlay = _empty_overlay(tmp_path / "overlay")
    (overlay / "backends" / "backends.json").write_text(
        json.dumps({
            "backends": [{
                "id": "invalid",
                "url": "http://invalid.example",
                "rating": rating,
            }]
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    with pytest.raises(overlays.OverlayError, match="rating"):
        backends.BackendRegistry().load()


@pytest.mark.parametrize("resource", ["workflow", "studio"])
@pytest.mark.parametrize("rating", [False, None, "", 7, "private"])
def test_overlay_workflow_and_studio_reject_explicit_bad_ratings(
    tmp_path, monkeypatch, capsys, resource, rating
):
    overlay = _empty_overlay(tmp_path / "overlay")
    if resource == "workflow":
        _workflow(overlay, "bad-rating", name="Bad Rating", rating=rating)
        runtime = workflows.ProfileRegistry().reload
    else:
        (overlay / "studio" / "templates" / "bad-rating.json").write_text(
            json.dumps({
                "id": "bad-rating",
                "name": "Bad Rating",
                "rating": rating,
                "items": [],
            }),
            encoding="utf-8",
        )
        runtime = studio.load_templates
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    with pytest.raises(overlays.OverlayError, match="rating"):
        runtime()

    from app import cli

    monkeypatch.setattr(
        cli,
        "_stack_status",
        lambda: pytest.fail("overlay doctor must remain offline"),
    )
    assert cli.main(["doctor", "--overlay"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert "rating" in report["overlay_error"]


@pytest.mark.parametrize("resource", ["workflow", "studio"])
def test_overlay_workflow_and_studio_rating_omission_defaults_public(
    tmp_path, monkeypatch, resource
):
    overlay = _empty_overlay(tmp_path / "overlay")
    if resource == "workflow":
        _workflow(overlay, "unrated", name="Unrated")
        manifest_path = overlay / "workflows" / "unrated" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.pop("rating")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))
        runtime = workflows.ProfileRegistry().reload()
        assert runtime["unrated"].enabled is True
    else:
        (overlay / "studio" / "templates" / "unrated.json").write_text(
            json.dumps({"id": "unrated", "name": "Unrated", "items": []}),
            encoding="utf-8",
        )
        monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))
        assert any(item["id"] == "unrated" for item in studio.load_templates())


def test_overlay_studio_samples_are_suppressed_until_mounted(
    tmp_path, monkeypatch
):
    overlay = _empty_overlay(tmp_path / "overlay")
    (overlay / "studio" / "templates" / "private.json").write_text(
        json.dumps({
            "id": "private",
            "name": "Private",
            "samples": [{"file": "private/preview.png"}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (overlay,))

    template = next(item for item in studio.load_templates() if item["id"] == "private")

    assert template["samples"] == []


def test_doctor_overlay_preserves_base_and_reports_packaged_roots(
    tmp_path, monkeypatch, capsys
):
    root = _manifest(tmp_path / "overlay")
    for resource in ("workflows", "loras", "studio/templates", "models", "backends"):
        (root / resource).mkdir(parents=True, exist_ok=True)
    (root / "loras" / "registry.json").write_text('{"loras":[]}')
    (root / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
    (root / "backends" / "backends.json").write_text('{"backends":[]}')
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root,))
    from app import cli

    async def stack_status():
        return {}

    monkeypatch.setattr(cli, "_stack_status", stack_status)
    assert cli.main(["doctor", "--overlay"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["overlays"]["count"] == 1
    assert output["overlays"]["overlays"][0]["id"] == "private"
    assert output["assets_present"] is True


def test_installed_wheel_doctor_validates_external_overlay(tmp_path):
    repo = config.BASE_DIR
    dist = tmp_path / "dist"
    home = tmp_path / "home"
    runtime = tmp_path / "runtime"
    overlay = _manifest(tmp_path / "private")
    for resource in ("workflows", "loras", "studio/templates", "models", "backends"):
        (overlay / resource).mkdir(parents=True, exist_ok=True)
    (overlay / "loras" / "registry.json").write_text('{"loras":[]}')
    (overlay / "models" / "catalog.json").write_bytes(config.MODEL_CATALOG.read_bytes())
    (overlay / "backends" / "backends.json").write_text('{"backends":[]}')
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist)],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    venv = tmp_path / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [str(venv / "bin" / "pip"), "install", next(dist.glob("*.whl"))],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    env = os.environ | {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "KIYORA_OVERLAYS": str(overlay),
    }
    runtime.mkdir()
    result = subprocess.run(
        [str(venv / "bin" / "kiyora"), "doctor", "--overlay"],
        cwd=runtime,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["overlays"]["count"] == 1
    assert "site-packages" in output["assets_dir"]
