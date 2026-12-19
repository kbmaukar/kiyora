"""Decide whether the Operations suite applies to a change.

Reads NUL-separated changed paths on stdin (`git diff --name-only -z`) and prints
`key=value` lines for $GITHUB_OUTPUT. Validate always runs. Operations is the slower
suite for what it takes to install, launch and package Kiyora: launcher scripts, setup
and model handling, the installed wheel, overlays and runtime supervision
(`pytest -m "not critical"`).

A change triggers Operations through a named area below, so the CI log says why. A
path no area names still triggers it: Operations is the default, and only the short
fast-only lists skip it. Keep those short; this is not a dependency graph.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Area -> path prefixes or exact files. The first matching area is the reason reported.
AREAS: dict[str, tuple[str, ...]] = {
    "installer and launcher": ("deploy/", "install.sh", "run.sh"),
    "packaging (inputs of the wheel and its lock files)": (
        "pyproject.toml", "requirements-dev.lock", "requirements-mcp.lock",
        "static/app.js", "templates/index.html",  # the installed-wheel smoke serves these
        "workflows/", "studio/", ".opencode/", "loras/", "models/",
    ),
    "docs the suites read": ("docs/",),
    "CI and test plumbing": (
        ".github/", "scripts/", "tests/conftest.py", "tests/critical_modules.py",
        "tests/fixtures/",
    ),
}
RUNTIME_AREA = "app runtime and setup modules"
UNLISTED_AREA = "unlisted path (Operations is the default)"

FAST_ONLY_FILES = frozenset({
    "README.md", "CONTRIBUTING.md", "AGENTS.md", "BRANDS.md", "LICENSE", "NOTICE",
    "tests/fake_kiyora.py",
})
# The rest of the frontend is checked in Validate (syntax, harness, markup tests).
FAST_ONLY_PREFIXES = ("static/", "templates/")
# Leaf app modules the critical tests cover directly. Anything else may be read by an
# Operations suite, including docs/.
FAST_ONLY_MODULES = frozenset({
    "actions", "agent_tools", "mcp_server", "recipes", "studio_transfer", "webhooks",
})


def _critical_modules() -> frozenset[str]:
    spec = importlib.util.spec_from_file_location(
        "critical_modules", ROOT / "tests" / "critical_modules.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CRITICAL_MODULES


def reason_for(path: str, critical: frozenset[str]) -> str | None:
    """The area that makes `path` trigger Operations, or None when it does not."""
    if path in FAST_ONLY_FILES:
        return None
    parts = Path(path).parts
    stem = Path(path).stem
    if len(parts) == 2 and parts[0] == "app":
        return None if stem in FAST_ONLY_MODULES else RUNTIME_AREA
    if len(parts) == 2 and parts[0] == "tests" and stem.startswith("test_"):
        # A changed test the critical tier does not run would otherwise run nowhere.
        return None if stem in critical else "tests only Operations runs"
    for area, prefixes in AREAS.items():
        if path.startswith(prefixes):
            return area
    if path.startswith(FAST_ONLY_PREFIXES):
        return None
    return UNLISTED_AREA


def operations_reason(paths: list[str], critical: frozenset[str]) -> str | None:
    for path in paths:
        area = reason_for(path, critical)
        if area:
            return f"{area}: {path}"
    return None


def operations_applies(paths: list[str], critical: frozenset[str]) -> bool:
    return operations_reason(paths, critical) is not None


def read_paths(raw: bytes) -> tuple[list[str], str | None]:
    """Decode NUL-separated names. A name that is not UTF-8 cannot be matched against the
    areas, so it is reported and selects Operations instead of crashing the classifier."""
    paths: list[str] = []
    unreadable: str | None = None
    for chunk in raw.split(b"\0"):
        if not chunk:
            continue
        try:
            paths.append(chunk.decode())
        except UnicodeDecodeError:
            unreadable = unreadable or chunk.decode(errors="backslashreplace")
    return paths, unreadable


def main() -> None:
    paths, unreadable = read_paths(sys.stdin.buffer.read())
    reason = operations_reason(paths, _critical_modules())
    if unreadable:
        reason = f"path name is not UTF-8: {unreadable}"
    print(f"operations={str(reason is not None).lower()}")
    print(f"operations_reason={reason or 'only Validate-covered paths changed'}")


if __name__ == "__main__":
    main()
