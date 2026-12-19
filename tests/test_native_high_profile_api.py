from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "native_high_profile_api_contract.json"
)
SUPPORTED = {"sdxl_fast", "flux3_klein", "sdxl_photo"}


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _subset(actual, expected):
    if isinstance(expected, dict):
        for key, value in expected.items():
            assert key in actual
            _subset(actual[key], value)
        return
    assert actual == expected


def test_profiles_expose_literal_native_high_contract(temp_db_for_api, monkeypatch):
    import app.main as main

    main.registry.reload()
    with TestClient(main.app) as client:
        for profile_id in SUPPORTED:
            monkeypatch.setattr(
                main.registry.profiles[profile_id],
                "missing_models",
                lambda: [],
            )
        response = client.get("/api/profiles?mode=local")

    assert response.status_code == 200
    profiles = {item["id"]: item for item in response.json()["profiles"]}
    fixture_profiles = _fixture()["profiles"]
    for profile_id, expected in fixture_profiles.items():
        if "output_capabilities" not in expected:
            continue
        if expected["output_capabilities"] is None:
            assert "output_capabilities" not in profiles[profile_id]
        else:
            _subset(profiles[profile_id], expected)
    assert all(
        "output_capabilities" not in item
        for profile_id, item in profiles.items()
        if profile_id not in SUPPORTED
    )


def test_profiles_reload_has_identical_high_metadata(temp_db_for_api, monkeypatch):
    import app.main as main

    main.registry.reload()
    with TestClient(main.app) as client:
        for profile_id in SUPPORTED:
            monkeypatch.setattr(
                main.registry.profiles[profile_id],
                "missing_models",
                lambda: [],
            )
        listed = client.get("/api/profiles?mode=local").json()["profiles"]
        monkeypatch.setattr(
            main.registry,
            "reload",
            lambda: main.registry.profiles,
        )
        reloaded = client.post(
            "/api/profiles/reload?mode=local"
        ).json()["profiles"]

    left = {
        item["id"]: item.get("output_capabilities")
        for item in listed
        if item["id"] in SUPPORTED
    }
    right = {
        item["id"]: item.get("output_capabilities")
        for item in reloaded
        if item["id"] in SUPPORTED
    }
    assert right == left


