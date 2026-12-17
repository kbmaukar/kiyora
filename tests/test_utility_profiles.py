from __future__ import annotations

import asyncio

from app import config, db, jobs
from app.workflows import ProfileRegistry


def test_utility_profiles_load_without_workflow():
    registry = ProfileRegistry()
    registry.reload()
    remove_bg = registry.profiles["remove_bg"]
    assert remove_bg.utility == "remove_bg"
    assert remove_bg.prompt_optional is True
    assert remove_bg.input == {"node": "0", "input": "image", "kind": "image"}
    assert registry.profiles["upscale"].prompt_optional is True


def test_remove_bg_worker_writes_rgba(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "outputs")
    source = tmp_path / "input.png"
    source.write_bytes(b"png")
    upload = db.create_upload({
        "id": "up" * 16,
        "original_name": "input.png",
        "stored_name": "up_input.png",
        "path": str(source),
        "mime": "image/png",
        "size": source.stat().st_size,
        "kind": "image",
        "created_at": db.now_iso(),
    })
    job = db.create_job({
        "id": "j" * 32,
        "profile": "remove_bg",
        "prompt": "Utility · Remove BG",
        "input_id": upload["id"],
        "created_at": db.now_iso(),
    })

    def fake_remove(src, dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"rgba")
        return {"path": dst}

    monkeypatch.setattr(jobs.postprocess, "remove_background", fake_remove)
    manager = jobs.JobManager(None, None)  # type: ignore[arg-type]
    outputs = asyncio.run(manager._run_remove_bg(job))
    assert len(outputs) == 1
    assert outputs[0].endswith("_rgba.png")
    assert (tmp_path / "outputs" / outputs[0]).is_file()
