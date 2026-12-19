from __future__ import annotations

import re
from typing import Any

import httpx

from . import config, db
from .logging_setup import log

MAX_TITLE = 72
SOURCE_LABELS = {
    "retry": "Rerun",
    "revise": "Revised",
    "revise-image": "Revised image",
    "revise-video": "Revised video",
}
_LEADING = re.compile(r"^(?:title|name)\s*[:\-]\s*", re.IGNORECASE)
_QUOTES = " \t\r\n\"'“”‘’"
_THINK_PREFIX = re.compile(r"^\s*<think\b.*?</think\b\s*>?", re.IGNORECASE | re.DOTALL)
_THINK_TAG = re.compile(r"</?think\b[^>\n]*>?", re.IGNORECASE)


def decorate(title: str, source: str = "") -> str:
    """Mark titles created by a re-run or revision."""
    label = SOURCE_LABELS.get((source or "").lower())
    if not label:
        return title
    prefix = f"{label} · "
    return title if title.startswith(prefix) else prefix + title


def fallback_title(prompt: str) -> str:
    """A safe, deterministic title when the local LLM is unavailable."""
    text = " ".join((prompt or "").split())
    text = _LEADING.sub("", text).strip(_QUOTES)
    text = text.rstrip(" .,:;!-")
    if not text:
        return "Untitled"
    if len(text) > MAX_TITLE:
        cut = text[:MAX_TITLE].rsplit(" ", 1)[0].rstrip(" ,.;:-")
        text = (cut or text[:MAX_TITLE]).rstrip() + "…"
    return text[:1].upper() + text[1:]


def clean_title(value: Any, prompt: str = "") -> str:
    text = _THINK_TAG.sub("", _THINK_PREFIX.sub("", str(value or "")))
    text = " ".join(text.split())
    text = _LEADING.sub("", text).strip(_QUOTES)
    text = text.strip("*_`# ").rstrip(" .,:;!-")
    if not text:
        return fallback_title(prompt)
    if len(text) > MAX_TITLE:
        cut = text[:MAX_TITLE].rsplit(" ", 1)[0].rstrip(" ,.;:-")
        text = (cut or text[:MAX_TITLE]).rstrip() + "…"
    return text


async def summarize(prompt: str) -> str:
    """Ask the local prompt LLM for a 2–5 word title. Never blocks a job."""
    fallback = fallback_title(prompt)
    if not config.TITLE_LLM:
        return fallback
    system = (
        "Write a short, specific title for this generated-media prompt. "
        "Use 2–5 words. No quotes, no period, no prefix. Return only the title."
    )
    content = "/no_think " + (prompt or "")[:4000]
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(
                f"{config.LLM_URL}/v1/chat/completions",
                json={
                    "model": "qwen3",
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": content},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 24,
                },
            )
        if not response.is_success:
            return fallback
        payload = response.json()
        text = payload["choices"][0]["message"]["content"]
        return clean_title(text, prompt)
    except Exception as exc:
        log.debug("title_llm_failed error=%s", exc)
        return fallback


async def summarize_and_store(job_id: str, prompt: str, source: str = "") -> None:
    title = decorate(await summarize(prompt), source)
    try:
        db.update_job(job_id, title=title)
    except Exception as exc:
        log.debug("title_store_failed job=%s error=%s", job_id, exc)
