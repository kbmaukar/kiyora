from __future__ import annotations

import argparse
import json
import stat
import subprocess
import tarfile
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

MODEL_EXTENSIONS = {
    ".bin",
    ".ckpt",
    ".gguf",
    ".pt",
    ".pth",
    ".safetensors",
}
SAMPLE_EXTENSIONS = {
    ".gif",
    ".jpeg",
    ".jpg",
    ".mp4",
    ".mov",
    ".png",
    ".webm",
    ".webp",
}
PRIVATE_SEGMENTS = {
    "credentials",
    "data",
    "inputs",
    "logs",
    "outputs",
    "personal",
    "private",
    "secrets",
}
PRIVATE_NAMES = {"backends.json", "kiyora.toml", ".env"}


@dataclass(frozen=True)
class PreflightFinding:
    scope: str
    code: str
    message: str
    path: str | None = None
    severity: str = "error"
    count: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReleasePreflightPolicy:
    approved_samples: frozenset[str] = field(default_factory=frozenset)
    approved_model_artifacts: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class ReleasePreflight:
    root: str
    history_ref: str | None
    blockers: tuple[PreflightFinding, ...]
    warnings: tuple[PreflightFinding, ...]
    evidence: dict[str, Any]

    @property
    def ok(self) -> bool:
        return not self.blockers

    @property
    def qualified(self) -> bool:
        return (
            self.ok
            and self.evidence.get("wheel_files") is not None
            and self.evidence.get("sdist_files") is not None
            and self.evidence.get("history") is not None
            and bool(self.evidence.get("history", {}).get("qualified"))
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "qualified": self.qualified,
            "root": self.root,
            "history_ref": self.history_ref,
            "blockers": [item.as_dict() for item in self.blockers],
            "warnings": [item.as_dict() for item in self.warnings],
            "evidence": self.evidence,
        }


class ReleasePreflightError(RuntimeError):
    pass


def run_release_preflight(
    root: str | Path,
    *,
    wheel: str | Path | None = None,
    sdist: str | Path | None = None,
    history_ref: str | None = None,
    policy: ReleasePreflightPolicy | None = None,
    overlay_root: str | Path | None = None,
) -> ReleasePreflight:
    candidate = _repository_root(root)
    selected_policy = policy or ReleasePreflightPolicy()
    findings: list[PreflightFinding] = []
    warnings: list[PreflightFinding] = []
    evidence: dict[str, Any] = {
        "tracked_files": 0,
        "wheel_files": None,
        "sdist_files": None,
        "history": None,
        "overlay": None,
    }

    tracked = _git_tracked(candidate)
    evidence["tracked_files"] = len(tracked)
    _scan_paths(
        tracked,
        scope="tracked_tree",
        policy=selected_policy,
        findings=findings,
    )
    _metadata_warnings(candidate, warnings)

    artifact_paths = {
        label: Path(archive).resolve()
        for label, archive in (("wheel", wheel), ("sdist", sdist))
        if archive is not None
    }
    if (
        len(artifact_paths) == 2
        and artifact_paths["wheel"] == artifact_paths["sdist"]
    ):
        findings.append(PreflightFinding(
            scope="artifacts",
            code="ARCHIVE_SURFACES_NOT_DISTINCT",
            message="Wheel and sdist must be distinct archives.",
        ))

    for label, archive in (("wheel", wheel), ("sdist", sdist)):
        if archive is None:
            warnings.append(PreflightFinding(
                scope=label,
                code="ARTIFACT_NOT_SUPPLIED",
                message=f"No {label} archive was supplied for preflight.",
                severity="warning",
            ))
            continue
        archive_path = Path(archive).resolve()
        try:
            names = _archive_names(archive_path, label=label)
        except ReleasePreflightError:
            evidence[f"{label}_files"] = None
            findings.append(PreflightFinding(
                scope=label,
                code=f"{label.upper()}_INVALID",
                message=f"{label.title()} surface could not be validated safely.",
            ))
            continue
        evidence[f"{label}_files"] = len(names)
        _scan_paths(
            names,
            scope=label,
            policy=selected_policy,
            findings=findings,
            archive=True,
        )

    safe_history_ref: str | None = None
    if history_ref:
        try:
            history = _git_history_paths(candidate, history_ref)
            evidence["history"] = history["evidence"]
            safe_history_ref = str(history["evidence"]["ref"])
            if not history["evidence"]["qualified"]:
                code = str(history["evidence"]["reason_code"])
                findings.append(PreflightFinding(
                    scope="history",
                    code=code,
                    message=(
                        "Supplied history ref does not fully qualify the "
                        "tracked candidate."
                    ),
                ))
            _scan_paths(
                history["paths"],
                scope="history",
                policy=selected_policy,
                findings=findings,
                redact_private=True,
            )
        except ReleasePreflightError:
            evidence["history"] = {
                "ref": None,
                "paths": 0,
                "qualified": False,
                "reason_code": "HISTORY_INVALID",
            }
            findings.append(PreflightFinding(
                scope="history",
                code="HISTORY_INVALID",
                message="Git history ref could not be validated.",
            ))
    else:
        warnings.append(PreflightFinding(
            scope="history",
            code="HISTORY_REF_NOT_SUPPLIED",
            message="No git history ref was supplied; the audit is unqualified.",
            severity="warning",
        ))

    if overlay_root:
        overlay_result = _overlay_smoke(Path(overlay_root))
        evidence["overlay"] = overlay_result
        if not overlay_result["ok"]:
            findings.append(PreflightFinding(
                scope="overlay",
                code="SYNTHETIC_OVERLAY_INVALID",
                message=overlay_result["error"] or "Synthetic overlay is invalid.",
            ))

    return ReleasePreflight(
        root=str(candidate),
        history_ref=safe_history_ref,
        blockers=tuple(_deduplicate(findings)),
        warnings=tuple(_deduplicate(warnings)),
        evidence=evidence,
    )


