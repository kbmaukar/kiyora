from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from dotenv import dotenv_values

from . import config

MARKER_NAME = ".kiyora-migration-v1.json"
_LEGACY_DB = "loom.db"
_DB_SIDECARS = ("-wal", "-shm", "-journal")


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class MigrationResult:
    source: str
    data_dir: str
    state_dir: str
    db_path: str
    files_copied: int
    already_migrated: bool
    config_path: str | None
    config_written: bool


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint_sqlite(source_db: Path) -> dict[str, str]:
    for suffix in _DB_SIDECARS:
        sidecar = source_db.parent / f"{_LEGACY_DB}{suffix}"
        if sidecar.is_symlink():
            raise MigrationError(f"legacy SQLite input may not be a symlink: {sidecar}")
    names = (_LEGACY_DB, f"{_LEGACY_DB}-wal", f"{_LEGACY_DB}-journal")
    result: dict[str, str] = {}
    for name in names:
        path = source_db.parent / name
        if path.is_symlink():
            raise MigrationError(f"legacy SQLite input may not be a symlink: {path}")
        if not path.exists():
            continue
        if not path.is_file():
            raise MigrationError(f"legacy SQLite input is not a regular file: {path}")
        result[name] = _digest(path)
    return result


def _files_below(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return [path for path in root.rglob("*") if path.is_file() or path.is_symlink()]


def _read_marker(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MigrationError(f"migration marker is unreadable: {path}") from exc
    if not isinstance(value, dict):
        raise MigrationError(f"migration marker is invalid: {path}")
    return value


def _copy_entry(source: Path, destination: Path) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_symlink():
        destination.symlink_to(os.readlink(source))
        return 1
    if source.is_dir():
        destination.mkdir(exist_ok=True)
        return sum(
            _copy_entry(child, destination / child.name)
            for child in source.iterdir()
        )
    shutil.copy2(source, destination)
    return 1


def _copy_sqlite_inputs(source_db: Path, state_stage: Path) -> int:
    copied = 0
    for legacy_name, target_name in (
        (_LEGACY_DB, "kiyora.db"),
        (f"{_LEGACY_DB}-wal", "kiyora.db-wal"),
        (f"{_LEGACY_DB}-journal", "kiyora.db-journal"),
    ):
        candidate = source_db.parent / legacy_name
        if candidate.is_symlink():
            raise MigrationError(f"legacy SQLite input may not be a symlink: {candidate}")
        if not candidate.exists():
            continue
        if not candidate.is_file():
            raise MigrationError(f"legacy SQLite input is not a regular file: {candidate}")
        destination = state_stage / target_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(candidate, destination, follow_symlinks=False)
        copied += 1
    return copied


def _stage(
    source: Path,
    data_stage: Path,
    state_stage: Path,
    source_db: Path,
) -> int:
    copied = 0
    for entry in source.iterdir():
        if entry.name == "logs":
            copied += _copy_entry(entry, state_stage / "logs")
            continue
        if entry.name == "chat":
            copied += _copy_entry(entry, state_stage / "chat")
            continue
        if entry.name == _LEGACY_DB or any(
            entry.name == f"{_LEGACY_DB}{suffix}" for suffix in _DB_SIDECARS
        ):
            continue
        copied += _copy_entry(entry, data_stage / entry.name)

    return copied + _copy_sqlite_inputs(source_db, state_stage)


def _rewrite_database_paths(db_path: Path, source: Path, data_dir: Path) -> int:
    changed = 0
    with sqlite3.connect(db_path) as connection:
        check = connection.execute("PRAGMA quick_check").fetchone()
        if check is None or check[0] != "ok":
            raise MigrationError(f"legacy database failed validation: {check}")
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "uploads" not in tables:
            rows = []
        else:
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(uploads)")
            }
            rows = (
                connection.execute("SELECT id, path FROM uploads").fetchall()
                if "id" in columns and "path" in columns
                else []
            )
        for upload_id, raw_path in rows:
            if not isinstance(raw_path, str):
                continue
            old_path = Path(raw_path).expanduser()
            if not old_path.is_absolute():
                continue
            try:
                relative = old_path.resolve().relative_to(source)
            except ValueError:
                continue
            new_path = data_dir / relative
            connection.execute(
                "UPDATE uploads SET path = ? WHERE id = ?",
                (str(new_path), upload_id),
            )
            changed += 1
        connection.commit()
        if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return changed


def _overlaps(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents


def _validate_roots(source: Path, data: Path, state: Path) -> None:
    if data == state:
        raise MigrationError("data and state destinations must be different directories")
    roots = (("source", source), ("data", data), ("state", state))
    for index, (left_name, left) in enumerate(roots):
        for right_name, right in roots[index + 1 :]:
            if _overlaps(left, right):
                raise MigrationError(
                    f"{left_name} and {right_name} roots may not overlap: {left} / {right}"
                )


def _expected_runtime_paths(data: Path, state: Path) -> dict[str, Path]:
    return {
        "DATA_DIR": data,
        "STATE_DIR": state,
        "DB_PATH": state / "kiyora.db",
        "INPUT_DIR": data / "inputs",
        "OUTPUT_DIR": data / "outputs",
        "RECIPES_FILE": data / "recipes.json",
        "CHAT_DIR": state / "chat",
    }


def _validate_runtime_destinations(
    data: Path,
    state: Path,
    *,
    legacy_config: bool,
) -> None:
    expected = _expected_runtime_paths(data, state)
    if legacy_config:
        env_names = {
            "DATA_DIR": "KIYORA_DATA_DIR",
            "STATE_DIR": "KIYORA_STATE_DIR",
            "DB_PATH": "KIYORA_DB_PATH",
            "INPUT_DIR": "KIYORA_INPUT_DIR",
            "OUTPUT_DIR": "KIYORA_OUTPUT_DIR",
            "RECIPES_FILE": "KIYORA_RECIPES",
            "CHAT_DIR": "KIYORA_CHAT_DIR",
        }
        for attribute, env_name in env_names.items():
            if os.getenv(env_name, "").strip():
                actual = Path(getattr(config, attribute)).resolve()
                if actual != expected[attribute]:
                    raise MigrationError(
                        f"{env_name} would override migrated {attribute}: "
                        f"{actual} != {expected[attribute]}"
                    )
        return
    for attribute, destination in expected.items():
        actual = Path(getattr(config, attribute)).resolve()
        if actual != destination:
            raise MigrationError(
                f"migration destination does not match runtime {attribute}: "
                f"{destination} != {actual}"
            )


def _legacy_path(value: str, source_file: Path) -> str:
    path = Path(value).expanduser()
    return str(path if path.is_absolute() else (source_file.parent / path).resolve())


def _legacy_values(source_file: Path) -> dict[str, str]:
    return {
        key: value
        for key, value in dotenv_values(source_file).items()
        if value is not None
    }


def _validate_legacy_layout(source_file: Path, source: Path) -> None:
    values = _legacy_values(source_file)
    expected = {
        "LOOM_DATA_DIR": source,
        "LOOM_DB_PATH": source / "loom.db",
        "LOOM_INPUT_DIR": source / "inputs",
        "LOOM_OUTPUT_DIR": source / "outputs",
        "LOOM_LOG_DIR": source / "logs",
        "LOOM_RECIPES": source / "recipes.json",
        "LOOM_CHAT_DIR": source / "chat",
    }
    for name, default in expected.items():
        raw = values.get(name)
        if raw in {None, ""}:
            continue
        configured = Path(_legacy_path(raw, source_file)).resolve()
        if configured != default:
            raise MigrationError(
                f"{name} points outside --source migration layout: "
                f"{configured} != {default}"
            )


def _toml_value(value: str, *, kind: str = "string") -> str:
    if kind == "integer":
        try:
            return str(int(value))
        except ValueError as exc:
            raise MigrationError(f"legacy config integer is invalid: {value}") from exc
    if kind == "boolean":
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return "true"
        if normalized in {"0", "false", "no", "off"}:
            return "false"
        raise MigrationError(f"legacy config boolean is invalid: {value}")
    return json.dumps(value)


def _legacy_config_document(
    source_file: Path,
    data_dir: Path,
    state_dir: Path,
) -> str:
    values = _legacy_values(source_file)
    sections: dict[str, dict[str, tuple[str, str]]] = {}

    def add(
        source: str,
        section: str,
        key: str,
        *,
        kind: str = "string",
        path_value: bool = False,
    ) -> None:
        value = values.get(source)
        if value in {None, ""}:
            return
        rendered = _legacy_path(value, source_file) if path_value else value
        sections.setdefault(section, {})[key] = (_toml_value(rendered, kind=kind), source)

    sections["paths"] = {
        "data_dir": (json.dumps(str(data_dir)), "migration"),
        "state_dir": (json.dumps(str(state_dir)), "migration"),
    }
    for key in (
        ("LOOM_HOST", "host", "string", False),
        ("LOOM_PORT", "port", "integer", False),
        ("LOOM_MAX_UPLOAD_MB", "max_upload_mb", "integer", False),
        ("LOOM_PUBLIC_URL", "public_url", "string", False),
    ):
        add(key[0], "server", key[1], kind=key[2], path_value=key[3])
    add("LOOM_COMFY_URL", "comfyui", "url")
    add(
        "LOOM_COMFY_INPUT_DIR",
        "comfyui",
        "input_dir",
        path_value=True,
    )
    add("LOOM_MODELS_DIR", "models", "directory", path_value=True)
    add("LOOM_LORA_REGISTRY", "models", "lora_registry", path_value=True)
    add("LOOM_LLM_URL", "llm", "url")
    add("LOOM_BACKENDS_FILE", "backends", "file", path_value=True)
    add("LOOM_INTAKE_TOKEN", "security", "intake_token")
    add("LOOM_UI_TOKEN", "security", "ui_token")
    add("LOOM_WEBHOOK_SECRET", "security", "webhook_secret")
    add(
        "LOOM_ALLOW_PRIVATE_CALLBACKS",
        "security",
        "allow_private_callbacks",
        kind="boolean",
    )
    add("LOOM_OPENCODE_BIN", "assistant", "opencode_bin", path_value=True)
    guide_model = values.get("LOOM_CHAT_MODEL_GUIDE")
    admin_model = values.get("LOOM_CHAT_MODEL_ADMIN") or values.get("LOOM_CHAT_MODEL")
    if guide_model:
        sections.setdefault("assistant", {})["model_guide"] = (
            _toml_value(guide_model),
            "LOOM_CHAT_MODEL_GUIDE",
        )
    if admin_model:
        sections.setdefault("assistant", {})["model_admin"] = (
            _toml_value(admin_model),
            "LOOM_CHAT_MODEL_ADMIN",
        )
    for name, target, kind, path_value in (
        ("LOOM_CHAT_VISION_MODEL", "vision_model", "string", False),
        ("LOOM_CHAT_AGENT_GUIDE", "agent_guide", "string", False),
        ("LOOM_CHAT_AGENT_ADMIN", "agent_admin", "string", False),
        ("LOOM_CHAT_AGENT_PROMPT", "agent_prompt", "string", False),
        ("LOOM_CHAT_TIMEOUT_S", "timeout_s", "integer", False),
        ("LOOM_CHAT_ADMIN", "admin", "boolean", False),
        ("LOOM_CHAT_SANDBOX", "sandbox", "string", False),
        ("LOOM_BWRAP_BIN", "bwrap_bin", "string", False),
        ("LOOM_CHAT_WORKSPACE", "workspace", "boolean", False),
        ("LOOM_CHAT_MAX_IMAGE_MB", "max_image_mb", "integer", False),
    ):
        add(name, "assistant", target, kind=kind, path_value=path_value)
    add("LOOM_TITLE_LLM", "features", "title_llm", kind="boolean")

    lines = ["# Migrated from a legacy Loom environment. Keep the source private.", ""]
    for section, entries in sections.items():
        if not entries:
            continue
        lines.append(f"[{section}]")
        for key, (value, _source) in entries.items():
            lines.append(f"{key} = {value}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _prepare_config(
    source: Path | None,
    destination: Path | None,
    data_dir: Path,
    state_dir: Path,
) -> tuple[str | None, bool]:
    if source is None:
        return None, False
    if destination is None:
        raise MigrationError("a config destination is required for legacy config")
    source_path = source.expanduser().resolve()
    if not source_path.is_file():
        raise MigrationError(f"legacy config file does not exist: {source_path}")
    document = _legacy_config_document(source_path, data_dir, state_dir)
    target = destination.expanduser().resolve()
    if target.exists():
        if target.is_symlink():
            raise MigrationError(f"config destination may not be a symlink: {target}")
        if target.read_text(encoding="utf-8") == document:
            if stat.S_IMODE(target.stat().st_mode) & 0o077:
                raise MigrationError(
                    f"converted config has broad permissions: {target}"
                )
            return document, True
        raise MigrationError(f"config destination already exists: {target}")
    return document, False


def _write_config(path: Path | None, document: str | None) -> bool:
    if path is None or document is None:
        return False
    if path.exists():
        if (
            not path.is_symlink()
            and path.read_text(encoding="utf-8") == document
            and not stat.S_IMODE(path.stat().st_mode) & 0o077
        ):
            return False
        raise MigrationError(
            f"config destination changed or has unsafe permissions: {path}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor = -1
            handle.write(document)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    return True


def _remove_empty_root(root: Path) -> Path | None:
    if not root.exists():
        return None
    if _files_below(root):
        raise MigrationError(f"destination is not empty: {root}")
    backup = root.with_name(f".{root.name}.empty-{uuid.uuid4().hex}")
    root.rename(backup)
    return backup


def _commit_staged(
    staged: list[tuple[Path, Path]],
) -> None:
    backups: list[tuple[Path, Path]] = []
    committed: list[Path] = []
    try:
        for stage, destination in staged:
            backup = _remove_empty_root(destination)
            if backup is not None:
                backups.append((backup, destination))
            destination.parent.mkdir(parents=True, exist_ok=True)
            stage.rename(destination)
            committed.append(destination)
    except Exception:
        for destination in reversed(committed):
            if destination.exists():
                shutil.rmtree(destination)
        for backup, destination in reversed(backups):
            if not destination.exists() and backup.exists():
                backup.rename(destination)
        raise
    else:
        for backup, _destination in backups:
            shutil.rmtree(backup)


def migrate_legacy_data(
    source: str | Path,
    *,
    data_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    legacy_config: str | Path | None = None,
    config_file: str | Path | None = None,
) -> MigrationResult:
    source_path = Path(source).expanduser().resolve()
    data_path = Path(data_dir or config.DATA_DIR).expanduser().resolve()
    state_path = Path(state_dir or config.STATE_DIR).expanduser().resolve()
    if not source_path.is_dir():
        raise MigrationError(f"legacy data directory does not exist: {source_path}")
    _validate_roots(source_path, data_path, state_path)
    legacy_db = source_path / _LEGACY_DB
    if not legacy_db.is_file():
        raise MigrationError(f"legacy database not found: {legacy_db}")

    sqlite_fingerprint = _fingerprint_sqlite(legacy_db)
    source_digest = sqlite_fingerprint[_LEGACY_DB]
    config_path = Path(config_file or config.CONFIG_FILE).expanduser().resolve()
    legacy_config_path = (
        Path(legacy_config).expanduser().resolve()
        if legacy_config is not None
        else None
    )
    if legacy_config_path is not None:
        if not legacy_config_path.is_file():
            raise MigrationError(
                f"legacy config file does not exist: {legacy_config_path}"
            )
        _validate_legacy_layout(legacy_config_path, source_path)
    config_document, config_already_present = _prepare_config(
        legacy_config_path,
        config_path if legacy_config is not None else None,
        data_path,
        state_path,
    )
    _validate_runtime_destinations(
        data_path,
        state_path,
        legacy_config=legacy_config is not None,
    )
    if legacy_config is not None and config_path != config.CONFIG_FILE.resolve():
        raise MigrationError(
            f"converted config does not match the runtime config file: "
            f"{config_path} != {config.CONFIG_FILE.resolve()}"
        )
    marker = state_path / MARKER_NAME
    if marker.exists():
        previous = _read_marker(marker)
        target_db = state_path / "kiyora.db"
        expected_data = previous.get("data_entries")
        expected_state = previous.get("state_entries")
        if (
            previous.get("source") == str(source_path)
            and previous.get("sqlite_sha256") == sqlite_fingerprint
            and previous.get("data_dir") == str(data_path)
            and previous.get("state_dir") == str(state_path)
            and data_path.is_dir()
            and state_path.is_dir()
            and target_db.is_file()
            and isinstance(expected_data, list)
            and isinstance(expected_state, list)
            and all((data_path / str(entry)).exists() for entry in expected_data)
            and all((state_path / str(entry)).exists() for entry in expected_state)
        ):
            config_written = _write_config(config_path, config_document)
            return MigrationResult(
                source=str(source_path),
                data_dir=str(data_path),
                state_dir=str(state_path),
                db_path=str(target_db),
                files_copied=0,
                already_migrated=True,
                config_path=str(config_path) if config_document else None,
                config_written=config_written,
            )
        raise MigrationError(
            f"destination was migrated from different legacy data: {state_path}"
        )

    for destination in (data_path, state_path):
        if _files_below(destination):
            raise MigrationError(f"destination is not empty: {destination}")

    data_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    data_stage = Path(
        tempfile.mkdtemp(prefix=f".{data_path.name}-migration-", dir=data_path.parent)
    )
    state_stage = Path(
        tempfile.mkdtemp(prefix=f".{state_path.name}-migration-", dir=state_path.parent)
    )
    try:
        files_copied = _stage(source_path, data_stage, state_stage, legacy_db)
        _rewrite_database_paths(
            state_stage / "kiyora.db",
            source_path,
            data_path,
        )
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = state_stage / f"kiyora.db{suffix}"
            if sidecar.exists():
                sidecar.unlink()
        data_entries = sorted(
            path.relative_to(data_stage).as_posix()
            for path in _files_below(data_stage)
        )
        state_entries = sorted(
            path.relative_to(state_stage).as_posix()
            for path in _files_below(state_stage)
        )
        metadata = {
            "version": 1,
            "source": str(source_path),
            "database_sha256": source_digest,
            "sqlite_sha256": sqlite_fingerprint,
            "data_dir": str(data_path),
            "state_dir": str(state_path),
            "data_entries": data_entries,
            "state_entries": state_entries,
        }
        (state_stage / MARKER_NAME).write_text(
            json.dumps(metadata, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        config_written = _write_config(config_path, config_document)
        try:
            _commit_staged(
                [
                    (data_stage, data_path),
                    (state_stage, state_path),
                ]
            )
        except Exception:
            if config_written:
                config_path.unlink(missing_ok=True)
            raise
    finally:
        if data_stage.exists():
            shutil.rmtree(data_stage)
        if state_stage.exists():
            shutil.rmtree(state_stage)

    return MigrationResult(
        source=str(source_path),
        data_dir=str(data_path),
        state_dir=str(state_path),
        db_path=str(state_path / "kiyora.db"),
        files_copied=files_copied,
        already_migrated=False,
        config_path=str(config_path) if config_document else None,
        config_written=config_written if not config_already_present else False,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Copy a legacy Loom data directory into Kiyora's XDG roots."
    )
    parser.add_argument("--source", required=True, help="legacy data directory")
    parser.add_argument("--data-dir", default=str(config.DATA_DIR))
    parser.add_argument("--state-dir", default=str(config.STATE_DIR))
    parser.add_argument("--legacy-config", help="legacy .env file to convert")
    parser.add_argument("--config-file", default=str(config.CONFIG_FILE))
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = migrate_legacy_data(
            args.source,
            data_dir=args.data_dir,
            state_dir=args.state_dir,
            legacy_config=args.legacy_config,
            config_file=args.config_file,
        )
    except MigrationError as exc:
        raise SystemExit(f"migration refused: {exc}") from exc
    print(json.dumps(asdict(result), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
