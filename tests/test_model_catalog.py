from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest

from app import config
from app.model_catalog import CatalogError, load_catalog

FIXTURES = Path(__file__).parent / "fixtures"
CATALOG = Path(__file__).parents[1] / "models" / "catalog.json"


def _write_catalog(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _payload() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def test_shipped_catalog_has_verified_no_login_starters():
    catalog = load_catalog(CATALOG)

    assert catalog.schema_version == 1
    assert set(catalog.defaults()) == {"image", "video"}
    variants = {
        variant.id: variant
        for bundle in catalog.bundles
        for variant in bundle.variants
    }
    image = variants["starter-image-sdxl-4step"]
    assert image.default is True
    assert image.auth == "none" and image.gated is False
    assert image.license.id == "openrail-plus-plus"
    assert image.artifacts[0].source_bytes == 6938040682
    assert image.artifacts[0].sha256 == (
        "e0d996ee0013e79d9d3561f50fcafb9a17e3ff07b780358e3b66d67932c4d490"
    )
    video = variants["starter-video-wan22-ti2v-5b"]
    assert video.default is True
    assert video.auth == "none" and video.gated is False
    assert video.license.id == "apache-2.0"
    assert len(video.artifacts) == 3
    assert video.source_bytes_total == sum(
        artifact.source_bytes for artifact in video.artifacts
    )
    assert video.disk_bytes_total == sum(
        artifact.disk_bytes for artifact in video.artifacts
    )
    primary = variants["starter-video-wan22-t2v-14b"]
    assert primary.fallback_variant_ids == ("starter-video-wan22-ti2v-5b",)
    primary_vae = next(item for item in primary.artifacts if item.role == "vae")
    lite_vae = next(item for item in video.artifacts if item.role == "vae")
    assert primary_vae.destination == "vae/wan_2.1_vae.safetensors"
    assert primary_vae.source_bytes == 253815318
    assert lite_vae.destination == "vae/wan2.2_vae.safetensors"
    assert lite_vae.source_bytes == 1409400960
    assert all(artifact.auth == "none" for variant in variants.values() for artifact in variant.artifacts)


def test_consumer_fixtures_pin_fit_and_operation_contracts():
    fit = json.loads(
        (FIXTURES / "model_fit_contract.json").read_text(encoding="utf-8")
    )
    operation = json.loads(
        (FIXTURES / "model_operation_contract.json").read_text(encoding="utf-8")
    )

    assert fit["version"] == 1
    assert fit["hardware"]["runtime"]["rocm"]["state"] == "unknown"
    assert {
        case["id"]: case["verdict"] for case in fit["cases"]
    }["unknown-runtime-does-not-preselect"] == "exceeds_specs"
    fallback = next(
        case
        for case in fit["cases"]
        if case["id"] == "below-minimum-ram-with-viable-fallback"
    )
    assert fallback["verdict"] == "runs_slower"
    assert fallback["selected_variant_id"] == fallback["fallback"]["id"]
    assert fallback["evaluated_variant_id"] == "starter-image-sdxl"
    assert fallback["fallback"]["id"] == "starter-image-sdxl-lite"
    real_case = next(
        case for case in fit["cases"]
        if case["id"] == "catalog-sdxl-to-ssd1b-5gib"
    )
    catalog = load_catalog(CATALOG)
    primary = catalog.variant(real_case["evaluated_variant_id"])[1]
    selected = catalog.variant(real_case["selected_variant_id"])[1]
    assert primary.fallback_variant_ids[0] == selected.id
    assert selected.source_bytes_total == 4465671322
    assert selected.artifacts[0].sha256 == (
        "1895a00bfc769a00b0c0c43a95e433e79e9db8a85402b45a33e8448785bde94d"
    )
    assert real_case["fallback"]["vram_min_mib"] == selected.requirements.vram_min_mib
    assert real_case["fallback"]["ram_min_mib"] == selected.requirements.ram_min_mib
    for case in fit["cases"]:
        for reason in case["reason_codes"]:
            assert {"code", "detected", "required", "blocking", "message"} <= reason.keys()

    wire = operation["operation"]
    assert wire["operation_id"] == "op_01"
    assert "id" not in wire
    assert wire["allowed_actions"] == ["pause", "cancel"]
    assert wire["can_pause"] is True and wire["can_cancel"] is True
    assert wire["can_resume"] is False
    assert operation["transitions"]["verify"]["verifying"] == ["ready", "failed"]
    assert operation["transitions"]["repair"]["pending"] == [
        "downloading",
        "verifying",
        "cancelled",
        "failed",
    ]
    examples = operation["examples"]
    op_examples = [item for item in examples if item["operation_id"] == "op_01"]
    by_state = {example["state"]: example for example in op_examples}
    assert by_state["paused"]["can_resume"] is True
    assert by_state["paused"]["allowed_actions"] == ["resume", "cancel"]
    assert by_state["failed"]["error"]["retryable"] is True
    retry_pending = next(item for item in examples if item["state"] == "pending")
    retry_download = next(
        item for item in examples if item["state"] == "downloading"
    )
    assert retry_pending["attempt"] == retry_download["attempt"] == 2
    assert retry_pending["operation_id"] == retry_download["operation_id"] == "op_01"
    assert retry_pending["attempt"] == by_state["failed"]["attempt"] + 1
    assert [
        wire["revision"],
        by_state["paused"]["revision"],
        by_state["failed"]["revision"],
        retry_pending["revision"],
        retry_download["revision"],
    ] == sorted(
        [
            wire["revision"],
            by_state["paused"]["revision"],
            by_state["failed"]["revision"],
            retry_pending["revision"],
            retry_download["revision"],
        ]
    )
    assert next(
        item for item in examples if item["state"] == "cancelled"
    )["operation_id"] != "op_01"
    assert all(
        set(item) >= {"operation_id", "revision", "attempt", "state", "allowed_actions"}
        for item in examples
    )
    assert "failed" in operation["transitions"]["install"]
    assert "cancelled" in operation["transitions"]["install"]
    assert operation["transitions"]["verify"]["failed"] == ["pending"]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda value: value["bundles"][0].update({"unexpected": True}),
            "unknown fields",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"sha256": "bad"}
            ),
            "64 lowercase hexadecimal",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "../escape.safetensors"}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0].update(
                {"source_bytes_total": 1}
            ),
            "artifact source bytes",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0].update(
                {"fallback_variant_ids": ["missing"]}
            ),
            "unknown variant",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0].update({"auth": "token"}),
            "require no auth",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0].update({"gated": True}),
            "require no auth",
        ),
        (
            lambda value: value.update({"generated_at": "yesterday"}),
            "ISO-8601",
        ),
        (
            lambda value: value.update({"schema_version": 1.0}),
            "integer 1",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"url": "https://user:secret@example.test/model.safetensors"}
            ),
            "credential-free",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "."}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "C:/models/file.bin"}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "checkpoints/CON.safetensors"}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "CON/model.safetensors"}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "folder./model.safetensors"}
            ),
            "canonical safe relative file path",
        ),
        (
            lambda value: value["bundles"][0]["variants"][0]["artifacts"][0].update(
                {"destination": "checkpoints/bad?.safetensors"}
            ),
            "canonical safe relative file path",
        ),
    ],
)
def test_loader_rejects_invalid_entries(tmp_path, mutate, message):
    payload = deepcopy(_payload())
    mutate(payload)

    with pytest.raises(CatalogError, match=message):
        load_catalog(_write_catalog(tmp_path, payload))