def _git_tracked(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ReleasePreflightError(
            "Candidate root is not a readable git worktree."
        )
    return sorted(
        item.decode("utf-8", errors="replace")
        for item in result.stdout.split(b"\0")
        if item
    )


def _git_history_paths(root: Path, ref: str) -> dict[str, Any]:
    ref_result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        check=False,
        capture_output=True,
        text=True,
    )
    if ref_result.returncode != 0:
        raise ReleasePreflightError(f"Git history ref is not a commit: {ref}")
    shallow = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-shallow-repository"],
        check=False,
        capture_output=True,
        text=True,
    )
    if shallow.returncode != 0:
        raise ReleasePreflightError("Could not determine repository depth.")
    ref_commit = ref_result.stdout.strip()
    ref_tree_result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", f"{ref_commit}^{{tree}}"],
        check=False,
        capture_output=True,
        text=True,
    )
    candidate_tree_result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
        check=False,
        capture_output=True,
        text=True,
    )
    if ref_tree_result.returncode != 0 or candidate_tree_result.returncode != 0:
        raise ReleasePreflightError("Could not resolve candidate/ref trees.")
    candidate_dirty = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
        check=False,
        capture_output=True,
        text=True,
    )
    reason_code = None
    if shallow.stdout.strip() == "true":
        reason_code = "HISTORY_SHALLOW"
    if candidate_dirty.returncode != 0:
        raise ReleasePreflightError("Could not determine tracked-tree cleanliness.")
    if candidate_dirty.stdout:
        reason_code = "CANDIDATE_TREE_DIRTY"
    elif ref_tree_result.stdout.strip() != candidate_tree_result.stdout.strip():
        reason_code = "HISTORY_TREE_MISMATCH"
    result = subprocess.run(
        ["git", "-C", str(root), "rev-list", ref_commit],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ReleasePreflightError("Verified git commit is unavailable.")
    paths: set[str] = set()
    for commit in result.stdout.splitlines():
        tree = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-tree",
                "-rz",
                "--full-tree",
                "--name-only",
                commit,
            ],
            check=False,
            capture_output=True,
        )
        if tree.returncode != 0:
            raise ReleasePreflightError(
                f"Could not enumerate reachable tree for commit {commit}"
            )
        paths.update(
            item.decode("utf-8", errors="surrogateescape")
            for item in tree.stdout.split(b"\0")
            if item
        )
    path_list = sorted(set(paths))
    return {
        "paths": path_list,
        "evidence": {
            "ref": ref_commit,
            "paths": len(path_list),
            "qualified": reason_code is None,
            "shallow": shallow.stdout.strip() == "true",
            "tree_match": (
                ref_tree_result.stdout.strip()
                == candidate_tree_result.stdout.strip()
            ),
            "tracked_clean": not bool(candidate_dirty.stdout),
            "reason_code": reason_code,
        },
    }


