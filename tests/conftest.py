from __future__ import annotations

import json

import pytest

from app import config, db

# The critical tier is what CI's Validate job runs: fast, in-process tests for
# the paths a break would hurt most (jobs, API, Studio, workflows, downloads,
# assistant tools). Subprocess-heavy launcher, setup and packaging suites stay in
# the full run. Keep this tier under ~30 s.
CRITICAL_MODULES = frozenset({
    "test_api", "test_assistant_provider_selection", "test_assistant_provider_wiring",
    "test_assistant_providers", "test_backends", "test_chat_actions", "test_chat_phase1",
    "test_chat_phase3", "test_comfy_runtime", "test_config_t003", "test_db",
    "test_editor_contract", "test_editor_inpaint", "test_gallery", "test_hardware",
    "test_job_actions", "test_job_inputs", "test_job_runtime", "test_loras",
    "test_mcp_server", "test_model_catalog", "test_model_downloads", "test_naming",
    "test_output_capabilities", "test_paid", "test_presets", "test_rating_policy",
    "test_recipes", "test_sandbox", "test_scheduler", "test_studio",
    "test_t004_frontend", "test_t006_studio_frontend", "test_t018_frontend",
    "test_t018_runtime_import_api", "test_t021_theme_frontend",
    "test_t024_gallery_frontend", "test_t025_inpaint_frontend", "test_webhooks",
    "test_workflow_import", "test_workflows",
})


def pytest_collection_modifyitems(items):
    for item in items:
        if item.module.__name__.rsplit(".", 1)[-1] in CRITICAL_MODULES:
            item.add_marker(pytest.mark.critical)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    return db


@pytest.fixture()
def temp_db_for_api(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setattr(config, "INPUT_DIR", tmp_path / "inputs")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "TITLE_LLM", False)
    # Keep the suite hermetic: the developer's own backends.json (a real pod or
    # the local Paid stand-in) must not change which scopes exist in tests.
    backends_file = tmp_path / "backends.json"
    backends_file.write_text(
        json.dumps({
            "default": "local",
            "backends": [{
                "id": "local", "kind": "local",
                "url": "http://127.0.0.1:8188", "check_models": False,
            }],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "BACKENDS_FILE", backends_file)
    (tmp_path / "inputs").mkdir()
    (tmp_path / "outputs").mkdir()
    (tmp_path / "logs").mkdir()
    db.init_db()
    return db