def test_loader_rejects_fallback_cycles(tmp_path):
    payload = deepcopy(_payload())
    video = payload["bundles"][1]["variants"]
    video[0]["fallback_variant_ids"] = [video[1]["id"]]
    video[1]["fallback_variant_ids"] = [video[0]["id"]]

    with pytest.raises(CatalogError, match="cycle"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_schema_v1_catalog_rating_is_optional_and_typed(tmp_path):
    payload = deepcopy(_payload())
    payload["bundles"][0]["variants"][0].pop("rating", None)
    path = _write_catalog(tmp_path, payload)

    catalog = load_catalog(path)
    assert catalog.variant("starter-image-sdxl-4step")[1].rating == "public"

    payload["bundles"][0]["variants"][0]["rating"] = 7
    with pytest.raises(CatalogError, match="must be a non-empty string"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_configured_base_catalog_is_validated_before_merge(tmp_path, monkeypatch):
    base = tmp_path / "base.json"
    base.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "MODEL_CATALOG", base)
    monkeypatch.setattr(config, "MODEL_CATALOG_BASE", base)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", ())

    with pytest.raises(CatalogError) as exc:
        load_catalog()
    assert str(base) in str(exc.value)
    assert "missing fields" in str(exc.value)


def test_loader_rejects_cross_bundle_fallback(tmp_path):
    payload = deepcopy(_payload())
    payload["bundles"][0]["variants"][0]["fallback_variant_ids"] = [
        payload["bundles"][1]["variants"][1]["id"]
    ]

    with pytest.raises(CatalogError, match="same bundle"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_loader_rejects_global_duplicate_variant_ids(tmp_path):
    payload = deepcopy(_payload())
    duplicate = payload["bundles"][0]["variants"][0]["id"]
    payload["bundles"][1]["variants"][0]["id"] = duplicate

    with pytest.raises(CatalogError, match="globally unique"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_loader_rejects_duplicate_default_variants(tmp_path):
    payload = deepcopy(_payload())
    payload["bundles"][1]["variants"][0]["default"] = True

    with pytest.raises(CatalogError, match="exactly one"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_loader_requires_one_default_bundle_per_kind(tmp_path):
    payload = deepcopy(_payload())
    payload["bundles"][1]["default"] = False

    with pytest.raises(CatalogError, match="exactly one default video"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_packaging_includes_catalog():
    pyproject = (CATALOG.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"models/catalog.json" = "app/resources/models/catalog.json"' in pyproject


def test_config_selects_catalog_and_wheel_packages_it(tmp_path, monkeypatch):
    copied = tmp_path / "selected.json"
    copied.write_bytes(CATALOG.read_bytes())
    monkeypatch.setattr(config, "MODEL_CATALOG", copied)
    assert load_catalog().bundle("starter-image-sdxl") is not None

    dist = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist)],
        cwd=CATALOG.parents[1],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    wheel = next(dist.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        assert "app/resources/models/catalog.json" in archive.namelist()
