from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from app import config, hardware
from app.comfy_runtime import RuntimeDetection
from app.model_catalog import CatalogError, load_catalog
from app.model_setup import ModelSetupCoordinator, SetupInputs, SetupModelError
from app.workflows import ProfileRegistry, WorkflowError, build_workflow

ROOT = Path(__file__).parents[1]
CONTRACT = ROOT / "tests" / "fixtures" / "mac_starter_contract.json"
CATALOG_PATH = ROOT / "models" / "catalog.json"


def _contract() -> dict[str, Any]:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def _set_path(payload: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    target = payload
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value


def _registry_with_models(models_root: Path) -> ProfileRegistry:
    for relative in (
        ROOT / "workflows" / "sdxl_lightning_mac" / "manifest.json",
    ):
        manifest = json.loads(relative.read_text(encoding="utf-8"))
        for model in manifest.get("requires_models", []):
            destination = models_root / model
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"stub")
    registry = ProfileRegistry()
    registry.reload()
    return registry


@pytest.mark.parametrize(
    "case",
    _contract()["fit_cases"],
    ids=lambda case: case["id"],
)
def test_mac_fit_contract(case: dict[str, Any]):
    contract = _contract()
    facts = deepcopy(contract["hardware"])
    for path, value in case["overrides"].items():
        _set_path(facts, path, value)

    result = hardware.evaluate_fit(
        facts,
        contract["variant"]["id"],
        catalog=load_catalog(CATALOG_PATH),
    )

    assert result["verdict"] == case["verdict"]
    assert result["selected_variant_id"] == case["selected_variant_id"]
    assert [reason["code"] for reason in result["reasons"]] == case["reason_codes"]
    assert result["metrics"]["vram_total_mib"] is None
    assert result["metrics"]["unified_memory_total_mib"] == facts[
        "unified_memory_total_mib"
    ]


def test_literal_runtime_seam_contract_is_pinned():
    seam = _contract()["runtime_contract"]

    assert seam == {
        "contract": "kiyora-comfy-runtime-plan-v1",
        "runtime_id": "macos-arm64-mps",
        "states": ["provisionable", "verified_mps", "blocked"],
    }


def test_catalog_reuses_the_exact_cuda_checkpoint_for_mps():
    contract = _contract()["variant"]
    catalog = load_catalog(CATALOG_PATH)
    _, cuda = catalog.variant("starter-image-sdxl-4step")
    _, mac = catalog.variant(contract["id"])

    assert mac.default is False
    assert cuda.default is True
    assert cuda.requirements.backends == ("cuda",)
    assert cuda.profiles == ()
    assert mac.repository == cuda.repository == contract["repository"]
    assert mac.revision == cuda.revision == contract["revision"]
    assert mac.artifacts[0].source == cuda.artifacts[0].source == contract["source"]
    assert (
        mac.artifacts[0].destination
        == cuda.artifacts[0].destination
        == contract["destination"]
    )
    assert mac.artifacts[0].sha256 == cuda.artifacts[0].sha256 == contract["sha256"]
    assert mac.requirements.backends == tuple(contract["backends"])
    assert mac.requirements.os == tuple(contract["os"])
    assert mac.requirements.architectures == tuple(contract["architectures"])
    assert mac.requirements.os_min_version == contract["os_min_version"]
    assert (
        mac.requirements.unified_memory_recommended_mib
        == contract["unified_memory_recommended_mib"]
    )
    assert mac.requirements.unified_memory_min_mib is None
    assert mac.requirements.vram_min_mib is None
    assert mac.requirements.vram_recommended_mib is None
    assert mac.profiles == (contract["profile"],)


