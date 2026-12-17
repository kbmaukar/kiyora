from __future__ import annotations

import os
import subprocess
from pathlib import Path


def parse_linux_stat(record: str) -> dict[str, str] | None:
    stripped = record.strip()
    open_paren = stripped.find("(")
    close_paren = stripped.rfind(")")
    if open_paren < 1 or close_paren <= open_paren:
        return None
    pid = stripped[:open_paren].strip()
    remainder = stripped[close_paren + 1 :].split()
    if not pid.isdigit() or len(remainder) < 20:
        return None
    return {
        "pid": pid,
        "comm": stripped[open_paren + 1 : close_paren],
        "state": remainder[0],
        "start_id": remainder[19],
    }


def linux_stat(pid: int) -> dict[str, str] | None:
    try:
        record = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return parse_linux_stat(record)


def process_state(pid: int) -> str | None:
    stat = linux_stat(pid)
    if stat is not None:
        return stat["state"]
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            check=False,
        )
        value = result.stdout.strip()
        return value[0] if result.returncode == 0 and value else None
    except OSError:
        return None


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    try:
        waited, _status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            return False
    except (ChildProcessError, ProcessLookupError):
        pass
    return process_state(pid) != "Z"
