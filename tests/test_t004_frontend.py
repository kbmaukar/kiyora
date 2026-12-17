import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_create_stage_b_regions_preserve_contract_ids_and_order():
    html = (ROOT / "templates/index.html").read_text()

    for element_id in (
        "view-create",
        "profile",
        "recipes-tray",
        "prompt",
        "history-list",
        "metrics-panel",
        "recipe-list",
        "result-media",
        "create-status-bar",
    ):
        assert f'id="{element_id}"' in html

    assert (
        html.index('class="panel composer"')
        < html.index('class="panel result"')
        < html.index('id="create-workbench-tabs"')
        < html.index('id="create-panel-history"')
        < html.index('id="metrics-panel"')
        < html.index('id="create-panel-recipes"')
    )
    assert html.index('id="create-workbench-tabs"') < html.index('id="btn-refresh"')
    assert html.index('id="create-workbench-tabs"') < html.index('id="btn-metrics-open"')
    assert html.index('id="create-workbench-tabs"') < html.index('id="btn-save-recipe"')


def test_create_side_tabs_expose_matching_tabpanels():
    html = (ROOT / "templates/index.html").read_text()

    for name in ("history", "metrics", "recipes"):
        tab_id = f"create-tab-{name}"
        panel_id = "metrics-panel" if name == "metrics" else f"create-panel-{name}"
        assert f'id="{tab_id}"' in html
        assert f'aria-controls="{panel_id}"' in html
        assert f'aria-labelledby="{tab_id}"' in html

    assert 'id="create-workbench-tabs" role="tablist"' in html
    assert 'role="tab" aria-selected="true"' in html


def test_history_results_use_native_keyboard_open_controls():
    js = (ROOT / "static/app.js").read_text()

    assert 'open.type = "button"' in js
    assert 'open.className = "history-open"' in js
    assert 'open.setAttribute("aria-label", open.title)' in js
    assert 'open.addEventListener("click", () => openHistoryJob(job, { scroll: true }))' in js
    assert "item.addEventListener(\"click\"" not in js


def test_create_tabs_support_arrow_home_and_end_navigation():
    js = (ROOT / "static/app.js").read_text()

    assert 'for (const tab of $$("[data-create-tab]"))' in js
    assert "handleCreateTabKeydown" in js
    assert "setCreateTab(tabs[target].dataset.createTab, { focus: true })" in js
    assert "panel.hidden = !active" in js


def test_kira_overlay_and_monitor_status_keep_existing_controls():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert 'id="chat-scrim"' in html
    assert 'id="btn-chat"' in html
    assert 'aria-controls="chat-drawer" aria-expanded="false"' in html
    assert 'role="dialog" aria-modal="true"' in html
    assert 'id="monitor-job-status"' in html
    assert 'id="job-status"' in html
    assert '"#monitor-job-status"' in js
    assert '$("#chat-scrim").addEventListener("click", closeChat)' in js
    assert "document.addEventListener(\"keydown\", handleChatKeyboard)" in js


def test_create_stage_b_responsive_layout_and_status_are_wired():
    css = (ROOT / "static/app.css").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert '"composer monitor tabs"' in css
    assert '"composer monitor side"' in css
    assert '"status status status"' in css
    assert '@media (max-width: 700px)' in css
    assert 'grid-template-areas:\n      "composer"\n      "monitor"' in css
    assert "function renderCreateStatusBar()" in js
    assert 'renderCreateStatusBar();' in js


def test_kira_overlay_keyboard_interaction_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t004-keyboard-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "chat overlay keyboard fixture: PASS" in result.stdout