def test_profile_catalog_loader_destination_and_preview_agree(tmp_path, monkeypatch):
    contract = _contract()
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    registry = _registry_with_models(tmp_path)
    profile_id = contract["profile"]["id"]
    profile = registry.profiles[profile_id]
    _, variant = load_catalog(CATALOG_PATH).variant(contract["variant"]["id"])
    destination = variant.artifacts[0].destination

    assert profile.enabled is False
    assert profile.missing_models() == []
    assert profile.requires_models == contract["profile"]["requires_models"]
    assert destination == profile.requires_models[0]
    assert profile.workflow["4"]["inputs"]["ckpt_name"] == destination.rsplit("/", 1)[1]
    assert profile.public()["supports_loras"] is contract["profile"]["supports_loras"]
    assert profile.defaults == contract["profile"]["defaults"]
    assert profile_id not in {item["id"] for item in registry.public_list(mode="local")}
    assert {
        node["class_type"]
        for node in profile.workflow.values()
    } == set(contract["profile"]["stock_nodes"])
    assert all("lora" not in node["class_type"].lower() for node in profile.workflow.values())

    preview = contract["preview"]
    workflow, values = build_workflow(
        profile,
        preview["job_id"],
        preview["prompt"],
        preview["negative"],
        preview["params"],
        None,
    )
    assert workflow == preview["workflow"]
    assert values == preview["values"]
    with pytest.raises(WorkflowError, match="disabled"):
        registry.get(profile_id)


def test_profile_reports_missing_model_without_claiming_readiness(tmp_path, monkeypatch):
    contract = _contract()
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    registry = ProfileRegistry()
    registry.reload()
    profile = registry.profiles[contract["profile"]["id"]]

    assert profile.missing_models() == contract["profile"]["requires_models"]
    assert profile.available() is False
    assert contract["profile"]["enabled"] is False


def test_profile_rejects_geometry_outside_native_draft(tmp_path, monkeypatch):
    contract = _contract()
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    registry = _registry_with_models(tmp_path)
    profile = registry.profiles[contract["profile"]["id"]]

    with pytest.raises(WorkflowError, match="width must be <= 768"):
        build_workflow(profile, "bad", "x", "", {"width": 776}, None)
    with pytest.raises(WorkflowError, match="steps must be <= 4"):
        build_workflow(profile, "bad", "x", "", {"steps": 5}, None)


def test_hardware_probe_adds_only_an_unverified_mps_seam(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(hardware.platform, "mac_ver", lambda: ("14.0", ("", "", ""), "arm64"))
    monkeypatch.setattr(hardware, "_memory_probe", lambda: {
        "total_mb": 32768,
        "available_mb": 24576,
    })
    monkeypatch.setattr(hardware, "_cuda_runtime", lambda: {
        "state": "missing",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_rocm_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_vulkan_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_path_facts", lambda path: {
        "destination_free_bytes": 40_000_000_000,
        "destination_writable": True,
    })

    facts = hardware.probe_hardware(
        models_root=tmp_path / "models",
        staging_root=tmp_path / "staging",
    )

    assert facts["os_version"] == "14.0"
    assert facts["unified_memory_total_mib"] == 32768
    assert facts["unified_memory_available_mib"] == 24576
    assert facts["runtime"]["mps"] == {
        "runtime_id": "macos-arm64-mps",
        "state": "unknown",
        "version": None,
        "device": None,
        "endpoint": {"ready": False},
        "completion_ready": False,
        "profile_ready": False,
    }
    assert facts["runtime"]["cuda"]["state"] == "missing"


def test_macos_memory_probe_dispatches_sysctl_and_preserves_unknown_available(
    monkeypatch,
):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.shutil, "which", lambda command: "/usr/sbin/sysctl")
    calls = []

    class Result:
        returncode = 0
        stdout = str(32 * 1024 * 1024 * 1024)
        stderr = ""

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return Result()

    monkeypatch.setattr(hardware.subprocess, "run", run)

    assert hardware._memory_probe() == {
        "total_mb": 32768,
        "available_mb": None,
    }
    assert calls == [(
        ["sysctl", "-n", "hw.memsize"],
        {"capture_output": True, "text": True, "timeout": 3},
    )]


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, "68719476736"),
        (0, ""),
        (0, "not-a-number"),
        (0, "0"),
        (0, "-1"),
    ],
)
def test_macos_memory_probe_rejects_unusable_sysctl_output(
    monkeypatch,
    returncode,
    stdout,
):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.shutil, "which", lambda command: "/usr/sbin/sysctl")

    class Result:
        pass

    result = Result()
    result.returncode = returncode
    result.stdout = stdout
    monkeypatch.setattr(hardware.subprocess, "run", lambda *args, **kwargs: result)

    assert hardware._memory_probe() == {
        "total_mb": None,
        "available_mb": None,
    }


