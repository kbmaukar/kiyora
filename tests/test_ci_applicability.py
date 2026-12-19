from __future__ import annotations

import importlib.util

from app import config

_spec = importlib.util.spec_from_file_location(
    "ci_applicability", config.BASE_DIR / "scripts" / "ci_applicability.py"
)
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)

CRITICAL = frozenset({"test_api"})


def test_core_changes_stay_on_validate():
    assert not ci.extended_applies(["app/jobs.py", "static/app.js", "tests/test_api.py"], CRITICAL)


def test_setup_runtime_and_packaging_paths_select_extended():
    for path in ("deploy/kiyora-wsl", "app/model_setup.py", "pyproject.toml", "workflows/x/a.json"):
        assert ci.extended_applies([path], CRITICAL)


def test_changed_test_outside_the_critical_tier_selects_extended():
    assert ci.extended_applies(["tests/test_kira_cli.py"], CRITICAL)
