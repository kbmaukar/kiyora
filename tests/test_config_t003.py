from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from app import config, migration


def _config_snapshot(tmp_path: Path, monkeypatch, *, toml: str = "", extra=None):
    config_home = tmp_path / "xdg-config"
    data_home = tmp_path / "xdg-data"
    state_home = tmp_path / "xdg-state"
    cache_home = tmp_path / "xdg-cache"
    config_file = config_home / "kiyora" / "kiyora.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text(toml, encoding="utf-8")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("KIYORA_", "LOOM_"))
    }
    env.update(
        {
            "HOME": str(tmp_path / "home"),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_DATA_HOME": str(data_home),
            "XDG_STATE_HOME": str(state_home),
            "XDG_CACHE_HOME": str(cache_home),
        }
    )
    env.update(extra or {})
    script = """
import json
from app import config
print(json.dumps({
    "config_file": str(config.CONFIG_FILE),
    "data_dir": str(config.DATA_DIR),
    "state_dir": str(config.STATE_DIR),
    "cache_dir": str(config.CACHE_DIR),
    "assets_dir": str(config.ASSETS_DIR),
    "db_path": str(config.DB_PATH),
    "input_dir": str(config.INPUT_DIR),
    "output_dir": str(config.OUTPUT_DIR),
    "log_dir": str(config.LOG_DIR),
    "models_dir": str(config.MODELS_DIR),
    "comfy_input_dir": str(config.COMFY_INPUT_DIR),
    "chat_dir": str(config.CHAT_DIR),
    "port": config.PORT,
    "allow_private_callbacks": config.ALLOW_PRIVATE_CALLBACKS,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_fresh_config_uses_xdg_kiyora_roots(tmp_path, monkeypatch):
    values = _config_snapshot(tmp_path, monkeypatch)

    assert values["config_file"] == str(
        tmp_path / "xdg-config" / "kiyora" / "kiyora.toml"
    )
    assert values["data_dir"] == str(tmp_path / "xdg-data" / "kiyora")
    assert values["state_dir"] == str(tmp_path / "xdg-state" / "kiyora")
    assert values["cache_dir"] == str(tmp_path / "xdg-cache" / "kiyora")
    assert values["db_path"] == str(tmp_path / "xdg-state" / "kiyora" / "kiyora.db")
    assert values["input_dir"] == str(
        tmp_path / "xdg-data" / "kiyora" / "inputs"
    )
    assert values["output_dir"] == str(
        tmp_path / "xdg-data" / "kiyora" / "outputs"
    )
    assert values["log_dir"] == str(tmp_path / "xdg-state" / "kiyora" / "logs")
    assert values["chat_dir"] == str(tmp_path / "xdg-state" / "kiyora" / "chat")
    assert values["models_dir"] == str(tmp_path / "xdg-data" / "kiyora" / "models")
    assert values["comfy_input_dir"] == str(
        tmp_path / "home" / ".local" / "share" / "ai" / "inputs"
    )
    assert values["assets_dir"] == str(config.BASE_DIR)


def test_toml_precedes_defaults_and_env_precedes_toml(tmp_path, monkeypatch):
    values = _config_snapshot(
        tmp_path,
        monkeypatch,
        toml="""
[paths]
data_dir = "toml-data"
state_dir = "toml-state"

[server]
port = 9001

[security]
allow_private_callbacks = false