def test_macos_memory_probe_treats_command_error_as_unknown(monkeypatch):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.shutil, "which", lambda command: "/usr/sbin/sysctl")

    def fail(*args, **kwargs):
        raise OSError("sysctl failed")

    monkeypatch.setattr(hardware.subprocess, "run", fail)

    assert hardware._memory_probe() == {
        "total_mb": None,
        "available_mb": None,
    }


def test_native_sysctl_dispatch_drives_32_gib_fit_threshold(monkeypatch):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.shutil, "which", lambda command: "/usr/sbin/sysctl")

    class Result:
        returncode = 0
        stdout = str(32 * 1024 * 1024 * 1024)
        stderr = ""

    monkeypatch.setattr(hardware.subprocess, "run", lambda *args, **kwargs: Result())
    sampled = hardware._memory_probe()
    facts = deepcopy(_contract()["hardware"])
    facts["ram_total_mib"] = sampled["total_mb"]
    facts["unified_memory_total_mib"] = sampled["total_mb"]

    result = hardware.evaluate_fit(
        facts,
        _contract()["variant"]["id"],
        catalog=load_catalog(CATALOG_PATH),
    )

    assert result["verdict"] == "recommended"
    assert result["metrics"]["unified_memory_total_mib"] == 32768


class _StagedRuntime:
    def __init__(self, root: Path) -> None:
        self.models_root = root / "models"
        self.data_dir = root / "data"
        self.managed_root = self.data_dir / "comfyui"
        self.authorized_adopted_roots = ()


@pytest.mark.asyncio
async def test_staged_mac_variant_cannot_be_selected_or_installed(
    tmp_path,
    monkeypatch,
):
    contract = _contract()
    facts = deepcopy(contract["hardware"])
    facts["runtime"]["mps"]["profile_ready"] = False
    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(CATALOG_PATH),
        runtime_manager=_StagedRuntime(tmp_path),
    )
    detection = RuntimeDetection(
        kind="managed",
        reachable=False,
        installed=True,
        url="http://127.0.0.1:8188",
        managed_root=str(tmp_path / "data" / "comfyui"),
        comfy_revision="d01a94788a03b30ee1772a764e438686dcdc0408",
        custom_nodes=(),
        model_folders={},
        filesystem_authority="verified_local",
    )

    async def renderer_inputs():
        return SetupInputs(
            hardware=facts,
            detection=detection,
            managed_process_owned=False,
            runtime_preflight={
                "ok": True,
                "available_bytes": 40_000_000_000,
                "required_bytes": 0,
                "reasons": [],
            },
        )

    monkeypatch.setattr(coordinator, "renderer_inputs", renderer_inputs)
    monkeypatch.setattr(
        coordinator,
        "_hardware_for_variant",
        lambda variant, base: base,
    )

    plan = await coordinator.plan()
    mac = next(
        item
        for item in plan["variants"]
        if item["variant_id"] == contract["variant"]["id"]
    )
    assert mac["verdict"] == "unsupported"
    assert mac["selectable"] is False
    assert mac["requires_override"] is False
    assert mac["fit"]["selected_variant_id"] is None
    assert [reason["code"] for reason in mac["fit"]["reasons"]] == [
        "profile_gate_pending",
    ]

    with pytest.raises(SetupModelError, match="cannot be installed") as preview_exc:
        await coordinator.preview(
            variant_ids=[contract["variant"]["id"]],
            override_exceeds_specs=True,
        )
    assert preview_exc.value.code == "MODEL_BLOCKED"

    with pytest.raises(SetupModelError, match="confirmed setup flow") as install_exc:
        await coordinator.operation(
            "install",
            "starter-image-sdxl",
            contract["variant"]["id"],
            override_exceeds_specs=True,
        )
    assert install_exc.value.code == "RENDERER_NOT_READY"


def test_catalog_rejects_bad_mac_capacity_metadata(tmp_path):
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    mac = next(
        variant
        for variant in payload["bundles"][0]["variants"]
        if variant["id"] == "starter-image-sdxl-4step-mac"
    )
    mac["requirements"]["os_min_version"] = "monterey"
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(CatalogError, match="dotted numeric version"):
        load_catalog(path)
