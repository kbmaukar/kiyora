"""Land a Kira workspace branch into the real Kiyora repository.

A Workspace chat commits on ``kira/<session>`` inside a private clone. The clone has
no remote, so the branch never leaves the machine: this command fetches it into
the real repository, prints the diffstat and leaves the merge to the owner.

Usage:
    kiyora kira list
    kiyora kira land <session-id-or-clone-path> [--merge] [--force]

``kiyora-wsl lumi ...`` remains an accepted legacy invocation.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from . import config, sandbox


class LandError(RuntimeError):
    """The branch could not be fetched safely."""


def _git(args: list[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise LandError(f"git {' '.join(args)} failed: {detail[-1] if detail else 'unknown error'}")
    return result


def _clean(path: Path) -> bool:
    return not _git(["status", "--porcelain"], path).stdout.strip()


def resolve_clone(ref: str) -> Path:
    """Accept a clone path, a session id, or a unique workspace prefix."""
    direct = Path(ref).expanduser()
    if direct.is_dir() and (direct / ".git").is_dir():
        return direct.resolve()

    root = sandbox.workspace_root()
    candidate = sandbox.workspace_dir(ref)
    if candidate.is_dir():
        return candidate.resolve()

    if root.is_dir():
        matches = [
            path for path in root.iterdir()
            if path.is_dir() and not path.name.startswith(".staging-")
            and (ref in path.name or ref in _branch(path))
        ]
        if len(matches) == 1:
            return matches[0].resolve()
        if len(matches) > 1:
            names = ", ".join(sorted(path.name for path in matches))
            raise LandError(f"ambiguous workspace: {names}")

    raise LandError(
        f"no workspace for {ref!r} under {root}. Try `kiyora kira list`."
    )


def _branch(clone: Path) -> str:
    result = _git(["branch", "--show-current"], clone, check=False)
    return result.stdout.strip()


def list_workspaces() -> int:
    root = sandbox.workspace_root()
    if not root.is_dir():
        print("No Kira workspaces.")
        return 0
    rows = []
    for path in sorted(root.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
        if not path.is_dir() or path.name.startswith(".staging-"):
            continue
        branch = _branch(path)
        state = "clean" if _clean(path) else "uncommitted"
        age = max(0, int((time.time() - path.stat().st_mtime) / 3600))
        rows.append((path.name, branch or "-", state, f"{age}h"))
    if not rows:
        print("No Kira workspaces.")
        return 0
    width = max(len(row[0]) for row in rows)
    print(f"{'WORKSPACE'.ljust(width)}  BRANCH  STATE  AGE")
    for name, branch, state, age in rows:
        print(f"{name.ljust(width)}  {branch}  {state}  {age}")
    return 0


def land(ref: str, *, merge: bool = False, force: bool = False) -> int:
    clone = resolve_clone(ref)
    branch = _branch(clone)
    if not branch.startswith(("kira/", "lumi/")):
        raise LandError(
            f"{clone} is on {branch or 'no branch'}, not a kira/ or legacy lumi/ branch"
        )
    if not _clean(clone):
        raise LandError(
            f"{clone} has uncommitted changes. Ask Kira to commit them first; "
            "landing only moves committed work."
        )

    repo = config.BASE_DIR
    if not _clean(repo) and not force:
        raise LandError(
            "the real repository has uncommitted changes. Commit or stash them, "
            "or pass --force if you know the fetch cannot collide."
        )

    here = _git(["rev-parse", branch], clone).stdout.strip()
    exists = _git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        repo,
        check=False,
    )
    if exists.returncode == 0:
        there = _git(["rev-parse", branch], repo).stdout.strip()
        if there == here:
            print(f"{branch} is already up to date in the real repository.")
        elif not force:
            raise LandError(
                f"branch {branch} already exists at {there[:8]} in the real "
                "repository. Rebase it, or pass --force to replace it."
            )

    refspec = f"{'+' if force else ''}{branch}:refs/heads/{branch}"
    _git(["fetch", str(clone), refspec], repo)
    print(f"Fetched {branch} from {clone}")

    stat = _git(["diff", "--stat", f"HEAD...{branch}"], repo, check=False).stdout.strip()
    if stat:
        print(stat)
    else:
        print("No changes against HEAD.")

    if merge:
        _git(["merge", "--ff-only", branch], repo)
        print(f"Merged {branch} fast-forward.")
    else:
        print(f"Review:  git diff HEAD...{branch}")
        print(f"Merge:   git merge --ff-only {branch}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kiyora kira",
        description="List or land Kira workspace branches.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show workspaces, branches and dirty state")
    land_parser = sub.add_parser("land", help="fetch a workspace branch into the repo")
    land_parser.add_argument("ref", help="session id, workspace prefix or clone path")
    land_parser.add_argument("--merge", action="store_true", help="fast-forward after fetching")
    land_parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing branch / ignore a dirty real repo",
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            return list_workspaces()
        return land(args.ref, merge=args.merge, force=args.force)
    except LandError as exc:
        print(f"kiyora kira: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
