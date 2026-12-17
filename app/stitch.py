"""Stitch finished clips into a longer video.

Long-form output is produced clip by clip (each Wan run is ~5 s), then joined.
We re-encode with a normalising filter rather than using the concat demuxer,
because clips from different runs can differ in size or codec.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from . import config, db, media

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"


class StitchError(RuntimeError):
    pass


async def _probe(path: Path) -> dict[str, Any]:
    proc = await asyncio.create_subprocess_exec(
        FFPROBE, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,duration",
        "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise StitchError(f"ffprobe failed for {path.name}: {err.decode()[:200]}")
    stream = (json.loads(out or b"{}").get("streams") or [{}])[0]
    return {
        "width": int(stream.get("width") or 0),
        "height": int(stream.get("height") or 0),
        "duration": float(stream.get("duration") or 0),
    }


def _resolve(job: dict) -> Path:
    outputs = job.get("outputs") or []
    if not outputs:
        raise StitchError(f"Job {job['id'][:8]} has no output")
    if media.classify(None, outputs[0]) != "video":
        raise StitchError(f"Job {job['id'][:8]} did not produce a video")
    path = (config.OUTPUT_DIR / outputs[0]).resolve()
    if not path.is_file():
        raise StitchError(f"Missing file for job {job['id'][:8]}")
    return path


async def stitch(job_ids: list[str], *, fps: int | None = None) -> dict[str, Any]:
    if len(job_ids) < 2:
        raise StitchError("Need at least two clips to stitch")
    jobs = []
    for job_id in job_ids:
        job = db.get_job(job_id)
        if not job:
            raise StitchError(f"Unknown job: {job_id}")
        if job["status"] != "succeeded":
            raise StitchError(f"Job {job_id[:8]} is {job['status']}, not succeeded")
        jobs.append(job)

    paths = [_resolve(job) for job in jobs]
    probes = [await _probe(path) for path in paths]
    width = max(p["width"] for p in probes) or 1280
    height = max(p["height"] for p in probes) or 704
    width -= width % 2
    height -= height % 2
    target_fps = fps or 24

    stitch_id = uuid.uuid4().hex
    out_dir = config.OUTPUT_DIR / "stitched"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{stitch_id}.mp4"

    args = [FFMPEG, "-y"]
    for path in paths:
        args += ["-i", str(path)]

    # Normalise each input, then concatenate. No audio: Wan clips are silent.
    filters = []
    for index in range(len(paths)):
        filters.append(
            f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"fps={target_fps},format=yuv420p[v{index}]"
        )
    joined = "".join(f"[v{i}]" for i in range(len(paths)))
    filters.append(f"{joined}concat=n={len(paths)}:v=1:a=0[out]")
    args += [
        "-filter_complex", ";".join(filters),
        "-map", "[out]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-movflags", "+faststart",
        str(out_path),
    ]

    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    if proc.returncode != 0 or not out_path.is_file():
        raise StitchError(f"ffmpeg failed: {err.decode()[-400:]}")

    result = await _probe(out_path)
    return {
        "id": stitch_id,
        "path": f"stitched/{out_path.name}",
        "url": f"/media/outputs/stitched/{out_path.name}",
        "clips": len(paths),
        "duration_s": round(result["duration"], 2),
        "width": result["width"],
        "height": result["height"],
        "bytes": out_path.stat().st_size,
        "source_jobs": [job["id"] for job in jobs],
    }
