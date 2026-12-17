import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_t025_editor_scope_is_dedicated_and_unwired():
    owned = (
        ROOT / "static/editor-inpaint.js",
        ROOT / "static/editor-inpaint.css",
        ROOT / "tests/fixtures/t025-inpaint-browser.html",
        ROOT / "tests/t025-inpaint-editor-fixture.js",
        ROOT / "tests/test_t025_inpaint_frontend.py",
    )
    assert all(path.is_file() for path in owned)
    entry_files = (
        ROOT / "templates/index.html",
        ROOT / "static/app.js",
        ROOT / "static/studio.js",
        ROOT / "static/outputs.js",
    )
    for path in entry_files:
        assert "editor-inpaint" not in path.read_text()

    script = (ROOT / "static/editor-inpaint.js").read_text()
    for forbidden in ("fetch(", "XMLHttpRequest", "/api/uploads", "/api/jobs", "location."):
        assert forbidden not in script
    fixture = (ROOT / "tests/fixtures/t025-inpaint-browser.html").read_text()
    assert "No upload, job, network or app entry point." in fixture
    assert "../../static/editor-inpaint.js" in fixture


def test_t025_payload_matches_literal_contract_and_limits():
    contract = json.loads(
        (ROOT / "tests/fixtures/editor_capability_contract.json").read_text()
    )
    script = (ROOT / "static/editor-inpaint.js").read_text()

    assert contract["candidate_profile"] == "sdxl_inpaint"
    assert contract["advertised"] is False
    assert contract["validation"]["mask"]["empty"] == "rejected"
    assert contract["validation"]["mask"]["soft_values"] == (
        "permitted 1-254 and interpreted as blend weights"
    )
    assert "const MAX_PIXELS = 1_048_576" in script
    assert "const MAX_SIDE = 1536" in script
    assert "const ALIGNMENT = 8" in script
    assert '"white-edits-black-preserves"' in script
    assert '"upright-canvas-pixels"' in script
    assert "source_offset: { x: 0, y: 0 }" in script


def test_t025_canvas_accessibility_and_theme_hooks_are_self_contained():
    css = (ROOT / "static/editor-inpaint.css").read_text()
    script = (ROOT / "static/editor-inpaint.js").read_text()
    fixture = (ROOT / "tests/fixtures/t025-inpaint-browser.html").read_text()

    assert 'aria-label="Inpaint mask' not in fixture
    assert "Arrow keys move the brush" in script
    assert 'event.key === "ArrowLeft"' in script
    assert 'event.key === " "' in script
    assert "prefers-reduced-motion" in css
    assert ".kiyora-inpaint-mask:focus-visible" in css
    assert "var(--text)" in css and "var(--ctl)" in css
    assert 'id="fixture-cancel"' in fixture
    assert 'id="fixture-clear"' in fixture
    assert 'id="fixture-reset"' in fixture
    assert 'id="fixture-theme"' in fixture


def test_t025_offline_editor_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t025-inpaint-editor-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert (
        "T025 inpaint geometry, mask, payload and coordinate fixture: PASS"
        in result.stdout
    )
