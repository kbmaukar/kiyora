from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

FREE = "opencode/deepseek-v4.1-flash-free"
PAID = "opencode-go/deepseek-v4.1-flash"


def _usage_payload(
    tokens: int, *, compacted: bool = False, count: int | None = None
) -> str:
    return json.dumps({
        "data": {
            "sessionID": "ses_test",
            "compacted": compacted,
            "compactionCount": count if count is not None else (1 if compacted else 0),
            "estimatedTotal": 6515,
            "window": {
                "measured": tokens,
                "limit": 200000,
                "compactionTrigger": 160000,
                "reserve": 40000,
                "model": {"id": "deepseek-v4.1-flash-free", "providerID": "opencode"},
            },
        }
    })


def test_context_info_matches_the_planned_thresholds():
    from app import chat

    free = chat.context_info(FREE, 42_000)
    assert free == {
        "model": FREE,
        "tokens": 42_000,
        "limit": 200_000,
        "compact_at": 160_000,
    }
    paid = chat.context_info(PAID, 500_000)
    assert paid["limit"] == 625_000
    assert paid["compact_at"] == 500_000


def test_compaction_config_matches_the_paid_threshold():
    from pathlib import Path

    from app import chat

    root = Path(__file__).resolve().parents[1]
    cfg = json.loads((root / ".opencode" / "opencode.json").read_text())
    limit = cfg["providers"]["opencode-go"]["models"]["deepseek-v4.1-flash"]["limit"]
    window = min(limit["context"], limit.get("input", limit["context"]))
    buffer = int(cfg["compaction"]["buffer"].removesuffix("%"))
    paid = next(m for m in chat.CURATED_MODELS if m["id"] == PAID)
    assert window == paid["context"]
    assert window - window * buffer // 100 == chat.COMPACT_AT[PAID]


def test_usage_tokens_includes_cache_reads():
    from app import chat

    assert chat.usage_tokens({"input": 287, "cache": {"read": 7296}}) == 7583
    assert chat.usage_tokens({"input": 7000}) == 7000
    assert chat.usage_tokens({"input": 7000, "cache": "bad"}) == 7000
    assert chat.usage_tokens(None) == 0


def test_needs_compaction_uses_the_model_threshold():
    from app import chat

    assert chat.needs_compaction(FREE, 159_999) is False
    assert chat.needs_compaction(FREE, 160_000) is True
    assert chat.needs_compaction(PAID, 499_999) is False
    assert chat.needs_compaction(PAID, 500_000) is True
    assert chat.needs_compaction(FREE, 0) is False


def test_parse_usage_reads_the_window():
    from app import chat

    usage = chat._parse_usage(_usage_payload(7_322))
    assert usage is not None
    assert usage["tokens"] == 7_322
    assert usage["limit"] == 200_000
    assert usage["trigger"] == 160_000
    assert usage["reserve"] == 40_000
    assert usage["model"] == FREE
    assert usage["compacted"] is False


def test_session_usage_ignores_bad_payloads(monkeypatch):
    from app import chat

    async def fake_api(method, path, *, body=None, timeout=15.0):
        return "not json"

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    assert asyncio.run(chat.session_usage("ses_test")) is None
    assert asyncio.run(chat.session_usage("")) is None


def test_compact_session_queues_a_steered_summary(monkeypatch):
    from app import chat

    seen = []

    async def fake_api(method, path, *, body=None, timeout=15.0):
        seen.append((method, path, body))
        return '{"data": {"type": "compaction"}}'

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    result = asyncio.run(chat.compact_session("ses_test"))
    assert result == {"queued": True, "compacted": False, "tokens": None}
    assert seen == [
        ("post", "/api/session/ses_test/compact", {"delivery": "steer"})
    ]


def test_compact_session_waits_for_the_measured_context_to_drop(monkeypatch):
    from app import chat

    payloads = [_usage_payload(7_322), _usage_payload(0, compacted=True)]
    calls = []

    async def fake_api(method, path, *, body=None, timeout=15.0):
        calls.append(method)
        if method == "post":
            return '{"data": {"type": "compaction"}}'
        return payloads.pop(0)

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    usage = asyncio.run(
        chat.compact_session("ses_test", wait=True, timeout=1.0, interval=0)
    )
    assert usage is not None
    assert usage["compacted"] is True
    assert usage["tokens"] == 0
    assert calls[0] == "get" and "post" in calls