def test_profile_scope_rating_filter_and_unavailability_are_preserved(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    main.registry.reload()
    with TestClient(main.app) as client:
        for profile_id in SUPPORTED:
            monkeypatch.setattr(
                main.registry.profiles[profile_id],
                "missing_models",
                lambda: ["missing/model.safetensors"],
            )
        local = {
            item["id"]: item
            for item in client.get("/api/profiles?mode=local").json()["profiles"]
        }
        paid = {
            item["id"]: item
            for item in client.get("/api/profiles?mode=paid").json()["profiles"]
        }

    for profile_id in SUPPORTED:
        metadata = local[profile_id]["output_capabilities"]["native_high"]
        assert metadata["supported"] is True
        assert metadata["declared_model_availability"] is False
        assert metadata["gpu_fit_status"] == "unverified"
    assert SUPPORTED.isdisjoint(paid)
    assert all("output_capabilities" not in item for item in paid.values())

    db.set_setting("rated_overlay_consent", "0")
    with TestClient(main.app) as client:
        public = {
            item["id"] for item in client.get("/api/profiles?mode=local").json()[
                "profiles"
            ]
        }
    assert public >= SUPPORTED


def test_malformed_native_high_profile_fails_closed_without_hiding_listing(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    main.registry.reload()
    events = []
    monkeypatch.setattr(main, "event", lambda name, **fields: events.append((name, fields)))

    with TestClient(main.app) as client:
        original = main.registry.profiles["sdxl_fast"]
        broken = replace(
            original,
            params={
                key: value
                for key, value in original.params.items()
                if key != "steps"
            },
        )
        monkeypatch.setitem(main.registry.profiles, broken.id, broken)
        response = client.get("/api/profiles?mode=local")

    assert response.status_code == 200
    profiles = {item["id"]: item for item in response.json()["profiles"]}
    metadata = profiles["sdxl_fast"]["output_capabilities"]["native_high"]
    assert metadata["supported"] is False
    assert metadata["error"]["code"] == "NATIVE_HIGH_METADATA_INVALID"
    assert metadata["gpu_fit_status"] == "unverified"
    assert "flux3_klein" in profiles
    assert "sdxl_photo" in profiles
    assert "sdxl_edit" in profiles
    assert any(
        name == "profile_capability_metadata_invalid"
        and fields["profile"] == "sdxl_fast"
        for name, fields in events
    )


def test_native_high_metadata_does_not_add_job_controls(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    main.registry.reload()
    with TestClient(main.app) as client:
        for profile_id in SUPPORTED:
            monkeypatch.setattr(
                main.registry.profiles[profile_id],
                "missing_models",
                lambda: [],
            )
        profile = next(
            item
            for item in client.get("/api/profiles?mode=local").json()["profiles"]
            if item["id"] == "sdxl_fast"
        )

    assert profile["defaults"] == main.registry.profiles["sdxl_fast"].defaults
    assert profile["presets"] == main.registry.profiles["sdxl_fast"].public()["presets"]
    assert "output_capabilities" in profile
    assert "enabled" not in profile["output_capabilities"]["native_high"]


def test_empty_step_targets_fail_closed_at_route(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    with TestClient(main.app) as client:
        original = main.registry.profiles["sdxl_fast"]
        broken = replace(original, params={**original.params, "steps": []})
        monkeypatch.setitem(main.registry.profiles, broken.id, broken)
        response = client.get("/api/profiles?mode=local")

    profiles = {item["id"]: item for item in response.json()["profiles"]}
    metadata = profiles["sdxl_fast"]["output_capabilities"]["native_high"]
    assert metadata["supported"] is False
    assert metadata["error"]["code"] == "NATIVE_HIGH_METADATA_INVALID"
    assert "steps" in metadata["error"]["message"]
    assert "flux3_klein" in profiles


def test_mismatched_geometry_wiring_is_not_published(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    with TestClient(main.app) as client:
        original = main.registry.profiles["sdxl_fast"]
        params = dict(original.params)
        params["width"] = []
        broken = replace(original, params=params)
        monkeypatch.setitem(main.registry.profiles, broken.id, broken)
        response = client.get("/api/profiles?mode=local")

    profiles = {item["id"]: item for item in response.json()["profiles"]}
    metadata = profiles["sdxl_fast"]["output_capabilities"]["native_high"]
    assert metadata["supported"] is False
    assert metadata["error"]["code"] == "NATIVE_HIGH_METADATA_INVALID"
    assert "width" in metadata["error"]["message"]
    assert "sdxl_photo" in profiles


def test_nonempty_wrong_latent_socket_fails_closed_at_route(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    with TestClient(main.app) as client:
        original = main.registry.profiles["sdxl_fast"]
        broken = replace(
            original,
            params={
                **original.params,
                "width": {"node": "5", "input": "batch_size"},
            },
        )
        monkeypatch.setitem(main.registry.profiles, broken.id, broken)
        response = client.get("/api/profiles?mode=local")

    profiles = {item["id"]: item for item in response.json()["profiles"]}
    metadata = profiles["sdxl_fast"]["output_capabilities"]["native_high"]
    assert metadata["supported"] is False
    assert metadata["error"]["code"] == "NATIVE_HIGH_METADATA_INVALID"
    assert "incorrect reviewed width mapping" in metadata["error"]["message"]
    assert "flux3_klein" in profiles
    assert "sdxl_photo" in profiles


def test_same_id_paid_overlay_is_listed_without_high_metadata(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    with TestClient(main.app) as client:
        core = main.registry.profiles["sdxl_fast"]
        overlay = replace(
            core,
            origin="overlay",
            modes=["paid"],
        )
        monkeypatch.setitem(main.registry.profiles, overlay.id, overlay)
        response = client.get("/api/profiles?mode=paid")

    assert response.status_code == 200
    profile = next(
        item for item in response.json()["profiles"]
        if item["id"] == "sdxl_fast"
    )
    assert "output_capabilities" not in profile
