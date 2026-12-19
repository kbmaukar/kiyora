from __future__ import annotations

from app import sysmon


def test_parse_gpu_line():
    row = sysmon.parse_gpu_line(
        "NVIDIA GeForce RTX 4060, 78 %, 7914 MiB, 8188 MiB, 54, [N/A], 2775 MHz"
    )
    assert row is not None
    assert row["name"] == "NVIDIA GeForce RTX 4060"
    assert row["util_pct"] == 78
    assert row["vram_used_mb"] == 7914
    assert row["vram_total_mb"] == 8188
    assert row["temp_c"] == 54
    assert row["power_w"] is None
    assert row["clock_mhz"] == 2775


def test_parse_gpu_line_rejects_noise():
    assert sysmon.parse_gpu_line("") is None
    assert sysmon.parse_gpu_line("not a gpu") is None


def test_memory_snapshot(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "\n".join(
            [
                "MemTotal:       20480000 kB",
                "MemFree:         1024000 kB",
                "MemAvailable:    5120000 kB",
                "SwapTotal:       8192000 kB",
                "SwapFree:        4096000 kB",
            ]
        ),
        encoding="utf-8",
    )
    ram = sysmon.memory_snapshot(meminfo)
    assert ram["total_mb"] == 20000
    assert ram["used_mb"] == 15000
    assert ram["available_mb"] == 5000
    assert ram["used_pct"] == 75.0
    assert ram["swap_total_mb"] == 8000
    assert ram["swap_used_mb"] == 4000


def test_snapshot_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(sysmon.shutil, "which", lambda _: None)
    monkeypatch.setattr(sysmon, "memory_snapshot", lambda *a, **k: {
        "total_mb": 1000, "used_mb": 250, "available_mb": 750,
        "used_pct": 25.0, "swap_total_mb": 0, "swap_used_mb": 0,
    })
    data = sysmon.snapshot(ttl=0)
    assert data["gpu"] is None
    assert data["ram"]["used_mb"] == 250
    assert data["cpu"]["cores"] >= 1
    assert "sampled_at" in data


def test_system_endpoint(temp_db_for_api, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main.sysmon, "snapshot", lambda: {
        "gpu": {"name": "RTX 4060", "util_pct": 80, "vram_used_mb": 7000,
                "vram_total_mb": 8188, "temp_c": 60, "power_w": 100.0,
                "clock_mhz": 2700},
        "ram": {"total_mb": 20000, "used_mb": 15000, "available_mb": 5000,
                "used_pct": 75.0, "swap_total_mb": 0, "swap_used_mb": 0},
        "cpu": {"cores": 8, "load_1m": 1.2, "load_5m": 1.0, "load_15m": 0.9},
        "sampled_at": 0,
    })
    with TestClient(main.app) as client:
        response = client.get("/api/system")
    assert response.status_code == 200
    body = response.json()
    assert body["gpu"]["vram_used_mb"] == 7000
    assert body["ram"]["used_pct"] == 75.0
