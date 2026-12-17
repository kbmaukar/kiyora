from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import types
from pathlib import Path

from PIL import Image


def _literal_block(runbook: str, marker: str, language: str) -> str:
    pattern = (
        re.escape(f"<!-- literal-snippet: {marker} -->")
        + rf"\s*```{language}\n(.*?)```"
    )
    matches = re.findall(pattern, runbook, re.DOTALL)
    assert len(matches) == 1, (marker, len(matches))
    return matches[0]


def _python_heredoc(block: str, index: int = 0) -> str:
    matches = re.findall(r"<<'PY'\n(.*?)\nPY", block, re.DOTALL)
    assert len(matches) > index, len(matches)
    return matches[index]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_preflight(root: Path) -> types.ModuleType:
    module_path = root / "app" / "release_preflight.py"
    if not module_path.is_file():
        raise AssertionError("release_preflight is absent from the supplied candidate")
    spec = importlib.util.spec_from_file_location(
        "qualification_release_preflight",
        module_path,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("could not load release_preflight")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def _run_literal_bash(
    script: str,
    *,
    environment: dict[str, str],
    expect: int = 0,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["bash"],
        input=script,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expect, (
        result.returncode,
        result.stdout,
        result.stderr,
    )
    return result


def _prepend_function(
    script: str,
    name: str,
    body: str,
) -> str:
    return f"{name}() {{\n{body}\n}}\n" + script


def _run_literal_python(
    script: str,
    arguments: list[str],
    *,
    expect: int = 0,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-", *arguments],
        input=script,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expect, (
        result.returncode,
        result.stdout,
        result.stderr,
    )
    return result


def _run_contrast_literal(script: str, state: str, hidden: bool = False):
    selectors = {
        "create": ["#btn-generate"],
        "models": ["#btn-review-model-setup"],
        "workflow-import": [
            "#workflow-import-backend",
            "#btn-review-workflow-import",
        ],
        "recovery": [
            "#btn-retry-runtime-recovery",
            "#job-recovery-text",
            "#progress-label",
        ],
    }[state]
    element_lines = []
    for index, selector in enumerate(selectors):
        display = "none" if hidden and index == 0 else "block"
        element_lines.append(
            "makeElement("
            + repr(selector)
            + f", {index * 20}, 20, {100}, {24}, {display!r})"
        )
    prelude = """
const elements = new Map();
const makeStyle = (display) => ({
  display, visibility: "visible", opacity: "1",
  color: "rgb(0, 0, 0)", borderTopColor: "rgb(0, 0, 0)",
});
const root = {hidden: false, parentElement: null};
root.style = makeStyle("block");
root.getBoundingClientRect = () => ({
  left: 0, top: 0, width: 1024, height: 768,
  right: 1024, bottom: 768,
});
const makeElement = (selector, left, top, width, height, display) => {
  const element = {
    selector,
    style: makeStyle(display),
    hidden: false,
    parentElement: root,
    getBoundingClientRect() {
      return {
        left, top, width, height,
        right: left + width, bottom: top + height,
      };
    },
  };
  elements.set(selector, element);
  return element;
};
""" + "\n".join(element_lines) + """
globalThis.innerWidth = 1024;
globalThis.innerHeight = 768;
globalThis.devicePixelRatio = 1;
globalThis.document = {
  documentElement: { dataset: { qualContrastState: STATE } },
  querySelector(selector) { return elements.get(selector) || null; },
};
globalThis.getComputedStyle = (node) => node.style;
globalThis.copy = (value) => process.stdout.write(value);
globalThis.console.table = () => {};
"""
    wrapper = prelude.replace("STATE", json.dumps(state)) + "\n" + script
    return subprocess.run(
        ["node"],
        input=wrapper,
        check=False,
        capture_output=True,
        text=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--preflight-root",
        type=Path,
        required=True,
        help="Exact clean candidate containing app/release_preflight.py",
    )
    parser.add_argument(
        "--runbook",
        type=Path,
        required=True,
    )
    args = parser.parse_args()

    module = _load_preflight(args.preflight_root)
    runbook = args.runbook.read_text(encoding="utf-8")
    required = (
        "app.release_preflight",
        "APPROVED_COMMIT",
        "APPROVED_TREE",
        "APPROVED_WHEEL_SHA256",
        "APPROVED_SDIST_SHA256",
        "QUAL_RAW",
        "QUAL_SHARE",
        "qualContrastState",
        "`PASS`",
        "`FAIL`",
        "`UNRUN`",
    )
    for marker in required:
        assert marker in runbook, marker

    with tempfile.TemporaryDirectory(prefix="kiyora-qual-dry-") as temporary:
        base = Path(temporary)
        candidate = base / "candidate"
        raw = base / "raw"
        share = base / "share"
        candidate.mkdir()
        raw.mkdir()
        share.mkdir()
        root_gate = _literal_block(runbook, "root-gate", "bash")
        common = {
            **os.environ,
            "PYTHON": sys.executable,
            "CANDIDATE_ROOT": str(candidate),
            "APPROVED_COMMIT": "abc123",
            "APPROVED_TREE": "def456",
            "QUAL_RAW": str(raw),
            "QUAL_SHARE": str(share),
        }
        _run_literal_bash(root_gate, environment=common)
        assert (raw / "checks").is_dir()
        assert (share / "records").is_dir()

        child_raw = candidate / "child-raw"
        child_raw.mkdir()
        child_share = base / "share-negative"
        child_share.mkdir()
        _run_literal_bash(
            root_gate,
            environment={
                **common,
                "QUAL_RAW": str(child_raw),
                "QUAL_SHARE": str(child_share),
            },
            expect=1,
        )
        parent_share = Path(tempfile.mkdtemp(prefix="kiyora-parent-share-"))
        try:
            _run_literal_bash(
                root_gate,
                environment={
                    **common,
                    "QUAL_RAW": str(base),
                    "QUAL_SHARE": str(parent_share),
                },
                expect=1,
            )
        finally:
            parent_share.rmdir()
        share_target = base / "share-target"
        share_target.mkdir()
        share_link = base / "share-link"
        share_link.symlink_to(share_target, target_is_directory=True)
        outside_raw = base / "outside-raw"
        outside_raw.mkdir()
        try:
            _run_literal_bash(
                root_gate,
                environment={
                    **common,
                    "QUAL_RAW": str(outside_raw),
                    "QUAL_SHARE": str(share_link),
                },
                expect=1,
            )
        finally:
            share_link.unlink()

        identity_gate = _literal_block(runbook, "identity-gate", "bash")
        _git(candidate, "init", "-q")
        _git(candidate, "config", "user.email", "qualification@example.invalid")
        _git(candidate, "config", "user.name", "Qualification")
        (candidate / "tracked.txt").write_text("candidate\n", encoding="utf-8")
        _git(candidate, "add", ".")
        _git(candidate, "commit", "-qm", "fixture")
        approved_commit = subprocess.check_output(
            ["git", "-C", str(candidate), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        approved_tree = subprocess.check_output(
            ["git", "-C", str(candidate), "rev-parse", "HEAD^{tree}"],
            text=True,
        ).strip()
        identity_env = {
            **common,
            "APPROVED_COMMIT": approved_commit,
            "APPROVED_TREE": approved_tree,
        }
        _run_literal_bash(identity_gate, environment=identity_env)
        wrong_identity = {**identity_env, "APPROVED_COMMIT": "wrong"}
        _run_literal_bash(identity_gate, environment=wrong_identity, expect=1)
        tracked = candidate / "tracked.txt"
        tracked.write_text("dirty\n", encoding="utf-8")
        _run_literal_bash(identity_gate, environment=identity_env, expect=1)
        tracked.write_text("candidate\n", encoding="utf-8")
        _run_literal_bash(
            identity_gate,
            environment={**identity_env, "CANDIDATE_ROOT": str(base / "not-git")},
            expect=128,
        )

        plan_compare = _literal_block(
            runbook,
            "setup-plan-compare",
            "bash",
        )
        plan_python = _python_heredoc(plan_compare)
        plan_path = raw / "records" / "wsl-setup-plan.json"
        effective_path = raw / "records" / "wsl-effective-selection.json"
        plan_payload = {
            "plan": {
                "blocked": False,
                "runtime": {"ready": True, "install": False, "blocked": False},
                "input_variant_ids": ["starter-heavy"],
                "requested_variant_ids": ["starter-small"],
                "requested": [{
                    "variant_id": "starter-small",
                    "fit": {"verdict": "recommended"},
                }],
            },
        }
        stub_cli = raw / "stub-kiyora"
        argv_path = raw / "stub-argv.json"
        stub_cli.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['STUB_ARGV'], 'w') as handle:\n"
            "    json.dump(sys.argv[1:], handle)\n"
            "print(json.dumps(" + repr(plan_payload) + "))\n",
            encoding="utf-8",
        )
        stub_cli.chmod(0o755)
        literal_plan_script = _prepend_function(
            plan_compare,
            "run_bounded",
            """
local output=$1
local seconds=$2
shift 2
"$@" > "$output"
""",
        )
        plan_env = {
            **identity_env,
            "QUAL_RAW": str(raw),
            "WSL_CLI": str(stub_cli),
            "WSL_PY": sys.executable,
            "VARIANT_ID": "starter-heavy",
            "EXPECTED_RESOLVED_VARIANT_ID": "starter-small",
            "STUB_ARGV": str(argv_path),
        }
        _run_literal_bash(literal_plan_script, environment=plan_env)
        seen_argv = json.loads(argv_path.read_text(encoding="utf-8"))
        assert seen_argv == [
            "setup",
            "--plan",
            "--variant",
            "starter-heavy",
            "--json",
        ]

        _run_literal_python(
            plan_python,
            [
                str(plan_path),
                "starter-heavy",
                "starter-small",
                str(effective_path),
            ],
        )
        plan_path.write_text(
            json.dumps(plan_payload["plan"]),
            encoding="utf-8",
        )
        _run_literal_python(
            plan_python,
            [
                str(plan_path),
                "starter-heavy",
                "starter-small",
                str(effective_path),
            ],
            expect=1,
        )

        setup_compare = _literal_block(
            runbook,
            "setup-result-compare",
            "bash",
        )
        setup_python = _python_heredoc(setup_compare)
        result_path = raw / "result.json"
        result_path.write_text(json.dumps({
            "completed_operations": [{
                "variant_id": "starter-small",
                "state": "completed",
            }],
        }), encoding="utf-8")
        _run_literal_python(
            setup_python,
            [str(result_path), "starter-small"],
        )
        result_path.write_text(json.dumps({
            "completed_operations": [{
                "variant_id": "wrong-model",
                "state": "completed",
            }],
        }), encoding="utf-8")
        _run_literal_python(
            setup_python,
            [str(result_path), "starter-small"],
            expect=1,
        )

        installed_preflight = _literal_block(
            runbook,
            "installed-preflight",
            "bash",
        )
        provenance_python = _python_heredoc(installed_preflight)
        tooling_venv = base / "tooling-venv"
        installed_module = (
            tooling_venv
            / "lib"
            / "python3.12"
            / "site-packages"
            / "app"
            / "__init__.py"
        )
        installed_module.parent.mkdir(parents=True)
        installed_module.write_text("", encoding="utf-8")
        module_file = raw / "preflight-module.txt"
        module_file.write_text(str(installed_module), encoding="utf-8")
        _run_literal_python(
            provenance_python,
            [str(module_file), str(tooling_venv), str(candidate)],
        )
        module_file.write_text(
            str(candidate / "app" / "__init__.py"),
            encoding="utf-8",
        )
        _run_literal_python(
            provenance_python,
            [str(module_file), str(tooling_venv), str(candidate)],
            expect=1,
        )

        artifact = raw / "candidate.whl"
        artifact.write_bytes(b"candidate")
        approved_hash = _digest(artifact)
        assert approved_hash == _digest(artifact)
        artifact.write_bytes(b"changed")
        try:
            assert approved_hash == _digest(artifact)
        except AssertionError:
            pass
        else:
            raise AssertionError("wrong hash unexpectedly matched")

        share_sanitizer = _literal_block(
            runbook,
            "share-sanitizer",
            "bash",
        )
        share_sanitizer_python = _python_heredoc(share_sanitizer)
        literal_share = base / "literal-share"
        (literal_share / "checks").mkdir(parents=True)
        (literal_share / "records").mkdir()
        (literal_share / "shots").mkdir()
        (literal_share / "records" / "candidate.txt").write_text(
            f"CANDIDATE_COMMIT={approved_commit}\n",
            encoding="utf-8",
        )
        _run_literal_python(
            share_sanitizer_python,
            [str(literal_share)],
        )
        (literal_share / "link").symlink_to(
            literal_share / "records" / "candidate.txt",
        )
        _run_literal_python(
            share_sanitizer_python,
            [str(literal_share)],
            expect=1,
        )
        (literal_share / "link").unlink()
        fifo = literal_share / "fifo"
        os.mkfifo(fifo)
        _run_literal_python(
            share_sanitizer_python,
            [str(literal_share)],
            expect=1,
        )
        fifo.unlink()

        failure = subprocess.run(
            [sys.executable, "-c", "raise SystemExit(7)"],
            check=False,
        )
        assert failure.returncode == 7

        repository = base / "repository"
        repository.mkdir()
        (repository / "app").mkdir()
        (repository / "app" / "core.py").write_text("pass\n", encoding="utf-8")
        _git(repository, "init", "-q")
        _git(repository, "config", "user.email", "qualification@example.invalid")
        _git(repository, "config", "user.name", "Qualification")
        _git(repository, "add", ".")
        _git(repository, "commit", "-qm", "fixture")
        status = subprocess.run(
            ["git", "-C", str(repository), "status", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        )
        assert status.stdout == ""
        malformed_wheel = base / "empty.whl"
        malformed_wheel.write_bytes(b"")
        malformed_sdist = base / "plain.tar.gz"
        malformed_sdist.write_text("not an archive", encoding="utf-8")
        report = module.run_release_preflight(
            repository,
            wheel=malformed_wheel,
            sdist=malformed_sdist,
            history_ref="HEAD",
        )
        assert report.qualified is False
        codes = {item.code for item in report.blockers}
        assert "WHEEL_INVALID" in codes
        assert "SDIST_INVALID" in codes

        contrast_literal = _literal_block(
            runbook,
            "contrast-state-capture",
            "js",
        )
        for state in ("create", "models", "workflow-import", "recovery"):
            capture = _run_contrast_literal(contrast_literal, state)
            assert capture.returncode == 0, capture.stderr
            rows = json.loads(capture.stdout)
            assert {row["state"] for row in rows} == {state}
        hidden = _run_contrast_literal(
            contrast_literal,
            "create",
            hidden=True,
        )
        assert hidden.returncode != 0

        pixel_check = _literal_block(
            runbook,
            "contrast-pixel-check",
            "bash",
        )
        pixel_invalidation = _python_heredoc(pixel_check, 0)
        pixel_python = _python_heredoc(pixel_check, 1)
        screenshot = raw / "contrast.png"
        image = Image.new("RGB", (100, 100), (0, 0, 0))
        image.putpixel((50, 2), (255, 255, 255))
        image.save(screenshot)
        controls_path = raw / "contrast-controls.json"
        result_path = raw / "contrast-result.json"
        controls = [{
            "state": "create",
            "selector": "#btn-generate",
            "viewport": [100, 100, 1],
            "foreground": [255, 255, 255, 1],
            "opacity": 1,
            "background_samples": [[20, 20], [50, 20], [80, 20]],
            "edge": True,
            "border_sample": [50, 2],
            "outside_sample": [50, 1],
        }]
        controls_path.write_text(json.dumps(controls), encoding="utf-8")
        with screenshot.open("rb") as stream:
            assert stream.read(1)
        _run_literal_python(
            pixel_python,
            [
                str(screenshot),
                str(controls_path),
                str(result_path),
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
        )
        pixel_result = json.loads(result_path.read_text(encoding="utf-8"))
        assert pixel_result["verdict"] == "PASS"
        assert pixel_result["selectors"] == ["#btn-generate"]
        _run_literal_python(pixel_invalidation, [str(result_path)])
        assert not result_path.exists()
        controls[0]["opacity"] = 0
        controls_path.write_text(json.dumps(controls), encoding="utf-8")
        _run_literal_python(
            pixel_python,
            [
                str(screenshot),
                str(controls_path),
                str(result_path),
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )
        assert not result_path.exists()
        controls[0]["opacity"] = 1
        controls.append({
            **controls[0],
            "selector": "#second-control",
            "background_samples": [[20, 20], [50, 20], [80, 20]],
        })
        controls_path.write_text(json.dumps(controls), encoding="utf-8")
        controls[1]["foreground"] = [0, 0, 0, 1]
        controls_path.write_text(json.dumps(controls), encoding="utf-8")
        _run_literal_python(
            pixel_python,
            [
                str(screenshot),
                str(controls_path),
                str(result_path),
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )
        assert not result_path.exists()

        coverage_check = _literal_block(
            runbook,
            "contrast-state-coverage",
            "bash",
        )
        coverage_python = _python_heredoc(coverage_check)
        checks = raw / "checks"
        shots = raw / "shots"
        expected = {
            "create": {"#btn-generate": True},
            "models": {"#btn-review-model-setup": True},
            "workflow-import": {
                "#workflow-import-backend": True,
                "#btn-review-workflow-import": True,
            },
            "recovery": {
                "#btn-retry-runtime-recovery": True,
                "#job-recovery-text": False,
                "#progress-label": False,
            },
        }
        for state, contract in expected.items():
            state_screenshot = shots / f"firefox-tide-{state}-contrast.png"
            state_screenshot.write_bytes(
                screenshot.read_bytes() + state.encode()
            )
            controls = [{
                "state": state,
                "selector": selector,
                "edge": needs_edge,
            } for selector, needs_edge in contract.items()]
            (checks / f"firefox-tide-{state}-contrast-controls.json").write_text(
                json.dumps(controls),
                encoding="utf-8",
            )
            controls_hash = _digest(
                checks / f"firefox-tide-{state}-contrast-controls.json"
            )
            screenshot_hash = _digest(state_screenshot)
            (checks / f"firefox-tide-{state}-contrast-result.json").write_text(
                json.dumps({
                    "verdict": "PASS",
                    "candidate_commit": "approved-commit",
                    "candidate_tree": "approved-tree",
                    "wheel_sha256": "approved-wheel",
                    "screenshot_path": state_screenshot.name,
                    "screenshot_sha256": screenshot_hash,
                    "controls_path": (
                        f"firefox-tide-{state}-contrast-controls.json"
                    ),
                    "controls_sha256": controls_hash,
                    "state": state,
                    "selectors": list(contract),
                    "results": [{
                        "state": state,
                        "selector": selector,
                        "text": 4.5,
                        **({"edge": 3.0} if needs_edge else {}),
                    } for selector, needs_edge in contract.items()],
                }),
                encoding="utf-8",
            )
        _run_literal_python(
            coverage_python,
            [
                str(checks),
                "firefox",
                "tide",
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
        )
        missing = checks / "firefox-tide-recovery-contrast-controls.json"
        missing.unlink()
        _run_literal_python(
            coverage_python,
            [
                str(checks),
                "firefox",
                "tide",
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )
        missing.write_text(json.dumps([{
            "state": "recovery",
            "selector": selector,
            "edge": needs_edge,
        } for selector, needs_edge in expected["recovery"].items()]), encoding="utf-8")

        stale_state = "create"
        stale_result_path = (
            checks
            / f"firefox-tide-{stale_state}-contrast-result.json"
        )
        stale_controls_path = (
            checks
            / f"firefox-tide-{stale_state}-contrast-controls.json"
        )
        stale_screenshot = (
            shots
            / f"firefox-tide-{stale_state}-contrast.png"
        )
        stale_original = stale_screenshot.read_bytes()
        stale_screenshot.write_bytes(stale_screenshot.read_bytes() + b"x")
        _run_literal_python(
            coverage_python,
            [
                str(checks),
                "firefox",
                "tide",
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )
        assert stale_result_path.exists()
        assert stale_controls_path.exists()
        stale_screenshot.write_bytes(stale_original)

        workflow_result = (
            checks
            / "firefox-tide-workflow-import-contrast-result.json"
        )
        workflow_data = json.loads(workflow_result.read_text(encoding="utf-8"))
        workflow_data["verdict"] = "FAIL"
        workflow_result.write_text(json.dumps(workflow_data), encoding="utf-8")
        _run_literal_python(
            coverage_python,
            [
                str(checks),
                "firefox",
                "tide",
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )
        workflow_data["verdict"] = "PASS"
        workflow_result.write_text(json.dumps(workflow_data), encoding="utf-8")

        edge_result = (
            checks
            / "firefox-tide-models-contrast-result.json"
        )
        edge_data = json.loads(edge_result.read_text(encoding="utf-8"))
        del edge_data["results"][0]["edge"]
        edge_result.write_text(json.dumps(edge_data), encoding="utf-8")
        _run_literal_python(
            coverage_python,
            [
                str(checks),
                "firefox",
                "tide",
                "approved-commit",
                "approved-tree",
                "approved-wheel",
            ],
            expect=1,
        )

    print("qualification dry-run negative controls: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
