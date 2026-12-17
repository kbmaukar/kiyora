from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .titles import decorate, fallback_title

SLUG_MAX = 48
NAME_VERSION = "v01"


def _slug(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    if len(text) > SLUG_MAX:
        cut = text[:SLUG_MAX].rsplit("-", 1)[0]
        text = cut or text[:SLUG_MAX]
    return text or "result"


def _timestamp(job: dict[str, Any]) -> str:
    raw = job.get("completed_at") or job.get("created_at")
    try:
        moment = datetime.fromisoformat(raw) if raw else datetime.now(UTC)
    except (TypeError, ValueError):
        moment = datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone().strftime("%Y%m%d-%H%M%S")


def download_name(
    job: dict[str, Any],
    filename: str,
    *,
    index: int = 0,
    total: int = 1,
) -> str:
    """`kiyora_v01_<title>_<YYYYMMDD-HHMMSS>[_NN].<ext>`"""
    title = job.get("title") or fallback_title(job.get("prompt") or "")
    title = decorate(title, job.get("source") or "")
    suffix = Path(filename).suffix.lower() or ".bin"
    suffix = re.sub(r"[^a-z0-9.]", "", suffix) or ".bin"
    part = f"_{index + 1:02d}" if total > 1 else ""
    return f"kiyora_{NAME_VERSION}_{_slug(title)}_{_timestamp(job)}{part}{suffix}"