[assistant]
state_dir = "toml-chat"
""",
        extra={
            "KIYORA_DATA_DIR": "env-data",
            "KIYORA_PORT": "9002",
            "LOOM_DATA_DIR": "ignored-legacy-data",
        },
    )

    assert values["data_dir"] == str(config.BASE_DIR / "env-data")
    assert values["state_dir"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-state"
    )
    assert values["db_path"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-state" / "kiyora.db"
    )
    assert values["port"] == 9002
    assert values["allow_private_callbacks"] is False
    assert values["chat_dir"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-chat"
    )


def test_legacy_environment_does_not_override_public_defaults(tmp_path, monkeypatch):
    values = _config_snapshot(
        tmp_path,
        monkeypatch,
        extra={"LOOM_DATA_DIR": "legacy-data", "LOOM_DB_PATH": "legacy.db"},
    )
    assert values["data_dir"] == str(tmp_path / "xdg-data" / "kiyora")
    assert values["db_path"].endswith("kiyora.db")


def _legacy_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO settings VALUES ('owner', 'legacy')")


def _use_migration_destinations(monkeypatch, data_dir: Path, state_dir: Path) -> None:
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "STATE_DIR", state_dir)
    monkeypatch.setattr(config, "DB_PATH", state_dir / "kiyora.db")
    monkeypatch.setattr(config, "INPUT_DIR", data_dir / "inputs")
    monkeypatch.setattr(config, "OUTPUT_DIR", data_dir / "outputs")
    monkeypatch.setattr(config, "RECIPES_FILE", data_dir / "recipes.json")
    monkeypatch.setattr(config, "CHAT_DIR", state_dir / "chat")


def test_migration_copies_legacy_data_and_is_idempotent(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    (source / "loom.db-wal").write_bytes(b"")
    (source / "inputs").mkdir()
    (source / "inputs" / "ref.png").write_bytes(b"png")
    (source / "outputs").mkdir()
    (source / "outputs" / "job1.png").write_bytes(b"out")
    (source / "chat").mkdir()
    (source / "chat" / "ui-state.json").write_text("{}\n")
    with sqlite3.connect(source / "loom.db") as connection:
        connection.execute(
            "CREATE TABLE uploads (id TEXT PRIMARY KEY, path TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO uploads VALUES (?, ?)",
            ("ref", str(source / "inputs" / "ref.png")),
        )
    (source / "logs").mkdir()
    (source / "logs" / "events.jsonl").write_text("{}\n")
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)

    result = migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
    )

    assert result.already_migrated is False
    assert (data_dir / "inputs" / "ref.png").read_bytes() == b"png"
    assert (data_dir / "outputs" / "job1.png").read_bytes() == b"out"
    assert (state_dir / "logs" / "events.jsonl").read_text() == "{}\n"
    assert (state_dir / "chat" / "ui-state.json").read_text() == "{}\n"
    assert (state_dir / "kiyora.db").is_file()
    assert not (state_dir / "kiyora.db-wal").exists()
    assert not (state_dir / "loom.db").exists()
    assert not (data_dir / "logs").exists()
    assert not (data_dir / "chat").exists()
    assert (state_dir / migration.MARKER_NAME).is_file()
    assert (source / "loom.db").is_file()
    assert (source / "inputs" / "ref.png").read_bytes() == b"png"
    with sqlite3.connect(state_dir / "kiyora.db") as connection:
        upload_path = connection.execute(
            "SELECT path FROM uploads WHERE id = 'ref'"
        ).fetchone()[0]
    assert upload_path == str(data_dir / "inputs" / "ref.png")

    rerun = migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
    )
    assert rerun.already_migrated is True
    assert rerun.files_copied == 0


def test_migration_refuses_an_existing_destination(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)
    data_dir.mkdir()
    (data_dir / "existing.txt").write_text("keep")

    try:
        migration.migrate_legacy_data(
            source,
            data_dir=data_dir,
            state_dir=state_dir,
        )
    except migration.MigrationError as exc:
        assert "not empty" in str(exc)
    else:
        raise AssertionError("migration unexpectedly overwrote the destination")

    assert (data_dir / "existing.txt").read_text() == "keep"
    assert not (state_dir / "kiyora.db").exists()


def test_migration_converts_explicit_legacy_config_without_overwrite(
    tmp_path, monkeypatch
):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    legacy_config = tmp_path / ".env"
    legacy_config.write_text(
        "\n".join(
            [
                "LOOM_PORT=9123",
                "LOOM_COMFY_URL=http://127.0.0.1:9999",
                "LOOM_MODELS_DIR=./models",
                "LOOM_CHAT_AGENT_GUIDE=loom-guide",
                "LOOM_ALLOW_PRIVATE_CALLBACKS=0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    config_file = tmp_path / "config" / "kiyora.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", config_file)

    result = migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
        legacy_config=legacy_config,
        config_file=config_file,
    )

    assert result.config_written is True
    assert stat.S_IMODE(config_file.stat().st_mode) == 0o600
    text = config_file.read_text(encoding="utf-8")
    assert "LOOM_" not in text
    values = tomllib.loads(text)
    assert values["paths"]["data_dir"] == str(data_dir)
    assert values["paths"]["state_dir"] == str(state_dir)
    assert values["server"]["port"] == 9123
    assert values["comfyui"]["url"] == "http://127.0.0.1:9999"
    assert values["models"]["directory"] == str(tmp_path / "models")
    assert values["assistant"]["agent_guide"] == "loom-guide"
    assert values["security"]["allow_private_callbacks"] is False

    rerun = migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
        legacy_config=legacy_config,
        config_file=config_file,
    )
    assert rerun.already_migrated is True
    assert rerun.config_written is False


def test_migration_accepts_standard_legacy_path_values(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    source = repo / "data"
    source.mkdir(parents=True)
    _legacy_database(source / "loom.db")
    legacy_config = repo / ".env"
    legacy_config.write_text(
        "\n".join(
            [
                "LOOM_DATA_DIR=./data",
                "LOOM_DB_PATH=./data/loom.db",
                "LOOM_INPUT_DIR=./data/inputs",
                "LOOM_OUTPUT_DIR=./data/outputs",
                "LOOM_LOG_DIR=./data/logs",
                "LOOM_RECIPES=./data/recipes.json",
                "LOOM_CHAT_DIR=./data/chat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    config_file = tmp_path / "config" / "kiyora.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", config_file)

    result = migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
        legacy_config=legacy_config,
        config_file=config_file,
    )

    assert result.already_migrated is False
    assert (state_dir / "kiyora.db").is_file()


@pytest.mark.parametrize(
    "setting",
    [
        "LOOM_DATA_DIR",
        "LOOM_DB_PATH",
        "LOOM_INPUT_DIR",
        "LOOM_OUTPUT_DIR",
        "LOOM_LOG_DIR",
        "LOOM_RECIPES",
        "LOOM_CHAT_DIR",
    ],
)
def test_migration_refuses_nonstandard_legacy_paths(
    tmp_path, monkeypatch, setting
):
    repo = tmp_path / "repo"
    source = repo / "data"
    source.mkdir(parents=True)
    _legacy_database(source / "loom.db")
    active = tmp_path / "active" / "loom.db"
    _legacy_database(active)
    legacy_config = repo / ".env"
    legacy_config.write_text(
        f"{setting}={active.parent}\n"
        if setting == "LOOM_DATA_DIR"
        else f"{setting}={active}\n",
        encoding="utf-8",
    )
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    config_file = tmp_path / "config" / "kiyora.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", config_file)

    try:
        migration.migrate_legacy_data(
            source,
            data_dir=data_dir,
            state_dir=state_dir,
            legacy_config=legacy_config,
            config_file=config_file,
        )
    except migration.MigrationError as exc:
        assert f"{setting} points outside" in str(exc)
    else:
        raise AssertionError("migration ignored a nonstandard legacy DB path")

    assert not data_dir.exists()
    assert not state_dir.exists()
    assert not config_file.exists()


def test_migration_refuses_linked_sqlite_inputs_without_touching_source(
    tmp_path, monkeypatch
):
    source = tmp_path / "legacy"
    source.mkdir()
    real_db = tmp_path / "outside" / "loom.db"
    _legacy_database(real_db)
    (source / "loom.db").symlink_to(real_db)
    data_dir = tmp_path / "new-data"
    state_dir = tmp_path / "new-state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)
    before = real_db.read_bytes()

    try:
        migration.migrate_legacy_data(source, data_dir=data_dir, state_dir=state_dir)
    except migration.MigrationError as exc:
        assert "symlink" in str(exc)
    else:
        raise AssertionError("migration unexpectedly followed the SQLite symlink")

    assert real_db.read_bytes() == before
    assert not data_dir.exists()
    assert not state_dir.exists()


def test_migration_refuses_overlapping_roots(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    nested_data = source / "new-data"
    state_dir = tmp_path / "new-state"
    _use_migration_destinations(monkeypatch, nested_data, state_dir)

    try:
        migration.migrate_legacy_data(
            source,
            data_dir=nested_data,
            state_dir=state_dir,
        )
    except migration.MigrationError as exc:
        assert "overlap" in str(exc)
    else:
        raise AssertionError("migration unexpectedly staged inside its source")

    assert not nested_data.exists()
    assert not state_dir.exists()


def test_migration_rerun_matches_both_destinations(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)
    migration.migrate_legacy_data(source, data_dir=data_dir, state_dir=state_dir)

    other_data = tmp_path / "other-data"
    _use_migration_destinations(monkeypatch, other_data, state_dir)
    try:
        migration.migrate_legacy_data(
            source,
            data_dir=other_data,
            state_dir=state_dir,
        )
    except migration.MigrationError as exc:
        assert "different legacy data" in str(exc) or "not empty" in str(exc)
    else:
        raise AssertionError("migration accepted a different data destination")
    assert not other_data.exists()


def test_migration_refuses_runtime_path_override_mismatch(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "elsewhere.db")

    try:
        migration.migrate_legacy_data(source, data_dir=data_dir, state_dir=state_dir)
    except migration.MigrationError as exc:
        assert "runtime DB_PATH" in str(exc)
    else:
        raise AssertionError("migration accepted a destination the app will ignore")


def test_migration_copies_nonempty_wal_without_changing_source(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    connection = sqlite3.connect(source / "loom.db")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE marker (value TEXT)")
    connection.execute("INSERT INTO marker VALUES ('committed-in-wal')")
    connection.commit()
    wal = source / "loom.db-wal"
    assert wal.is_file() and wal.stat().st_size > 0
    before = {path.name: path.read_bytes() for path in source.glob("loom.db*")}
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    _use_migration_destinations(monkeypatch, data_dir, state_dir)

    try:
        migration.migrate_legacy_data(source, data_dir=data_dir, state_dir=state_dir)
        source_after = {
            path.name: path.read_bytes() for path in source.glob("loom.db*")
        }
    finally:
        connection.close()

    assert not (state_dir / "kiyora.db-wal").exists()
    with sqlite3.connect(state_dir / "kiyora.db") as migrated:
        assert migrated.execute("SELECT value FROM marker").fetchone()[0] == (
            "committed-in-wal"
        )
    assert source_after == before


def test_migration_refuses_broad_identical_config_on_rerun(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    legacy_config = tmp_path / ".env"
    legacy_config.write_text("LOOM_PORT=9123\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    config_file = tmp_path / "config" / "kiyora.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", config_file)
    migration.migrate_legacy_data(
        source,
        data_dir=data_dir,
        state_dir=state_dir,
        legacy_config=legacy_config,
        config_file=config_file,
    )
    config_file.chmod(0o644)

    try:
        migration.migrate_legacy_data(
            source,
            data_dir=data_dir,
            state_dir=state_dir,
            legacy_config=legacy_config,
            config_file=config_file,
        )
    except migration.MigrationError as exc:
        assert "broad permissions" in str(exc)
    else:
        raise AssertionError("migration reused a broadly readable secrets file")


def test_migration_removes_new_config_when_commit_fails(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    _legacy_database(source / "loom.db")
    legacy_config = tmp_path / ".env"
    legacy_config.write_text("LOOM_PORT=9123\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    config_file = tmp_path / "config" / "kiyora.toml"
    monkeypatch.setattr(config, "CONFIG_FILE", config_file)
    monkeypatch.setattr(
        migration,
        "_commit_staged",
        lambda staged: (_ for _ in ()).throw(OSError("commit failed")),
    )

    try:
        migration.migrate_legacy_data(
            source,
            data_dir=data_dir,
            state_dir=state_dir,
            legacy_config=legacy_config,
            config_file=config_file,
        )
    except OSError as exc:
        assert "commit failed" in str(exc)
    else:
        raise AssertionError("migration unexpectedly committed")

    assert not config_file.exists()
    assert not data_dir.exists()
    assert not state_dir.exists()


def test_toml_integer_rejects_boolean_and_fraction(tmp_path):
    for value in ("true", "1.5"):
        config_file = tmp_path / "kiyora.toml"
        config_file.write_text(f"[server]\nport = {value}\n", encoding="utf-8")
        env = os.environ | {
            "KIYORA_CONFIG": str(config_file),
            "HOME": str(tmp_path / f"home-{value}"),
        }
        result = subprocess.run(
            [sys.executable, "-c", "import app.config"],
            cwd=config.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "KIYORA_PORT must be an integer" in result.stderr


def test_conftest_ignores_an_operators_kiyora_settings(tmp_path):
    """Runs conftest in a subprocess with an operator's overrides set: a second
    interpreter is the only way to see what `app.config` reads at first import."""
    operator = tmp_path / "operator"
    operator.mkdir()
    operator_config = operator / "kiyora.toml"
    operator_config.write_text("[server]\nport = 9999\n", encoding="utf-8")
    probe = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("conftest", "tests/conftest.py")
spec.loader.exec_module(importlib.util.module_from_spec(spec))
from app import config, logging_setup
logging_setup.setup_logging()
print(json.dumps({"port": config.PORT, "paths": [str(config.DB_PATH), str(config.LOG_DIR)]}))
"""
    env = os.environ | {
        "KIYORA_CONFIG": str(operator_config),
        "KIYORA_DB_PATH": str(operator / "kiyora.db"),
        "KIYORA_LOG_DIR": str(operator / "logs"),
        "KIYORA_UI_TOKEN": "operator-token",
        "PYTHONPATH": os.pathsep.join(["tests", str(config.BASE_DIR)]),
    }
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout.splitlines()[-1])
    assert seen["port"] != 9999
    assert not any(str(operator) in path for path in seen["paths"])
    assert sorted(path.name for path in operator.iterdir()) == ["kiyora.toml"]
