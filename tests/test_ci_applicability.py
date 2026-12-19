from __future__ import annotations

import ast
import importlib.util

import pytest

from app import config

_spec = importlib.util.spec_from_file_location(
    "ci_applicability", config.BASE_DIR / "scripts" / "ci_applicability.py"
)
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)

CRITICAL = frozenset({"test_api"})


@pytest.mark.parametrize("path", [
    "app/config.py",
    "app/model_catalog.py",
    "app/model_downloads.py",
    "app/model_setup.py",
    "app/a_new_module.py",
    "studio/templates/series.json",
    "workflows/x/workflow.json",
    "templates/index.html",
    "docs/v1-qualification.md",
    "deploy/kiyora-wsl",
    "pyproject.toml",
    "scripts/ci_applicability.py",
    "tests/conftest.py",
    "tests/test_kira_cli.py",
])
def test_runtime_and_packaged_inputs_select_extended(path):
    assert ci.extended_applies([path], CRITICAL)


@pytest.mark.parametrize("path", [
    "app/agent_tools.py",
    "app/studio_transfer.py",
    "static/studio.js",
    "README.md",
    "tests/test_api.py",
    "tests/fake_kiyora.py",
])
def test_known_fast_only_changes_stay_on_validate(path):
    assert not ci.extended_applies([path], CRITICAL)


def test_one_extended_path_among_fast_ones_selects_extended():
    assert ci.extended_applies(["static/app.js", "app/config.py"], CRITICAL)


def test_fast_only_modules_are_not_imported_by_extended_suites():
    critical = ci._critical_modules()
    for path in (config.BASE_DIR / "tests").glob("test_*.py"):
        if path.stem in critical:
            continue
        imported: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "app":
                    imported.update(alias.name for alias in node.names)
                elif node.module.startswith("app."):
                    imported.add(node.module.split(".")[1])
            elif isinstance(node, ast.Import):
                imported.update(
                    alias.name.split(".")[1] for alias in node.names if alias.name.startswith("app.")
                )
        assert not imported & ci.FAST_ONLY_MODULES, path.name
