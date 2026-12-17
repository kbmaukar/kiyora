"""Lightweight host resource sampling for the UI.

Reads the GPU through ``nvidia-smi`` and memory through ``/proc/meminfo``.
Values are cached for a couple of seconds so the UI can poll without spawning
a process on every request.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

GPU_FIELDS = (
    "name,utilization.gpu,memory.used,memory.total,"
    "temperature.gpu,power.draw,clocks.sm"
)

CACHE_TTL = 2.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "data": None}


def _number(raw: Any) -> float | None:
    """nvidia-smi emits units ('29 %', '1581 MiB', '840 MHz') or '[N/A]'."""
    match = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(raw))
    return float(match.group(1)) if match else None


def parse_gpu_line(line: str) -> dict[str, Any] | None:
    """Parse one ``nvidia-smi --format=csv,noheader`` row."""
    parts = [part.strip() for part in line.strip().split(",")]
    if len(parts) < 5:
        return None
    util = _number(parts[1])
    used = _number(parts[2])
    total = _number(parts[3])
    if used is None or total is None:
        return None

    def as_int(value: float | None) -> int | None:
        return round(value) if value is not None else None

    return {
        "name": parts[0],
        "util_pct": as_int(util),
        "vram_used_mb": as_int(used),
        "vram_total_mb": as_int(total),
        "temp_c": as_int(_number(parts[4])) if len(parts) > 4 else None,
        "power_w": _number(parts[5]) if len(parts) > 5 else None,
        "clock_mhz": as_int(_number(parts[6])) if len(parts) > 6 else None,
    }


def gpu_snapshot() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={GPU_FIELDS}", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    return parse_gpu_line(lines[0])


def memory_snapshot(path: str | Path = "/proc/meminfo") -> dict[str, Any]:
    """Return RAM and swap totals in MiB, treating MemAvailable as free."""
    info: dict[str, int] = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            bits = rest.strip().split()
            if bits and bits[0].isdigit():
                info[key] = int(bits[0])
    except OSError:
        info = {}

    total = info.get("MemTotal", 0) / 1024
    available = info.get("MemAvailable", info.get("MemFree", 0)) / 1024
    used = max(0.0, total - available)
    swap_total = info.get("SwapTotal", 0) / 1024
    swap_used = max(0.0, swap_total - info.get("SwapFree", 0) / 1024)
    return {
        "total_mb": round(total),
        "used_mb": round(used),
        "available_mb": round(available),
        "used_pct": round(100 * used / total, 1) if total else 0.0,
        "swap_total_mb": round(swap_total),
        "swap_used_mb": round(swap_used),
    }


def disk_snapshot(path: str | Path) -> dict[str, int] | None:
    """Return byte capacity for a writable or nearest existing destination."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
    }


def _cpu_snapshot() -> dict[str, Any]:
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = None
    return {
        "cores": os.cpu_count() or 1,
        "load_1m": round(load1, 2) if load1 is not None else None,
        "load_5m": round(load5, 2) if load5 is not None else None,
        "load_15m": round(load15, 2) if load15 is not None else None,
    }


def snapshot(*, ttl: float = CACHE_TTL) -> dict[str, Any]:
    now = time.monotonic()
    with _lock:
        cached = _cache["data"]
        if cached is not None and now - _cache["at"] < ttl:
            return cached
        data = {
            "gpu": gpu_snapshot(),
            "ram": memory_snapshot(),
            "cpu": _cpu_snapshot(),
            "sampled_at": time.time(),
        }
        _cache["at"] = now
        _cache["data"] = data
        return data
