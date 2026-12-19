from __future__ import annotations

import re
import subprocess

from app import config


def _luminance(color: str) -> float:
    channels = [
        int(color[index:index + 2], 16) / 255
        for index in (1, 3, 5)
    ]
    linear = [
        channel / 12.92
        if channel <= 0.04045
        else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return (
        0.2126 * linear[0]
        + 0.7152 * linear[1]
        + 0.0722 * linear[2]
    )


def _contrast(first: str, second: str) -> float:
    bright, dark = sorted(
        [_luminance(first), _luminance(second)],
        reverse=True,
    )
    return (bright + 0.05) / (dark + 0.05)


def _css_tokens(selector: str) -> dict[str, str]:
    css = (config.STATIC_DIR / "app.css").read_text(encoding="utf-8")
    block = re.search(
        rf"{re.escape(selector)}\s*\{{(?P<body>.*?)\n\}}",
        css,
        re.DOTALL,
    )
    assert block, f"missing CSS block {selector}"
    return dict(re.findall(
        r"--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})",
        block.group("body"),
    ))


def test_t018_runtime_and_import_markup_preserves_existing_contracts():
    html = (config.TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    for element_id in (
        "progress-wrap",
        "progress-resources",
        "job-recovery-notice",
        "btn-retry-runtime-recovery",
        "studio-batch-progress",
        "workflow-import-modal",
        "workflow-import-backend",
        "workflow-import-result",
        "btn-review-workflow-import",
    ):
        assert f'id="{element_id}"' in html
    assert 'aria-live="polite"' in html
    assert 'aria-modal="true"' in html
    assert 'id="workflow-import-modal"' in html
    assert 'aria-labelledby="workflow-import-title" tabindex="-1"' in html
    assert 'id="model-manager"' in html


def test_t018_real_browser_callers_handle_runtime_import_and_failures():
    fixture = config.BASE_DIR / "tests" / "fixtures" / (
        "t018-runtime-ui-harness.js"
    )
    result = subprocess.run(
        [
            "node",
            str(fixture),
            str(config.STATIC_DIR / "app.js"),
            str(config.STATIC_DIR / "studio.js"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "t018 runtime UI harness passed" in result.stdout


def test_t018_javascript_parses_without_a_build_step():
    for filename in ("app.js", "studio.js"):
        result = subprocess.run(
            ["node", "--check", str(config.STATIC_DIR / filename)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr


def test_t018_stage_b_status_and_control_contrast():
    dark = _css_tokens(":root,\n:root[data-theme=\"dark\"]")
    light = _css_tokens(":root[data-theme=\"light\"]")
    foregrounds = (
        "text",
        "muted",
        "run",
        "warn",
        "ok",
        "danger",
    )
    measured = {}
    for theme_name, tokens in (("Tide", dark), ("Mist", light)):
        for token in foregrounds:
            for surface in ("inset", "panel"):
                key = f"{theme_name}.{token}/{surface}"
                measured[key] = _contrast(tokens[token], tokens[surface])
                assert measured[key] >= 4.5
        measured[f"{theme_name}.ctl/inset"] = _contrast(
            tokens["ctl"],
            tokens["inset"],
        )
        assert measured[f"{theme_name}.ctl/inset"] >= 3.0
        measured[f"{theme_name}.ctl/panel"] = _contrast(
            tokens["ctl"],
            tokens["panel"],
        )
        assert measured[f"{theme_name}.ctl/panel"] >= 3.0

    assert measured["Tide.text/inset"] > 16
    assert measured["Mist.text/inset"] > 17
    assert measured["Tide.ctl/inset"] > 3.8
    assert measured["Mist.ctl/inset"] > 4.5


def test_t018_source_keeps_import_inert_and_server_owned():
    source = (config.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    html = (config.TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")

    assert '"/api/workflows/import"' in source
    assert 'rating: "public"' in source
    assert "runtime_url" not in source
    assert "enabled, executable" not in source
    assert "No profile, model or runnable workflow was changed" in html.replace(
        "\n",
        " ",
    ) or "No profile, model or runnable workflow was changed" in source
    assert 'id="workflow-import-modal"' in html
