"""Decide which optional CI suites apply to a change.

Reads NUL-separated changed paths on stdin (`git diff --name-only -z`) and prints
`key=value` lines for $GITHUB_OUTPUT. Validate always runs; this gates Extended,
the slower launcher/setup/runtime suites (`pytest -m "not critical"`).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# What the extended suites read: launchers, install and packaging inputs, the
# runtime/setup modules they exercise, and bundled workflows and assets.
EXTENDED_PREFIXES = (
    "deploy/",
    ".opencode/",
    "workflows/",
    "loras/",
    "models/",
    "tests/fixtures/",
)
EXTENDED_FILES = frozenset({
    "install.sh",
    "run.sh",
    "pyproject.toml",
    "requirements-dev.lock",
    ".github/workflows/ci.yml",
    "scripts/ci_applicability.py",
    "tests/conftest.py",
    "tests/critical_modules.py",
})
EXTENDED_MODULES = frozenset({
    "cli", "kira_cli", "lumi_cli", "lora_cli", "stack", "processes", "migration",
    "overlays", "model_setup", "llm_runtime", "comfy_runtime", "release_preflight",
    "assistant_providers", "hardware",
})


def _critical_modules() -> frozenset[str]:
    spec = importlib.util.spec_from_file_location(
        "critical_modules", ROOT / "tests" / "critical_modules.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CRITICAL_MODULES


def extended_applies(paths: list[str], critical: frozenset[str]) -> bool:
    for path in paths:
        if path in EXTENDED_FILES or path.startswith(EXTENDED_PREFIXES):
            return True
        parts = Path(path).parts
        if len(parts) == 2 and parts[0] == "app" and Path(path).stem in EXTENDED_MODULES:
            return True
        # A changed test the critical tier does not run would otherwise run nowhere.
        if (
            len(parts) == 2
            and parts[0] == "tests"
            and Path(path).name.startswith("test_")
            and Path(path).stem not in critical
        ):
            return True
    return False


def main() -> None:
    paths = [p for p in sys.stdin.buffer.read().decode().split("\0") if p]
    print(f"extended={str(extended_applies(paths, _critical_modules())).lower()}")


if __name__ == "__main__":
    main()
