from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import config, db, media, naming
from .logging_setup import event, log

DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
TELEGRAM_HOST = "api.telegram.org"
DISCORD_LIMIT = 8 * 1024 * 1024
TELEGRAM_PHOTO_LIMIT = 10 * 1024 * 1024
TELEGRAM_VIDEO_LIMIT = 50 * 1024 * 1024


class NotifyError(RuntimeError):
    pass


def validate_discord_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"} or parsed.hostname not in DISCORD_HOSTS:
        raise NotifyError("Discord webhook must be a discord.com/discordapp.com URL")
    if not parsed.path.startswith("/api/webhooks/"):
        raise NotifyError("Discord webhook path must start with /api/webhooks/")
    return url


def validate_telegram(token: str) -> str:
    if not token or ":" not in token:
        raise NotifyError("Telegram bot token looks invalid")
    return token


def _output_paths(job: dict) -> list[Path]:
    paths = []
    for rel in job.get("outputs", []):
        path = (config.OUTPUT_DIR / rel).resolve()
        if path.is_file():
            paths.append(path)
    return paths


def _caption(job: dict) -> str:
    prompt = (job.get("prompt") or "").strip().replace("\n", " ")
    if len(prompt) > 240:
        prompt = prompt[:237] + "..."
    input_ids = list(job.get("inputs") or [])
    if not input_ids and job.get("input_id"):
        input_ids = [job["input_id"]]
    refs = f" · {len(input_ids)} refs" if len(input_ids) > 1 else ""
    return (
        f"Kiyora · {job.get('profile')}{refs} · {job.get('duration_label', '')}\n"
        f"{prompt}"
    )


def _thumbnail(path: Path, job_id: str) -> Path | None:
    kind = media.classify(None, str(path))
    out = config.DATA_DIR / "thumbnails" / f"{job_id}.jpg"
    try:
        return media.thumbnail(path, kind, out, size=640)
    except Exception as exc:
        log.warning("thumbnail_failed path=%s error=%s", path, exc)
        return None


def _read(path: Path, name: str | None = None) -> tuple[str, bytes, str]:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return name or path.name, path.read_bytes(), mime


def _attachment_name(job: dict, path: Path) -> str:
    """Use the same human-friendly download name the UI and API serve."""
    return naming.download_name(job, path.name)


async def send_discord(job: dict, settings: dict) -> dict:
    url = settings.get("discord_webhook", "").strip()
    if not url:
        raise NotifyError("Discord webhook is not configured")
    validate_discord_url(url)
    outputs = _output_paths(job)
    caption = _caption(job)
    chosen: Path | None = None
    if outputs:
        candidate = outputs[0]
        if candidate.stat().st_size <= DISCORD_LIMIT:
            chosen = candidate
        else:
            chosen = _thumbnail(candidate, job["id"])
            caption += "\n(thumbnail; full file is in Kiyora)"
    payload = {"content": caption}
    files = None
    if chosen and chosen.is_file():
        name, data, mime = _read(chosen, _attachment_name(job, chosen))
        payload["attachments"] = [{"id": 0, "filename": name}]
        files = {"files[0]": (name, data, mime)}
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(
            url,
            data={"payload_json": json.dumps(payload)},
            files=files,
        )
    db.add_delivery(job["id"], "discord", "sent" if response.is_success else "failed",
                    response.status_code, None if response.is_success else response.text[:500])
    if not response.is_success:
        raise NotifyError(f"Discord returned {response.status_code}: {response.text[:300]}")
    return {"channel": "discord", "status": "sent"}


async def send_telegram(job: dict, settings: dict) -> dict:
    token = validate_telegram(settings.get("telegram_bot_token", "").strip())
    chat_id = settings.get("telegram_chat_id", "").strip()
    if not chat_id:
        raise NotifyError("Telegram chat_id is not configured")
    outputs = _output_paths(job)
    caption = _caption(job)
    method = "sendMessage"
    files = None
    data: dict[str, str] = {"chat_id": chat_id, "caption": caption}
    if outputs:
        candidate = outputs[0]
        size = candidate.stat().st_size
        kind = media.classify(None, str(candidate))
        if kind == "image" and size <= TELEGRAM_PHOTO_LIMIT:
            method = "sendPhoto"
            name, payload, mime = _read(candidate, _attachment_name(job, candidate))
            files = {"photo": (name, payload, mime)}
        elif kind == "video" and size <= TELEGRAM_VIDEO_LIMIT:
            method = "sendVideo"
            name, payload, mime = _read(candidate, _attachment_name(job, candidate))
            files = {"video": (name, payload, mime)}
        else:
            thumb = _thumbnail(candidate, job["id"])
            if thumb:
                method = "sendPhoto"
                name, payload, mime = _read(thumb, _attachment_name(job, thumb))
                files = {"photo": (name, payload, mime)}
                data["caption"] = caption + "\n(thumbnail; full file is in Kiyora)"
            else:
                method = "sendDocument"
                name, payload, mime = _read(candidate, _attachment_name(job, candidate))
                files = {"document": (name, payload, mime)}
    else:
        data.pop("caption", None)
        data["text"] = caption
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(
            f"https://{TELEGRAM_HOST}/bot{token}/{method}",
            data=data,
            files=files,
        )
    ok = False
    try:
        ok = bool(response.json().get("ok"))
    except Exception:
        ok = response.is_success
    db.add_delivery(job["id"], "telegram", "sent" if ok else "failed",
                    response.status_code, None if ok else response.text[:500])
    if not ok:
        raise NotifyError(f"Telegram returned {response.status_code}: {response.text[:300]}")
    return {"channel": "telegram", "status": "sent"}


async def deliver(job: dict, settings: dict) -> list[dict]:
    results = []
    channels = []
    if job.get("notify_discord") or settings.get("default_notify_discord") == "1":
        channels.append("discord")
    if job.get("notify_telegram") or settings.get("default_notify_telegram") == "1":
        channels.append("telegram")
    for channel in channels:
        try:
            if channel == "discord":
                results.append(await send_discord(job, settings))
            else:
                results.append(await send_telegram(job, settings))
        except Exception as exc:
            log.warning("notify_failed channel=%s job=%s error=%s", channel, job["id"], exc)
            event("notify_failed", job_id=job["id"], channel=channel, error=str(exc))
            db.add_delivery(job["id"], channel, "error", None, str(exc)[:500])
            results.append({"channel": channel, "status": "error", "error": str(exc)})
    return results


async def test_discord(url: str) -> dict:
    validate_discord_url(url)
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            url, json={"content": "Kiyora test — Discord webhook is working."}
        )
    if not response.is_success:
        raise NotifyError(f"Discord returned {response.status_code}: {response.text[:300]}")
    return {"ok": True}


async def test_telegram(token: str, chat_id: str) -> dict:
    validate_telegram(token)
    if not chat_id:
        raise NotifyError("Telegram chat_id is required")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"https://{TELEGRAM_HOST}/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": "Kiyora test — Telegram is working."},
        )
    if not response.is_success:
        raise NotifyError(f"Telegram returned {response.status_code}: {response.text[:300]}")
    return {"ok": True}