def _repository_root(root: str | Path) -> Path:
    requested = Path(root).resolve()
    result = subprocess.run(
        ["git", "-C", str(requested), "rev-parse", "--show-toplevel"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ReleasePreflightError(
            "Candidate root is not a readable git worktree."
        )
    actual = Path(result.stdout.strip()).resolve()
    if requested != actual:
        raise ReleasePreflightError(
            "Candidate root must be the repository top-level."
        )
    return actual


def _archive_names(path: Path, *, label: str) -> list[str]:
    if not path.is_file():
        raise ReleasePreflightError(f"Archive is missing: {path}")
    if label == "wheel":
        if not path.name.endswith(".whl") or not zipfile.is_zipfile(path):
            raise ReleasePreflightError(
                "Wheel surface is not a valid ZIP wheel archive."
            )
        try:
            with zipfile.ZipFile(path) as archive:
                names = []
                for info in archive.infolist():
                    mode = info.external_attr >> 16
                    file_type = stat.S_IFMT(mode)
                    if file_type == stat.S_IFLNK:
                        raise ReleasePreflightError(
                            "Wheel contains an unsupported symlink entry."
                        )
                    if file_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                        raise ReleasePreflightError(
                            "Wheel contains an unsupported special entry."
                        )
                    if info.is_dir():
                        names.append(info.filename + ".")
                    else:
                        names.append(info.filename)
                result = sorted(names)
                _validate_wheel_names(result)
                return result
        except (zipfile.BadZipFile, OSError, EOFError) as exc:
            raise ReleasePreflightError(
                "Wheel archive could not be read safely."
            ) from exc
    if label == "sdist":
        if not (
            path.name.endswith(".tar.gz")
            or path.name.endswith(".tgz")
        ):
            raise ReleasePreflightError(
                "Sdist surface is not a valid tar source archive."
            )
        try:
            with tarfile.open(path, "r:*") as archive:
                names = []
                for member in archive.getmembers():
                    if not (member.isfile() or member.isdir()):
                        raise ReleasePreflightError(
                            "Source archive contains an unsupported link or "
                            "special entry."
                        )
                    names.append(
                        member.name + ("/" if member.isdir() else "")
                    )
                result = sorted(names)
                _validate_sdist_names(result)
                return result
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise ReleasePreflightError(
                "Sdist archive could not be read safely."
            ) from exc
    raise ReleasePreflightError("Unknown archive surface.")


def _validate_wheel_names(names: list[str]) -> None:
    regular = [
        name for name in names
        if name and not name.endswith("/")
    ]
    metadata = [
        name for name in regular
        if ".dist-info/METADATA" in name
    ]
    wheel_metadata = [
        name for name in regular
        if ".dist-info/WHEEL" in name
    ]
    payload = [
        name for name in regular
        if ".dist-info/" not in name
    ]
    if len(metadata) != 1 or len(wheel_metadata) != 1 or not payload:
        raise ReleasePreflightError(
            "Wheel lacks one METADATA file, one WHEEL file, or regular payload."
        )


def _validate_sdist_names(names: list[str]) -> None:
    regular = [
        name for name in names
        if name and not name.endswith("/")
    ]
    roots = {
        PurePosixPath(name).parts[0]
        for name in regular
        if PurePosixPath(name).parts
    }
    if len(roots) != 1:
        raise ReleasePreflightError(
            "Sdist must contain exactly one archive root."
        )
    root = next(iter(roots))
    payload = [
        name for name in regular
        if not name.endswith("/PKG-INFO")
    ]
    if f"{root}/PKG-INFO" not in regular or not payload:
        raise ReleasePreflightError(
            "Sdist lacks PKG-INFO or a regular package payload."
        )


def _scan_paths(
    raw_paths: list[str],
    *,
    scope: str,
    policy: ReleasePreflightPolicy,
    findings: list[PreflightFinding],
    archive: bool = False,
    redact_private: bool = False,
) -> None:
    approved_samples = _normalized_policy_paths(policy.approved_samples)
    approved_models = _normalized_policy_paths(policy.approved_model_artifacts)
    for raw in raw_paths:
        normalized = _normalized_archive_path(raw, archive=archive)
        if normalized is None:
            findings.append(PreflightFinding(
                scope=scope,
                code="UNSAFE_ARCHIVE_PATH",
                message="Archive contains an absolute or escaping path.",
                path="[redacted]",
            ))
            continue
        kind = _forbidden_kind(normalized)
        if kind is None:
            continue
        if kind == "sample":
            if normalized in approved_samples:
                continue
            code = "UNAPPROVED_SAMPLE_ASSET"
            message = "A sample media asset lacks explicit release approval."
            path = normalized
        elif kind == "model":
            if normalized in approved_models:
                continue
            code = "MODEL_ARTIFACT_PRESENT"
            message = "A model-weight artifact is present in the release surface."
            path = normalized
        else:
            code = "RUNTIME_OR_PRIVATE_FILE"
            message = "Runtime/private state is present in the release surface."
            path = "[redacted]"
        findings.append(PreflightFinding(
            scope=scope,
            code=code,
            message=message,
            path=path,
        ))


def _normalized_archive_path(value: str, *, archive: bool) -> str | None:
    text = value.replace("\\", "/")
    if archive and text.endswith("/"):
        text = text[:-1]
    path = PurePosixPath(text)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return None
    parts = list(path.parts)
    if archive and parts and parts[0].endswith((".dist-info", ".egg-info")):
        return path.as_posix()
    if archive and len(parts) > 1 and "/" not in parts[0] and parts[0].startswith("kiyora-"):
        parts = parts[1:]
    if parts[:2] == ["app", "resources"]:
        parts = parts[2:]
    candidate = "/".join(parts)
    return candidate or None


def _normalized_policy_paths(values: frozenset[str]) -> frozenset[str]:
    result = set()
    for value in values:
        normalized = _normalized_archive_path(value, archive=False)
        if normalized is not None:
            result.add(normalized)
    return frozenset(result)


def _forbidden_kind(path: str) -> str | None:
    candidate = PurePosixPath(path)
    parts = candidate.parts
    lower_parts = {part.lower() for part in parts}
    name = candidate.name.lower()
    if (
        lower_parts & PRIVATE_SEGMENTS
        or any(
            part.lower().startswith(("private-", "personal-", "secret-"))
            for part in parts
        )
        or name in PRIVATE_NAMES
        or name.endswith((".db", ".sqlite", ".sqlite3"))
        or any(part.startswith("private-overlay") for part in parts)
        or (name == "overlay.json" and parts and parts[0] != "app")
    ):
        return "private"
    if candidate.suffix.lower() in MODEL_EXTENSIONS:
        return "model"
    if (
        candidate.suffix.lower() in SAMPLE_EXTENSIONS
        and (
            "samples" in lower_parts
            or (parts and parts[0] == "studio" and "samples" in lower_parts)
        )
    ):
        return "sample"
    return None


def _metadata_warnings(
    root: Path,
    warnings: list[PreflightFinding],
) -> None:
    registry = root / "loras" / "registry.json"
    if not registry.is_file():
        return
    try:
        payload = json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        warnings.append(PreflightFinding(
            scope="tracked_tree",
            code="OPTIONAL_METADATA_UNREADABLE",
            message="LoRA catalogue metadata could not be summarized.",
            severity="warning",
        ))
        return
    entries = payload.get("loras") or []
    if not isinstance(entries, list):
        return
    missing_revision = sum(
        1 for item in entries
        if isinstance(item, dict) and not item.get("revision")
    )
    missing_sha = sum(
        1 for item in entries
        if isinstance(item, dict) and not item.get("sha256")
    )
    if missing_revision:
        warnings.append(PreflightFinding(
            scope="tracked_tree",
            code="OPTIONAL_LORA_REVISION_UNRESOLVED",
            message="Optional LoRA revision metadata is unresolved.",
            count=missing_revision,
            severity="warning",
        ))
    if missing_sha:
        warnings.append(PreflightFinding(
            scope="tracked_tree",
            code="OPTIONAL_LORA_SHA_UNRESOLVED",
            message="Optional LoRA SHA metadata is unresolved.",
            count=missing_sha,
            severity="warning",
        ))


def _overlay_smoke(root: Path) -> dict[str, Any]:
    try:
        from . import overlays

        overlay = overlays.load_overlay(root)
    except Exception:
        return {
            "ok": False,
            "id": None,
            "error": "Synthetic overlay validation failed.",
        }
    return {
        "ok": True,
        "id": overlay.id,
        "error": None,
    }


def _deduplicate(
    findings: list[PreflightFinding],
) -> list[PreflightFinding]:
    seen: set[tuple[Any, ...]] = set()
    result = []
    for item in findings:
        key = (
            item.scope,
            item.code,
            item.path,
            item.count,
            item.message,
        )
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kiyora-release-preflight",
        description="Offline audit of a Kiyora release candidate tree and archives.",
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--wheel")
    parser.add_argument("--sdist")
    parser.add_argument("--history-ref")
    parser.add_argument("--approved-sample", action="append", default=[])
    parser.add_argument("--approved-model-artifact", action="append", default=[])
    parser.add_argument("--overlay-root")
    args = parser.parse_args(argv)
    try:
        report = run_release_preflight(
            args.root,
            wheel=args.wheel,
            sdist=args.sdist,
            history_ref=args.history_ref,
            overlay_root=args.overlay_root,
            policy=ReleasePreflightPolicy(
                approved_samples=frozenset(args.approved_sample),
                approved_model_artifacts=frozenset(args.approved_model_artifact),
            ),
        )
    except ReleasePreflightError:
        print(json.dumps({
            "ok": False,
            "qualified": False,
            "error": {
                "code": "PREFLIGHT_INPUT_INVALID",
                "message": "Preflight input could not be validated safely.",
            },
        }, indent=2))
        return 1
    print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False))
    return 0 if report.qualified else 1


if __name__ == "__main__":
    raise SystemExit(main())
