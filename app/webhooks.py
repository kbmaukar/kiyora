"""Outbound webhooks: deliver a finished job to a client-supplied URL.

Pull and push are both supported:

- Pull: the client polls `GET /api/jobs/{id}` and downloads `/media/outputs/...`.
- Push: the client passes `callback_url` when creating the job and receives the
  same payload we serve over the API, signed so it can be verified.

Payloads are JSON, signed with HMAC-SHA256 over the raw body when a secret is
configured, and retried with backoff. Every attempt is recorded in `deliveries`.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from . import config, db
from .logging_setup import event, log

PRIVATE_OK = config.ALLOW_PRIVATE_CALLBACKS


class WebhookError(RuntimeError):
    pass


def _is_private(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        address = info[4][0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return False


def validate_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise WebhookError("callback_url must be http(s)")
    if not parsed.hostname:
        raise WebhookError("callback_url has no host")
    if parsed.scheme == "http" and not PRIVATE_OK and parsed.hostname not in {"localhost"}:
        raise WebhookError("callback_url must use https")
    if not PRIVATE_OK and _is_private(parsed.hostname):
        raise WebhookError("callback_url may not point at a private address")
    return url


def sign(body: bytes, secret: str | None = None) -> str | None:
    secret = secret or config.WEBHOOK_SECRET
    if not secret:
        return None
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _public_base() -> str:
    if config.PUBLIC_URL:
        return config.PUBLIC_URL.rstrip("/")
    return f"http://{config.HOST}:{config.PORT}"


def build_payload(job: dict[str, Any], status: str) -> dict[str, Any]:
    base = _public_base()
    outputs = []
    for rel in job.get("outputs") or []:
        path = config.OUTPUT_DIR / rel
        size = path.stat().st_size if path.is_file() else None
        outputs.append({
            "kind": _kind(rel),
            "path": rel,
            "url": f"{base}/media/outputs/{rel}",
            "bytes": size,
        })
    inputs = []
    input_ids = list(job.get("inputs") or [])
    if not input_ids and job.get("input_id"):
        input_ids = [job["input_id"]]
    for upload_id in input_ids:
        record = db.get_upload(upload_id) or {}
        inputs.append({
            "id": upload_id,
            "kind": record.get("kind") or "unknown",
            "name": record.get("original_name"),
            "url": f"{base}/media/inputs/{upload_id}",
        })
    return {
        "event": f"job.{status}",
        "job": {
            "id": job["id"],
            "profile": job["profile"],
            "backend": job.get("backend", "local"),
            "status": status,
            "prompt": job.get("prompt"),
            "params": job.get("params", {}),
            "inputs": inputs,
            "parent_id": job.get("parent_id"),
            "error": job.get("error"),
            "error_type": job.get("error_type"),
            "metrics": job.get("metrics", {}),
            "created_at": job.get("created_at"),
            "completed_at": job.get("completed_at"),
        },
        "outputs": outputs,
        "media_token": config.UI_TOKEN or None,
    }


def _kind(path: str) -> str:
    lowered = path.lower()
    if lowered.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return "image"
    if lowered.endswith((".mp4", ".webm", ".mov", ".mkv")):
        return "video"
    return "file"


async def deliver(job: dict[str, Any], status: str) -> dict[str, Any] | None:
    url = (job.get("callback_url") or "").strip()
    if not url:
        return None
    try:
        validate_url(url)
    except WebhookError as exc:
        log.warning("webhook_invalid job=%s url=%s error=%s", job["id"], url, exc)
        db.add_delivery(job["id"], "webhook", "invalid", None, str(exc)[:400])
        return {"status": "invalid", "error": str(exc)}

    body = json.dumps(build_payload(job, status), ensure_ascii=False).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "kiyora-webhook/1.0",
        "X-Kiyora-Event": f"job.{status}",
        "X-Kiyora-Job": job["id"],
    }
    signature = sign(body)
    if signature:
        headers["X-Kiyora-Signature"] = signature

    last_error = None
    for attempt, delay in enumerate((0, 1, 4, 12), start=1):
        if delay:
            await asyncio.sleep(delay)
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(url, content=body, headers=headers)
            ok = 200 <= response.status_code < 300
            db.add_delivery(job["id"], "webhook",
                            "sent" if ok else "failed", response.status_code,
                            None if ok else response.text[:400])
            event("webhook_sent" if ok else "webhook_failed",
                  job_id=job["id"], attempt=attempt, status=response.status_code)
            if ok:
                return {"status": "sent", "attempts": attempt}
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
        except Exception as exc:
            last_error = str(exc)
            db.add_delivery(job["id"], "webhook", "error", None, last_error[:400])
            log.warning("webhook_error job=%s attempt=%s error=%s", job["id"], attempt, exc)
    event("webhook_gave_up", job_id=job["id"], error=last_error)
    return {"status": "failed", "error": last_error}


async def test(url: str) -> dict[str, Any]:
    validate_url(url)
    body = json.dumps({
        "event": "test",
        "message": "Kiyora webhook test",
        "outputs": [],
    }).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "kiyora-webhook/1.0",
        "X-Kiyora-Event": "test",
    }
    signature = sign(body)
    if signature:
        headers["X-Kiyora-Signature"] = signature
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, content=body, headers=headers)
    except httpx.HTTPError as exc:
        raise WebhookError(f"could not reach {url}: {exc.__class__.__name__}") from exc
    if not (200 <= response.status_code < 300):
        raise WebhookError(f"HTTP {response.status_code}: {response.text[:200]}")
    return {"ok": True, "status": response.status_code}
