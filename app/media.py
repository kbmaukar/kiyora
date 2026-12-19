from __future__ import annotations

import mimetypes
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from PIL import Image

from . import config

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v"}


def safe_name(name: str) -> str:
    base = Path(name).name
    cleaned = SAFE_NAME.sub("_", base).strip("._") or "file"
    return cleaned[:120]


def classify(mime: str | None, filename: str) -> str:
    mime = (mime or "").lower()
    ext = Path(filename).suffix.lower()
    if mime.startswith("image/") or ext in IMAGE_EXTS:
        return "image"
    if mime.startswith("video/") or ext in VIDEO_EXTS:
        return "video"
    return "file"


def guess_mime(filename: str, fallback: str = "application/octet-stream") -> str:
    return mimetypes.guess_type(filename)[0] or fallback


async def save_upload(upload, *, kind: str | None = None) -> dict:
    upload_id = uuid.uuid4().hex
    original = safe_name(upload.filename or "upload")
    stored = f"{upload_id}_{original}"
    target = config.INPUT_DIR / stored
    size = 0
    with target.open("wb") as handle:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > config.MAX_UPLOAD_BYTES:
                handle.close()
                target.unlink(missing_ok=True)
                raise ValueError(
                    f"Upload exceeds {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit"
                )
            handle.write(chunk)
    mime = upload.content_type or guess_mime(original)
    return {
        "id": upload_id,
        "original_name": original,
        "stored_name": stored,
        "path": str(target),
        "mime": mime,
        "size": size,
        "kind": kind or classify(mime, original),
    }


def copy_to_comfy_input(path: str | Path, upload_id: str) -> str:
    source = Path(path)
    suffix = source.suffix.lower() or ""
    destination = config.COMFY_INPUT_DIR / f"{upload_id}{suffix}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination.name


def thumbnail(path: str | Path, kind: str, destination: str | Path, size: int = 512) -> Path:
    source = Path(path)
    out = Path(destination)
    out.parent.mkdir(parents=True, exist_ok=True)
    if kind == "image":
        with Image.open(source) as image:
            image = image.convert("RGB")
            image.thumbnail((size, size))
            image.save(out, "JPEG", quality=82, optimize=True)
    elif kind == "video":
        subprocess.run(
            [
                "ffmpeg", "-y", "-ss", "0.5", "-i", str(source),
                "-frames:v", "1", "-vf", f"scale='min({size},iw)':-2",
                str(out),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        raise ValueError(f"Cannot thumbnail kind={kind}")
    return out


def slug(value: str | None, fallback: str = "project") -> str:
    """A short, filesystem-safe project label for output folders."""
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (text[:48].strip("-") or fallback)


def output_dir(job_id: str, subdir: str | None = None) -> Path:
    """The job's output folder, under an optional project-named subfolder.

    ``subdir`` is one segment (Studio jobs use ``<project-slug>-<job-id>``);
    everything else keeps the historic flat ``<job-id>`` folder.
    """
    base = config.OUTPUT_DIR.resolve()
    folder = safe_name(subdir) if subdir else safe_name(job_id)
    path = (base / folder).resolve()
    if base not in path.parents:
        raise ValueError("Invalid output folder")
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_output_path(job_id: str, filename: str) -> Path:
    base = output_dir(job_id).resolve()
    target = (base / safe_name(filename)).resolve()
    if base not in target.parents and target != base:
        raise ValueError("Invalid output path")
    return target
