from __future__ import annotations

import json

import pytest

from app import config, webhooks


def test_signature_is_stable_and_prefixed(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cret")
    body = b'{"event":"job.succeeded"}'
    sig = webhooks.sign(body)
    assert sig.startswith("sha256=")
    assert sig == webhooks.sign(body)


def test_no_secret_means_no_signature(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "")
    assert webhooks.sign(b"x") is None


def test_payload_contains_absolute_media_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PUBLIC_URL", "https://media.example.com")
    (tmp_path / "job1").mkdir()
    (tmp_path / "job1" / "out.png").write_bytes(b"png")

    job = {
        "id": "job1",
        "profile": "sdxl_fast",
        "backend": "local",
        "prompt": "a fox",
        "outputs": ["job1/out.png"],
        "metrics": {"total_ms": 1200},
    }
    payload = webhooks.build_payload(job, "succeeded")
    assert payload["event"] == "job.succeeded"
    assert payload["outputs"][0]["url"] == "https://media.example.com/media/outputs/job1/out.png"
    assert payload["outputs"][0]["kind"] == "image"
    assert payload["outputs"][0]["bytes"] == 3
    assert json.dumps(payload)  # serialisable


def test_payload_contains_reference_inputs(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PUBLIC_URL", "https://media.example.com")
    temp_db.create_upload({
        "id": "u1",
        "original_name": "pose.png",
        "stored_name": "u1_pose.png",
        "path": "/tmp/u1_pose.png",
        "mime": "image/png",
        "size": 10,
        "kind": "image",
        "created_at": "2026-01-02T03:04:05+00:00",
    })
    job = {
        "id": "job1",
        "profile": "flux3_edit",
        "prompt": "a fox",
        "inputs": ["u1"],
        "parent_id": "parent1",
        "outputs": [],
    }
    payload = webhooks.build_payload(job, "succeeded")
    assert payload["job"]["inputs"] == [{
        "id": "u1",
        "kind": "image",
        "name": "pose.png",
        "url": "https://media.example.com/media/inputs/u1",
    }]
    assert payload["job"]["parent_id"] == "parent1"


def test_invalid_scheme_rejected():
    with pytest.raises(webhooks.WebhookError):
        webhooks.validate_url("ftp://example.com/hook")
    with pytest.raises(webhooks.WebhookError):
        webhooks.validate_url("not-a-url")


def test_https_public_allowed():
    assert webhooks.validate_url("https://example.com/hook") == "https://example.com/hook"


def test_unreachable_host_raises_webhook_error(monkeypatch):
    import asyncio

    async def run():
        with pytest.raises(webhooks.WebhookError):
            await webhooks.test("http://127.0.0.1:9/nothing")

    asyncio.run(run())


def test_delivery_uses_kiyora_signed_headers(temp_db, tmp_path, monkeypatch):
    import asyncio

    captured = {}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, *, content, headers):
            captured.update(url=url, content=content, headers=headers)
            return type("Response", (), {"status_code": 204, "text": ""})()

    monkeypatch.setattr(config, "WEBHOOK_SECRET", "secret")
    monkeypatch.setattr(webhooks.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    job = {
        "id": "job1",
        "profile": "sdxl_fast",
        "prompt": "a fox",
        "callback_url": "https://callback.example/hook",
        "outputs": [],
        "metrics": {},
    }

    result = asyncio.run(webhooks.deliver(job, "succeeded"))

    assert result == {"status": "sent", "attempts": 1}
    assert captured["headers"]["User-Agent"] == "kiyora-webhook/1.0"
    assert captured["headers"]["X-Kiyora-Event"] == "job.succeeded"
    assert captured["headers"]["X-Kiyora-Job"] == "job1"
    assert captured["headers"]["X-Kiyora-Signature"] == webhooks.sign(
        captured["content"], "secret"
    )
    assert "X-Loom-Event" not in captured["headers"]
