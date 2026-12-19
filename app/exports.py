"""Studio exports: a contact sheet, a zip archive and an image slideshow.

Exports are derived artefacts, not jobs. They land under
``data/outputs/exports/`` and are served by the same media route as any other
output, so nothing here touches ComfyUI, the queue or the premium ledger.
"""
from __future__ import annotations

import asyncio
import math
import uuid
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from . import config, db, studio

FFMPEG = "ffmpeg"


class ExportError(RuntimeError):
    """An export that the current board cannot produce."""


def _export_dir() -> Path:
    directory = config.OUTPUT_DIR / "exports"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _source(job: dict[str, Any]) -> Path:
    outputs = job.get("outputs") or []
    if not outputs:
        raise ExportError(f"Job {job['id'][:8]} has no output")
    path = (config.OUTPUT_DIR / outputs[0]).resolve()
    if not path.is_file():
        raise ExportError(f"Missing file for job {job['id'][:8]}")
    return path


def _result(path: Path, *, kind: str, count: int, extra: dict[str, Any]) -> dict[str, Any]:
    rel = path.relative_to(config.OUTPUT_DIR).as_posix()
    return {
        "id": path.stem,
        "format": kind,
        "path": rel,
        "url": f"/media/outputs/{rel}",
        "bytes": path.stat().st_size,
        "items": count,
        **extra,
    }


def sprite_sheet(
    project_id: str, *, columns: int | None = None, cell: int = 512,
) -> dict[str, Any]:
    """Grid of every accepted still, in board order."""
    jobs = studio.accepted_jobs(project_id, "image")
    if not jobs:
        raise ExportError("Accept at least one image first")
    columns = max(1, min(int(columns or min(4, len(jobs))), 12))
    cell = max(128, min(int(cell or 512), 1024))
    rows = math.ceil(len(jobs) / columns)
    sheet = Image.new("RGB", (columns * cell, rows * cell), (8, 11, 15))
    for index, job in enumerate(jobs):
        source = _source(job)
        try:
            with Image.open(source) as image:
                thumb = image.convert("RGB")
                thumb.thumbnail((cell, cell))
        except OSError as exc:
            raise ExportError(f"Cannot read {source.name}: {exc}") from exc
        left = (index % columns) * cell + (cell - thumb.width) // 2
        top = (index // columns) * cell + (cell - thumb.height) // 2
        sheet.paste(thumb, (left, top))
    out = _export_dir() / f"{uuid.uuid4().hex}.jpg"
    sheet.save(out, "JPEG", quality=90, optimize=True)
    return _result(
        out, kind="sheet", count=len(jobs),
        extra={"columns": columns, "rows": rows, "cell": cell},
    )


def archive(project_id: str) -> dict[str, Any]:
    """Every accepted take plus the last stitched clip, zipped."""
    jobs = studio.accepted_jobs(project_id)
    if not jobs:
        raise ExportError("Accept at least one take first")
    project = db.get_project(project_id) or {}
    out = _export_dir() / f"{uuid.uuid4().hex}.zip"
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
        for index, job in enumerate(jobs, 1):
            source = _source(job)
            bundle.write(source, arcname=f"{index:02d}_{source.name}")
            count += 1
        stitch = (project.get("settings") or {}).get("last_stitch") or {}
        clip = (config.OUTPUT_DIR / str(stitch.get("path") or "")).resolve()
        root = config.OUTPUT_DIR.resolve()
        if stitch.get("path") and root in clip.parents and clip.is_file():
            bundle.write(clip, arcname=f"stitched_{clip.name}")
    return _result(out, kind="zip", count=count, extra={})


async def slideshow(
    project_id: str, *, seconds: float = 1.0, fps: int = 24,
) -> dict[str, Any]:
    """Accepted stills as a short clip, one image per ``seconds``."""
    jobs = studio.accepted_jobs(project_id, "image")
    if len(jobs) < 2:
        raise ExportError("Accept at least two images to build a clip")
    hold = max(0.1, min(float(seconds or 1.0), 10.0))
    rate = max(6, min(int(fps or 24), 60))
    paths = [_source(job) for job in jobs]
    try:
        with Image.open(paths[0]) as first:
            width, height = first.size
    except OSError as exc:
        raise ExportError(f"Cannot read {paths[0].name}: {exc}") from exc
    width -= width % 2
    height -= height % 2

    out = _export_dir() / f"{uuid.uuid4().hex}.mp4"
    args = [FFMPEG, "-y"]
    for path in paths:
        args += ["-loop", "1", "-t", f"{hold}", "-i", str(path)]
    filters = []
    for index in range(len(paths)):
        filters.append(
            f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"fps={rate},format=yuv420p[v{index}]"
        )
    joined = "".join(f"[v{i}]" for i in range(len(paths)))
    filters.append(f"{joined}concat=n={len(paths)}:v=1:a=0[out]")
    args += [
        "-filter_complex", ";".join(filters),
        "-map", "[out]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-movflags", "+faststart",
        str(out),
    ]
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    if proc.returncode != 0 or not out.is_file():
        out.unlink(missing_ok=True)
        raise ExportError(f"ffmpeg failed: {err.decode()[-400:]}")
    return _result(
        out, kind="mp4", count=len(jobs),
        extra={
            "duration_s": round(hold * len(paths), 2),
            "fps": rate,
            "width": width,
            "height": height,
        },
    )