def test_compact_session_waits_for_a_new_compaction(monkeypatch):
    from app import chat

    # Already compacted once; the manual request must wait for count 2, not the
    # pre-existing compacted flag.
    payloads = [
        _usage_payload(7_000, compacted=True, count=1),
        _usage_payload(7_000, compacted=True, count=1),
        _usage_payload(0, compacted=True, count=2),
    ]

    async def fake_api(method, path, *, body=None, timeout=15.0):
        if method == "post":
            return '{"data": {"type": "compaction"}}'
        return payloads.pop(0)

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    usage = asyncio.run(
        chat.compact_session("ses_test", wait=True, timeout=1.0, interval=0)
    )
    assert usage is not None
    assert usage["compactions"] == 2
    assert usage["tokens"] == 0


def test_compact_session_skips_an_already_empty_summary(monkeypatch):
    from app import chat

    calls = []

    async def fake_api(method, path, *, body=None, timeout=15.0):
        calls.append(method)
        return _usage_payload(0, compacted=True, count=2)

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    usage = asyncio.run(chat.compact_session("ses_test", wait=True, timeout=1.0))
    assert usage is not None
    assert usage["compactions"] == 2
    assert calls == ["get"]


def test_remember_usage_keeps_a_measured_zero():
    from app import chat

    manager = chat.ChatManager()
    manager.remember_usage("ses_zero", 0)
    assert manager._usage["ses_zero"] == 0
    manager.remember_usage("ses_zero", None)
    assert manager._usage["ses_zero"] == 0


def test_compact_session_returns_none_when_the_api_fails(monkeypatch):
    from app import chat

    async def fake_api(method, path, *, body=None, timeout=15.0):
        return None

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    assert asyncio.run(chat.compact_session("ses_test")) is None


def test_context_endpoint_returns_measured_usage(temp_db_for_api, monkeypatch):
    import app.main as main

    async def fake_usage(session_id):
        return {"tokens": 42_000, "limit": 200_000, "model": FREE}

    monkeypatch.setattr(main.chat, "session_usage", fake_usage)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        body = client.get(
            "/api/chat/context", params={"session_id": "ses_test", "model": FREE}
        ).json()

    assert body["context"] == {
        "model": FREE,
        "tokens": 42_000,
        "limit": 200_000,
        "compact_at": 160_000,
    }


def test_context_endpoint_shows_the_window_before_a_session(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        free = client.get("/api/chat/context", params={"model": FREE}).json()
        paid = client.get(
            "/api/chat/context", params={"model": PAID}
        ).json()

    assert free["context"] == {
        "model": FREE,
        "tokens": None,
        "limit": 200_000,
        "compact_at": 160_000,
    }
    assert paid["context"] == {
        "model": PAID,
        "tokens": None,
        "limit": 625_000,
        "compact_at": 500_000,
    }


def test_context_endpoint_handles_a_missing_session(temp_db_for_api, monkeypatch):
    import app.main as main

    async def fake_usage(session_id):
        return None

    monkeypatch.setattr(main.chat, "session_usage", fake_usage)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        body = client.get(
            "/api/chat/context", params={"session_id": "ses_missing"}
        ).json()
    assert body == {"context": None}


def test_compact_endpoint_returns_the_new_context(temp_db_for_api, monkeypatch):
    import app.main as main

    async def fake_compact(session_id, *, wait=False, timeout=20.0, interval=0.4):
        assert session_id == "ses_test"
        assert wait is True
        return {"tokens": 0, "limit": 200_000, "compacted": True, "model": FREE}

    monkeypatch.setattr(main.chat, "compact_session", fake_compact)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        body = client.post(
            "/api/chat/compact",
            json={"session_id": "ses_test", "model": FREE},
        ).json()

    assert body["compacted"] is True
    assert body["context"]["tokens"] == 0
    assert body["context"]["compact_at"] == 160_000
    # The pre-flight cache must see the post-compaction measurement.
    assert main.chat_manager._usage["ses_test"] == 0


def test_compact_endpoint_rejects_an_unknown_model(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/compact",
            json={"session_id": "ses_test", "model": "nope/nope"},
        )
    assert response.status_code == 503


def test_compact_endpoint_requires_the_assistant(temp_db_for_api, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main.chat, "available", lambda: False)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/compact", json={"session_id": "ses_test"}
        )
    assert response.status_code == 503
