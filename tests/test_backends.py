from __future__ import annotations

import json

import pytest

from app import config
from app.backends import BackendRegistry


def _write(tmp_path, monkeypatch, payload):
    path = tmp_path / "backends.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(config, "BACKENDS_FILE", path)
    return path


def test_defaults_to_single_local_backend(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BACKENDS_FILE", tmp_path / "missing.json")
    reg = BackendRegistry()
    reg.load()
    assert list(reg.backends) == ["local"]
    assert reg.default().is_local
    assert reg.default().url == config.COMFY_URL


def test_loads_remote_backend_and_token_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_HF_TOKEN", "hf_abc123")
    _write(tmp_path, monkeypatch, {
        "default": "remote",
        "backends": [
            {"id": "local", "label": "Local", "kind": "local",
             "url": "http://127.0.0.1:8188", "check_models": True},
            {"id": "remote", "label": "HF", "kind": "remote",
             "url": "https://x.endpoints.huggingface.cloud/",
             "token_env": "TEST_HF_TOKEN", "check_models": False},
        ],
    })
    reg = BackendRegistry()
    reg.load()
    remote = reg.resolve("remote")
    assert remote.token == "hf_abc123"
    assert remote.url == "https://x.endpoints.huggingface.cloud"  # trailing slash trimmed
    assert remote.check_models is False
    assert remote.public()["has_token"] is True
    # secrets must never leak through the public payload
    assert "hf_abc123" not in json.dumps(remote.public())
    assert reg.default().id == "remote"


def test_invalid_entries_are_skipped(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, {
        "backends": [
            {"id": "good", "url": "http://127.0.0.1:8188"},
            {"id": "no-url"},
            {"url": "http://missing-id"},
        ],
    })
    reg = BackendRegistry()
    reg.load()
    assert "good" in reg.backends
    assert len(reg.backends) == 1


def test_unknown_backend_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BACKENDS_FILE", tmp_path / "missing.json")
    reg = BackendRegistry()
    reg.load()
    with pytest.raises(KeyError):
        reg.resolve("nope")


def test_disabled_backend_cannot_resolve(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, {
        "backends": [
            {"id": "off", "url": "http://127.0.0.1:8188", "enabled": False},
        ],
    })
    reg = BackendRegistry()
    reg.load()
    assert reg.public_list() == []
    with pytest.raises(KeyError):
        reg.resolve("off")


def test_paid_backend_metadata(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, {
        "backends": [
            {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
            {
                "id": "paid", "label": "Rented GPU", "kind": "remote",
                "url": "https://gpu.example", "token_env": "TEST_PAID_TOKEN",
                "check_models": False, "tier": "paid",
                "estimate_usd": 0.4, "hourly_usd": 0.27, "max_usd": 1.0,
                "nsfw_allowed": True,
            },
        ],
    })
    reg = BackendRegistry()
    reg.load()
    backend = reg.resolve("paid")
    assert backend.is_paid is True
    assert backend.estimate_usd == 0.4
    assert backend.hourly_usd == 0.27
    assert backend.nsfw_allowed is True
    assert backend.public()["tier"] == "paid"
    assert backend.public()["nsfw_allowed"] is True
    assert reg.resolve("local").is_paid is False


def test_legacy_premium_tier_maps_to_paid(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, {
        "backends": [
            {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
            {"id": "rented", "kind": "remote", "url": "https://gpu.example",
             "tier": "premium"},
        ],
    })
    reg = BackendRegistry()
    reg.load()
    rented = reg.resolve("rented")
    assert rented.is_paid is True
    assert rented.tier == "paid"
