from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import config
from .titles import decorate, fallback_title

SLUG_MAX = 48

# Short, stable tags for file names; unknown profiles fall back to their first word.
MODEL_SHORT = {
    "flux2_klein": "flux2",
    "flux3_klein": "flux3",
    "flux3_edit": "flux3-ref",
    "qwen_turbo": "qwen",
    "qwen_image_paid": "qwen",
    "qwen_image_paid_full": "qwen",
    "qwen_turbo_edit": "qwen-edit",
    "qwen_image_paid_edit": "qwen-edit",
    "sdxl_fast": "sdxl",
    "sdxl_photo": "sdxl",
    "sdxl_lightning_mac": "sdxl",
    "sdxl_edit": "sdxl-edit",
    "sdxl_inpaint": "sdxl-inpaint",
    "wan_t2v": "wan",
    "wan_t2v_paid": "wan",
    "wan_t2v_paid_fast": "wan",
    "wan_i2v": "wan-i2v",
    "wan_i2v_paid": "wan-i2v",
    "wan_i2v_paid_fast": "wan-i2v",
    "vace_edit": "vace",
    "vace_edit_paid": "vace",
    "remove_bg": "rembg",
    "upscale": "upscale",
}


def name_version() -> str:
    """`v1.0`: major.minor of the app version."""
    parts = (config.VERSION.split(".") + ["0", "0"])[:2]
    return "v" + ".".join(re.sub(r"\D", "", part) or "0" for part in parts)


def model_short(profile: str | None) -> str:
    key = (profile or "").strip().lower()
    if key in MODEL_SHORT:
        return MODEL_SHORT[key]
    return _slug(key.split("_")[0]) if key else "media"


def _slug(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    if len(text) > SLUG_MAX:
        cut = text[:SLUG_MAX].rsplit("-", 1)[0]
        text = cut or text[:SLUG_MAX]
    return text or "result"


def _moment(job: dict[str, Any]) -> datetime:
    raw = job.get("completed_at") or job.get("created_at")
    try:
        moment = datetime.fromisoformat(raw) if raw else datetime.now(UTC)
    except (TypeError, ValueError):
        moment = datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone()


def output_stem(job: dict[str, Any]) -> str:
    """`<model>_<title>_<yyyymmdd>_<hhmmss>`, the part shared by every output name."""
    title = job.get("title") or fallback_title(job.get("prompt") or "")
    title = decorate(title, job.get("source") or "")
    moment = _moment(job)
    return "_".join(
        (
            model_short(job.get("profile")),
            _slug(title),
            moment.strftime("%Y%m%d"),
            moment.strftime("%H%M%S"),
        )
    )


def download_name(
    job: dict[str, Any],
    filename: str,
    *,
    index: int = 0,
    total: int = 1,
) -> str:
    """`kiyora_<vX.Y>_<model>_<title>_<yyyymmdd>_<hhmmss>[_NN].<ext>`"""
    suffix = Path(filename).suffix.lower() or ".bin"
    suffix = re.sub(r"[^a-z0-9.]", "", suffix) or ".bin"
    part = f"_{index + 1:02d}" if total > 1 else ""
    return f"kiyora_{name_version()}_{output_stem(job)}{part}{suffix}"
