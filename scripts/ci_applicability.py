"""Decide which optional CI suites apply to a change.

Reads NUL-separated changed paths on stdin (`git diff --name-only -z`) and prints
`key=value` lines for $GITHUB_OUTPUT. Validate always runs; this gates Extended,
the slower launcher/setup/runtime suites (`pytest -m "not critical"`).

Extended is the default. Those suites read config, the model catalog, templates,
workflows, docs and packaged assets, so only paths on the short fast-only lists
below skip them. `tests/test_ci_applicability.py` checks that no fast-only app
module is imported directly by an extended suite.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FAST_ONLY_FILES = frozenset({
    "README.md", "CONTRIBUTING.md", "AGENTS.md", "BRANDS.md", "LICENSE", "NOTICE",
    "tests/fake_kiyora.py",
})
# Served frontend assets: the critical frontend contract tests cover them.
FAST_ONLY_PREFIXES = ("static/",)
# App modules only the critical tier tests directly.
FAST_ONLY_MODULES = frozenset({
    "actions", "agent_tools", "comfy", "editor_contract", "editor_inpaint", "mcp_server",
    "media", "naming", "output_capabilities", "paid", "presets", "recipes", "region_edit",
    "schemas", "studio_transfer", "webhooks", "workflow_import",
})


def _critical_modules() -> frozenset[str]:
    spec = importlib.util.spec_from_file_location(
        "critical_modules", ROOT / "tests" / "critical_modules.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CRITICAL_MODULES


def _needs_extended(path: str, critical: frozenset[str]) -> bool:
    if path in FAST_ONLY_FILES or path.startswith(FAST_ONLY_PREFIXES):
        return False
    parts = Path(path).parts
    stem = Path(path).stem
    if len(parts) == 2 and parts[0] == "app":
        return stem not in FAST_ONLY_MODULES
    if len(parts) == 2 and parts[0] == "tests" and stem.startswith("test_"):
        # A changed test the critical tier does not run would otherwise run nowhere.
        return stem not in critical
    return True


def extended_applies(paths: list[str], critical: frozenset[str]) -> bool:
    return any(_needs_extended(path, critical) for path in paths)


def main() -> None:
    paths = [p for p in sys.stdin.buffer.read().decode().split("\0") if p]
    print(f"extended={str(extended_applies(paths, _critical_modules())).lower()}")


if __name__ == "__main__":
    main()
