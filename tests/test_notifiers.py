from __future__ import annotations

import pytest

from app import notifiers


def test_validate_discord_url():
    url = "https://discord.com/api/webhooks/123/abc"
    assert notifiers.validate_discord_url(url) == url
    with pytest.raises(notifiers.NotifyError):
        notifiers.validate_discord_url("https://example.com/api/webhooks/1/2")
    with pytest.raises(notifiers.NotifyError):
        notifiers.validate_discord_url("https://discord.com/not-a-webhook")


def test_caption_truncates():
    job = {"prompt": "x" * 500, "profile": "sdxl_fast", "duration_label": "1.2s"}
    caption = notifiers._caption(job)
    assert "Kiyora" in caption
    assert len(caption) < 400


def test_caption_counts_multiple_references():
    job = {
        "prompt": "combine these",
        "profile": "flux3_edit",
        "duration_label": "194.4s",
        "inputs": ["u1", "u2"],
    }
    assert "Kiyora · flux3_edit · 2 refs · 194.4s" in notifiers._caption(job)
    single = {**job, "inputs": ["u1"], "input_id": "u1"}
    assert "refs" not in notifiers._caption(single)


def test_missing_webhook_raises():
    with pytest.raises(notifiers.NotifyError):
        import asyncio
        asyncio.run(notifiers.send_discord({"id": "j", "prompt": "x", "outputs": []}, {}))


def test_attachment_name_matches_download_naming(tmp_path):
    path = tmp_path / "abc_00001_.png"
    path.write_bytes(b"png")
    job = {"title": "Lone Lighthouse", "created_at": "2026-01-02T03:04:05+00:00"}
    name = notifiers._attachment_name(job, path)
    assert name.startswith("kiyora_v1.0_media_lone-lighthouse_")
    assert name.endswith(".png")
    assert notifiers._read(path, name)[0] == name
