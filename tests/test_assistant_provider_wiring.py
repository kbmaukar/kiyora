from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.assistant_providers import (
    AssistantProvider,
    AssistantProviderError,
    AssistantProviderUnavailable,
    LocalLLMLifecycle,
    LocalQwenProvider,
    ProviderCapabilities,
    ProviderModel,
    ProviderRequest,
    ProviderResolver,
    ProviderSelection,
    ProviderStatus,
    ResolvedAssistantProvider,
)
from app.comfy import ComfyFreeResult
from app.jobs import JobManager, JobRuntimeState
from app.llm_runtime import LlmStatus, RuntimeReason
from app.schemas import ChatCancelRequest, ChatRequest


class RecordingProvider(AssistantProvider):
    def __init__(
        self,
        provider_id: str = "qwen-local",
        *,
        capabilities: ProviderCapabilities | None = None,
        available: bool = True,
        rewrite_text: str = "rewritten by selected provider",
    ) -> None:
        self.provider_id = provider_id
        self.name = provider_id
        self.available = available
        self.rewrite_text = rewrite_text
        self.requests: list[ProviderRequest] = []
        self.cancelled: list[str] = []
        caps = capabilities or ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            session_context=True,
        )
        super().__init__(
            models=(
                ProviderModel(
                    id="qwen3",
                    name="Test Qwen",
                    provider=provider_id,
                    context_limit=32_768,
                    compact_at=24_576,
                    capabilities=caps,
                ),
            ),
            capabilities=caps,
        )

    async def probe(self, model_id: str | None = None) -> ProviderStatus:
        selected = self.model_info(model_id).id if model_id else self.models[0].id
        return ProviderStatus(
            available=self.available,
            reason=None if self.available else "raw endpoint failure",
            model=selected,
        )

    async def stream(
        self,
        request: ProviderRequest,
    ) -> AsyncIterator[dict]:
        self.requests.append(request)
        yield {"type": "start", "request_id": request.request_id}
        yield {"type": "delta", "text": "selected provider reply"}
        yield {
            "type": "done",
            "session_id": request.session_id,
            "context": self.models[0].context(None),
        }

    async def rewrite(self, request: ProviderRequest) -> str:
        self.requests.append(request)
        return self.rewrite_text

    async def cancel(self, request_id: str) -> bool:
        self.cancelled.append(request_id)
        return True


def _install_resolver(monkeypatch, main, providers):
    calls = []

    def factory(provider_id, provider):
        def build(selection):
            calls.append((provider_id, selection))
            return provider

        return build

    monkeypatch.setattr(
        main,
        "assistant_provider_resolver",
        ProviderResolver({
            provider_id: factory(provider_id, provider)
            for provider_id, provider in providers.items()
        }),
    )
    return calls


def test_settings_keep_only_environment_reference_and_report_missing_status(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    secret = "provider-secret-that-must-not-escape"
    monkeypatch.setenv("KIYORA_TEST_ASSISTANT_API_KEY", secret)
    with TestClient(main.app) as client:
        saved = client.put("/api/settings", json={
            "assistant_provider": "openai-compatible",
            "assistant_model": "configured-model",
            "assistant_endpoint": "https://assistant.example.test/v1",
            "assistant_api_key_env": "KIYORA_TEST_ASSISTANT_API_KEY",
        })
        body = client.get("/api/settings").json()

    assert saved.status_code == 200
    assistant = body["assistant"]
    assert assistant["provider"] == "openai-compatible"
    assert assistant["model"] == "configured-model"
    assert assistant["endpoint"] == "https://assistant.example.test/v1"
    assert assistant["api_key_env"] == "KIYORA_TEST_ASSISTANT_API_KEY"
    assert assistant["api_key_configured"] is True
    assert assistant["credential_required"] is True
    assert secret not in json.dumps(body)
    settings = temp_db_for_api.all_settings()
    assert settings["assistant_api_key_env"] == "KIYORA_TEST_ASSISTANT_API_KEY"
    assert secret not in repr(settings)


def test_raw_secret_like_setting_is_not_accepted_as_an_environment_reference(
    temp_db_for_api,
):
    import app.main as main

    with TestClient(main.app) as client:
        response = client.put("/api/settings", json={
            "assistant_api_key_env": "sk-live-raw-api-key",
        })

    assert response.status_code == 422
    assert "reference" in response.json()["detail"].lower()
    assert not temp_db_for_api.get_setting("assistant_api_key_env")


@pytest.mark.parametrize("use", ["chat", "enhance"])
def test_default_selection_is_qwen_despite_legacy_metadata(
    temp_db_for_api,
    monkeypatch,
    use,
):
    import app.main as main
    from app import db

    qwen = RecordingProvider()
    opencode = RecordingProvider("opencode")
    calls = _install_resolver(
        monkeypatch,
        main,
        {"qwen-local": qwen, "opencode": opencode},
    )
    db.set_setting("prompt_enhance_engine", "lumi")

    with TestClient(main.app) as client:
        if use == "chat":
            response = client.post(
                "/api/chat",
                json={
                    "message": "hello",
                    "session_id": "legacy-opencode-session",
                    "history": [{"role": "user", "content": "old provider text"}],
                },
            )
        else:
            response = client.post(
                "/api/prompt/enhance",
                json={"prompt": "a fox"},
            )

    assert response.status_code == 200, response.text
    assert [item[0] for item in calls] == ["qwen-local"]
    selection = calls[0][1]
    assert selection.use == use
    assert selection.is_explicit is False
    assert selection.provider_id == "qwen-local"
    request = qwen.requests[0]
    assert request.session_id is None
    assert request.history == ()
    assert "opencode" not in repr(response.json() if use == "enhance" else response.text)


def test_chat_provider_receives_only_fresh_safe_ui_state(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    qwen = RecordingProvider()
    _install_resolver(monkeypatch, main, {"qwen-local": qwen})

    async def live_ui_state(ui, admin):
        return {
            "browser": {
                "open_panel": "assistant",
                "prompt": ui["prompt"],
            },
            "assistant": {
                "mode": "guide",
                "admin": admin,
                "nsfw": False,
            },
            "diagnostics": {
                "last_error": {
                    "path": "/private/denied-job.txt",
                    "tail": "raw denied diagnostics",
                },
            },
        }

    monkeypatch.setattr(main, "_live_ui_state", live_ui_state)
    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "hello",
            "ui": {"prompt": "fresh browser prompt"},
        })

    assert response.status_code == 200
    state = qwen.requests[0].ui_state
    assert state["browser"]["prompt"] == "fresh browser prompt"
    assert state["assistant"]["provider"] == "qwen-local"
    assert "diagnostics" not in state
    assert "raw denied diagnostics" not in json.dumps(state)
    assert "private/denied-job.txt" not in json.dumps(state)


def test_unavailable_explicit_provider_does_not_fall_back(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    unavailable = RecordingProvider("openai-compatible", available=False)
    qwen = RecordingProvider()
    calls = _install_resolver(
        monkeypatch,
        main,
        {
            "qwen-local": qwen,
            "openai-compatible": unavailable,
        },
    )
    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "qwen3")
    db.set_setting("assistant_endpoint", "https://assistant.example.test/v1")

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"message": "hello"})

    assert response.status_code == 503
    assert "configure" in response.text.lower() or "settings" in response.text.lower()
    assert [item[0] for item in calls] == ["openai-compatible"]
    assert qwen.requests == []


def test_unsupported_mode_is_rejected_before_provider_dispatch(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    qwen = RecordingProvider(
        capabilities=ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            repository_tools=False,
        )
    )
    _install_resolver(monkeypatch, main, {"qwen-local": qwen})

    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat",
            json={"message": "inspect the repo", "admin": True},
        )

    assert response.status_code == 409
    assert "mode" in response.text.lower()
    assert qwen.requests == []


def test_provider_probe_uses_environment_key_without_exposing_it(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    secret = "Bearer-value-that-must-stay-server-side"
    monkeypatch.setenv("KIYORA_TEST_REMOTE_KEY", secret)
    seen = []

    def transport(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url == "https://assistant.example.test/v1/models"
        assert request.headers["Authorization"] == f"Bearer {secret}"
        return httpx.Response(
            200,
            request=request,
            json={"data": [{"id": "configured-model"}]},
        )

    monkeypatch.setattr(
        main,
        "ASSISTANT_PROVIDER_TRANSPORT",
        httpx.MockTransport(transport),
    )
    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "configured-model")
    db.set_setting("assistant_endpoint", "https://assistant.example.test/v1")
    db.set_setting("assistant_api_key_env", "KIYORA_TEST_REMOTE_KEY")

    with TestClient(main.app) as client:
        response = client.post("/api/chat/provider/probe", json={"use": "chat"})

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["provider"]["id"] == "openai-compatible"
    assert body["credential"]["configured"] is True
    assert secret not in json.dumps(body)
    assert len(seen) == 1


def test_provider_probe_reports_missing_environment_reference_without_value(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    monkeypatch.delenv("KIYORA_MISSING_REMOTE_KEY", raising=False)
    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "configured-model")
    db.set_setting("assistant_endpoint", "https://assistant.example.test/v1")
    db.set_setting("assistant_api_key_env", "KIYORA_MISSING_REMOTE_KEY")

    with TestClient(main.app) as client:
        response = client.post("/api/chat/provider/probe", json={"use": "enhance"})

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["credential"] == {
        "env": "KIYORA_MISSING_REMOTE_KEY",
        "configured": False,
        "required": True,
    }
    assert "KIYORA_MISSING_REMOTE_KEY" not in repr(body["error"])
    assert "settings" in body["configure"].lower()


def test_enhance_failure_has_no_hidden_legacy_fallback(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    failing = RecordingProvider(available=False)
    opencode = RecordingProvider("opencode")
    calls = _install_resolver(
        monkeypatch,
        main,
        {"qwen-local": failing, "opencode": opencode},
    )
    db.set_setting("prompt_enhance_engine", "lumi")

    with TestClient(main.app) as client:
        response = client.post("/api/prompt/enhance", json={"prompt": "a fox"})

    assert response.status_code == 503
    assert [item[0] for item in calls] == ["qwen-local"]
    assert opencode.requests == []
    assert "raw endpoint failure" not in response.text


def test_mixed_assistant_settings_update_is_atomic(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        initial = client.put("/api/settings", json={
            "assistant_provider": "openai-compatible",
            "assistant_model": "old-model",
            "assistant_endpoint": "https://old.example.test/v1",
            "assistant_api_key_env": "KIYORA_OLD_KEY",
        })
        assert initial.status_code == 200

        rejected = client.put("/api/settings", json={
            "assistant_endpoint": "https://new.example.test/v1",
            "assistant_api_key_env": "raw-secret-not-an-env-name",
        })
        body = client.get("/api/settings").json()["assistant"]

    assert rejected.status_code == 422
    assert body["model"] == "old-model"
    assert body["endpoint"] == "https://old.example.test/v1"
    assert body["api_key_env"] == "KIYORA_OLD_KEY"


def test_remote_key_requires_https_or_loopback_http(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setenv("KIYORA_REMOTE_KEY", "fake-value")
    with TestClient(main.app) as client:
        rejected = client.put("/api/settings", json={
            "assistant_provider": "openai-compatible",
            "assistant_model": "model",
            "assistant_endpoint": "http://remote.example.test/v1",
            "assistant_api_key_env": "KIYORA_REMOTE_KEY",
        })
        assert rejected.status_code == 422

        keyless = client.put("/api/settings", json={
            "assistant_provider": "openai-compatible",
            "assistant_model": "model",
            "assistant_endpoint": "http://remote.example.test/v1",
            "assistant_api_key_env": "",
        })
        assert keyless.status_code == 200

        loopback = client.put("/api/settings", json={
            "assistant_endpoint": "http://127.0.0.1:8080/v1",
            "assistant_api_key_env": "KIYORA_REMOTE_KEY",
        })
        assert loopback.status_code == 200

        https = client.put("/api/settings", json={
            "assistant_endpoint": "https://remote.example.test/v1",
            "assistant_api_key_env": "KIYORA_REMOTE_KEY",
        })
        assert https.status_code == 200


def test_malformed_ipv6_endpoint_is_a_safe_validation_error(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        response = client.put("/api/settings", json={
            "assistant_provider": "openai-compatible",
            "assistant_model": "model",
            "assistant_endpoint": "http://[broken-ipv6/v1",
        })
        body = client.get("/api/settings").json()["assistant"]

    assert response.status_code == 422
    assert response.json()["detail"] == "configured assistant endpoint is invalid"
    assert body["provider"] == "qwen-local"
    assert body["endpoint"] == ""


def test_malformed_startup_endpoint_is_reported_unavailable(
    temp_db_for_api,
):
    import app.main as main
    from app import db

    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "model")
    db.set_setting("assistant_endpoint", "http://[broken-ipv6/v1")

    with TestClient(main.app) as client:
        status = client.get("/api/chat/status")
        probe = client.post("/api/chat/provider/probe", json={"use": "chat"})

    assert status.status_code == 200
    assert status.json()["available"] is False
    assert probe.status_code == 200
    assert probe.json()["available"] is False


def test_invalid_legacy_provider_config_is_rejected_at_use(
    temp_db_for_api,
):
    import app.main as main
    from app import db

    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "model")
    db.set_setting("assistant_endpoint", "http://remote.example.test/v1")
    db.set_setting("assistant_api_key_env", "KIYORA_LEGACY_KEY")

    with pytest.raises(AssistantProviderError, match="HTTPS"):
        main._assistant_selection("chat")


def test_replayed_history_requires_matching_explicit_provider_scope():
    import app.main as main

    history = [
        {"role": "user", "content": "previous prompt"},
        {"role": "assistant", "content": "previous answer"},
    ]

    assert main._provider_history(history, None, "scope-qwen") == ()
    assert main._provider_history(history, "scope-other", "scope-qwen") == ()
    matched = main._provider_history(history, "scope-qwen", "scope-qwen")
    assert [item.content for item in matched] == [
        "previous prompt",
        "previous answer",
    ]
    assert main._provider_session_id(
        "legacy-session",
        None,
        "opencode",
        "scope-opencode",
    ) == "legacy-session"
    assert main._provider_session_id(
        "legacy-session",
        "scope-qwen",
        "opencode",
        "scope-opencode",
    ) is None


def test_provider_scope_changes_with_remote_instance_identity(monkeypatch):
    import app.main as main

    base = {
        "provider_id": "openai-compatible",
        "provider": "openai-compatible",
        "model": "model",
        "endpoint": "https://endpoint-a.example.test/v1",
        "api_key_env": None,
    }
    first = main._assistant_scope(base)
    same = main._assistant_scope({
        **base,
        "endpoint": "https://endpoint-a.example.test/v1/",
    })
    changed = main._assistant_scope({
        **base,
        "endpoint": "https://endpoint-b.example.test/v1",
    })

    assert first == same
    assert changed != first
    case_changed = main._assistant_scope({
        **base,
        "endpoint": "https://endpoint-a.example.test/TenantA/v1",
    })
    case_lower = main._assistant_scope({
        **base,
        "endpoint": "https://endpoint-a.example.test/tenanta/v1",
    })
    assert case_changed != case_lower
    assert "endpoint-a" not in first
    assert "endpoint-b" not in changed


def test_stale_issued_scope_is_rejected_before_provider_dispatch(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    provider = RecordingProvider("openai-compatible")
    calls = _install_resolver(
        monkeypatch,
        main,
        {"openai-compatible": provider},
    )
    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "qwen3")
    db.set_setting("assistant_endpoint", "https://endpoint-b.example.test/v1")
    stale = main._assistant_scope({
        "provider_id": "openai-compatible",
        "endpoint": "https://endpoint-a.example.test/v1",
    })

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "hello",
            "provider_scope": stale,
            "request_id": "stale-scope-turn",
            "history": [{"role": "user", "content": "from endpoint A"}],
        })

    assert response.status_code == 409
    assert "provider configuration changed" in response.json()["detail"].lower()
    assert calls == []
    assert provider.requests == []


def test_same_provider_old_scope_is_rejected_before_replay(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    qwen = RecordingProvider("openai-compatible")
    _install_resolver(
        monkeypatch,
        main,
        {"openai-compatible": qwen},
    )
    db.set_setting("assistant_provider", "openai-compatible")
    db.set_setting("assistant_model", "qwen3")
    db.set_setting("assistant_endpoint", "https://endpoint-b.example.test/v1")
    stale = main._assistant_scope({
        "provider_id": "openai-compatible",
        "endpoint": "https://endpoint-a.example.test/v1",
    })

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "fresh prompt",
            "provider_scope": stale,
            "session_id": "old-session",
            "history": [
                {"role": "user", "content": "old endpoint secret prompt"},
            ],
        })

    assert response.status_code == 409
    assert qwen.requests == []


def test_opencode_catalog_preserves_mode_defaults_and_effective_models(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    monkeypatch.setattr(main.chat, "available", lambda: False)
    db.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        models = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()

    ids = [item["id"] for item in models["models"]]
    assert ids == [
        "opencode/deepseek-v4.1-flash-free",
        "opencode-go/deepseek-v4.1-flash",
    ]
    assert models["defaults"] == {
        "guide": "opencode/deepseek-v4.1-flash-free",
        "admin": "opencode-go/deepseek-v4.1-flash",
    }
    assert all(
        item["capabilities"]["repository_tools"]
        for item in models["models"]
    )
    assert status["defaults"] == models["defaults"]
    assert status["provider_scope"]


@pytest.mark.asyncio
async def test_pending_chat_can_be_cancelled_before_probe_completes(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    started = asyncio.Event()
    release = asyncio.Event()
    qwen = RecordingProvider()
    resolved = ResolvedAssistantProvider(
        qwen,
        ProviderSelection(use="chat"),
        qwen.models[0],
        qwen.capabilities,
    )

    class PausedResolver:
        async def resolve(self, selection):
            started.set()
            await release.wait()
            return resolved

    monkeypatch.setattr(main, "assistant_provider_resolver", PausedResolver())
    task = asyncio.create_task(main.chat_message(ChatRequest(
        message="hello",
        request_id="pending-turn",
    )))
    await asyncio.wait_for(started.wait(), timeout=1)

    duplicate = ChatRequest(message="second", request_id="pending-turn")
    with pytest.raises(main.HTTPException) as duplicate_error:
        await main.chat_message(duplicate)
    assert duplicate_error.value.status_code == 409

    cancelled = await main.chat_cancel(ChatCancelRequest(
        request_id="pending-turn",
    ))
    assert cancelled == {"cancelled": True, "request_id": "pending-turn"}
    release.set()
    response = await task
    frames = "".join([chunk async for chunk in response.body_iterator])
    assert '"stopped"' in frames
    assert qwen.requests == []


@pytest.mark.asyncio
async def test_active_chat_cancellation_reaches_selected_provider(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    class CancellableProvider(RecordingProvider):
        def __init__(self):
            super().__init__()
            self.release = asyncio.Event()

        async def stream(self, request):
            self.requests.append(request)
            yield {"type": "start", "request_id": request.request_id}
            await self.release.wait()
            yield {"type": "stopped", "request_id": request.request_id}

        async def cancel(self, request_id):
            self.cancelled.append(request_id)
            self.release.set()
            return True

    provider = CancellableProvider()
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        provider.capabilities,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())

    async def live_ui_state(ui, admin):
        return {
            "browser": {"open_panel": "assistant"},
            "assistant": {"mode": "guide", "admin": False},
        }

    monkeypatch.setattr(main, "_live_ui_state", live_ui_state)
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="active-turn",
    ))
    iterator = response.body_iterator
    first = await anext(iterator)
    assert '"start"' in first

    cancelled = await main.chat_cancel(ChatCancelRequest(
        request_id="active-turn",
    ))
    assert cancelled == {"cancelled": True, "request_id": "active-turn"}
    rest = "".join([chunk async for chunk in iterator])
    assert '"stopped"' in rest
    assert provider.cancelled == ["active-turn"]


@pytest.mark.asyncio
async def test_active_chat_preserves_provider_committed_completion(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    class LateCancelProvider(RecordingProvider):
        async def stream(self, request):
            self.requests.append(request)
            yield {"type": "start", "request_id": request.request_id}
            yield {"type": "done", "session_id": request.session_id}

        async def cancel(self, request_id):
            return False

    provider = LateCancelProvider()
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        provider.capabilities,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())

    async def live_ui_state(ui, admin):
        return {
            "browser": {"open_panel": "assistant"},
            "assistant": {"mode": "guide", "admin": False},
        }

    monkeypatch.setattr(main, "_live_ui_state", live_ui_state)
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="late-cancel-turn",
    ))
    iterator = response.body_iterator
    assert '"start"' in await anext(iterator)

    with pytest.raises(main.HTTPException) as exc:
        await main.chat_cancel(ChatCancelRequest(
            request_id="late-cancel-turn",
        ))

    assert exc.value.status_code == 409
    assert '"done"' in "".join([chunk async for chunk in iterator])
    assert "late-cancel-turn" not in main._assistant_active


@pytest.mark.asyncio
async def test_active_chat_cancel_failure_is_not_reported_as_success(
    temp_db_for_api,
):
    import app.main as main

    class FailingCancelProvider(RecordingProvider):
        async def cancel(self, request_id):
            raise RuntimeError("adapter cancellation failed")

    provider = FailingCancelProvider()
    turn = main._AssistantTurn("failing-cancel-turn", provider=provider)
    main._assistant_active["failing-cancel-turn"] = turn

    cancelled = await main._cancel_assistant_provider("failing-cancel-turn")

    assert cancelled is False
    assert not turn.cancelled.is_set()
    main._assistant_active.pop("failing-cancel-turn", None)


class LeaseTracker:
    def __init__(self) -> None:
        self.assistant_provider = None
        self.providers = []
        self.acquires = []
        self.releases = []

    def set_assistant_provider(self, provider):
        self.providers.append(provider)

    async def acquire_local_assistant(self, owner_id):
        self.acquires.append(owner_id)

    async def release_local_assistant(self, owner_id):
        self.releases.append(owner_id)


def _local_resolved_provider(monkeypatch, main, manager_provider):
    caps = ProviderCapabilities(
        chat_stream=True,
        rewrite=True,
        vision=False,
        repository_tools=False,
        session_context=False,
        local_lifecycle=True,
    )
    provider = RecordingProvider(
        "qwen-local",
        capabilities=caps,
    )
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        caps,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())
    monkeypatch.setattr(main, "manager", manager_provider)
    manager_provider.assistant_provider = provider

    async def refresh(configured=None):
        manager_provider.set_assistant_provider(provider)
        return provider

    monkeypatch.setattr(main, "_refresh_assistant_runtime_binding", refresh)
    return provider, resolved


@pytest.mark.asyncio
async def test_qwen_factory_only_claims_lifecycle_for_managed_runtime(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("local-llm",),
        url=main.config.LLM_URL,
    )
    monkeypatch.setitem(stack.SERVICES, "llm", service)

    async def managed_status(service_id):
        assert service_id == "llm"
        return {
            "pid": 123,
            "state": "running",
            "url": main.config.LLM_URL,
        }

    monkeypatch.setattr(main.stack_manager, "status", managed_status)
    managed = await main._qwen_provider(ProviderSelection(
        use="chat",
        model="qwen3",
    ))
    assert managed.capabilities.local_lifecycle is True

    async def external_status(service_id):
        return {
            "pid": None,
            "state": "running",
            "url": main.config.LLM_URL,
        }

    monkeypatch.setattr(main.stack_manager, "status", external_status)
    unmanaged = await main._qwen_provider(ProviderSelection(
        use="chat",
        model="qwen3",
    ))
    assert unmanaged.capabilities.local_lifecycle is False
    assert unmanaged.lifecycle.unload is None
    assert unmanaged.lifecycle.reload is None


@pytest.mark.asyncio
async def test_fresh_app_binds_qwen_to_verified_reused_manager_runtime(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import stack

    class ReusedRuntime:
        externally_configured = False

        async def status(self, *, integrity_mode="fresh"):
            return LlmStatus(
                contract="kiyora-llm-runtime-v1",
                runtime_id="macos-arm64-metal-qwen",
                state="ready",
                kind="managed",
                endpoint={
                    "url": main.config.LLM_URL,
                    "reachable": True,
                    "models": ["qwen3"],
                    "expected_model_id": "qwen3",
                    "model_ready": True,
                    "http_status": 200,
                    "error": None,
                },
                completion_ready=True,
                renderer_impact="none",
                reasons=(),
            )

    service = dataclasses.replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", service)
    fresh_stack = stack.StackManager(llm_runtime_manager=ReusedRuntime())
    monkeypatch.setattr(main, "stack_manager", fresh_stack)

    provider = await main._qwen_provider(
        ProviderSelection(use="chat", model="qwen3")
    )

    assert provider.provider_id == "qwen-local"
    assert provider.models[0].id == "qwen3"
    assert provider.capabilities.local_lifecycle is True
    main.manager.set_assistant_provider(provider)

    class UnownedReplacementRuntime(ReusedRuntime):
        async def status(self, *, integrity_mode="fresh"):
            status = await super().status(integrity_mode=integrity_mode)
            return dataclasses.replace(
                status,
                state="blocked",
                kind=None,
                completion_ready=False,
                reasons=(
                    RuntimeReason(
                        code="llm_endpoint_not_owned",
                        message="Same alias is served by an unowned listener.",
                    ),
                ),
            )

    monkeypatch.setattr(
        main,
        "stack_manager",
        stack.StackManager(llm_runtime_manager=UnownedReplacementRuntime()),
    )
    with pytest.raises(AssistantProviderUnavailable):
        await main._qwen_provider(
            ProviderSelection(use="chat", model="qwen3"),
            reuse_binding=True,
        )

    class UnavailableRuntime:
        externally_configured = False

        async def status(self, *, integrity_mode="fresh"):
            status = await ReusedRuntime().status()
            return dataclasses.replace(
                status,
                state="unavailable",
                completion_ready=False,
                endpoint={
                    **status.endpoint,
                    "reachable": False,
                    "models": [],
                    "model_ready": False,
                },
            )

    monkeypatch.setattr(
        main,
        "stack_manager",
        stack.StackManager(llm_runtime_manager=UnavailableRuntime()),
    )
    with pytest.raises(AssistantProviderUnavailable):
        await main._qwen_provider(
            ProviderSelection(use="chat", model="qwen3")
        )


@pytest.mark.asyncio
async def test_startup_binding_prepares_first_local_job_before_any_chat(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import stack

    calls = []
    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("local-llm",),
        url=main.config.LLM_URL,
    )
    monkeypatch.setitem(stack.SERVICES, "llm", service)

    async def managed_status(service_id):
        return {
            "pid": 123,
            "state": "running",
            "url": main.config.LLM_URL,
        }

    async def stop_llm(service_id):
        calls.append("assistant:unload")
        return {"managed_stopped": True, "state": "stopped"}

    async def start_llm(service_id):
        calls.append("assistant:reload")
        return {"state": "starting"}

    monkeypatch.setattr(main.stack_manager, "status", managed_status)
    monkeypatch.setattr(main.stack_manager, "stop", stop_llm)
    monkeypatch.setattr(main.stack_manager, "start", start_llm)
    worker = JobManager(
        main.registry,
        main.backends,
        main.lora_registry,
    )
    monkeypatch.setattr(main, "manager", worker)

    bound = await main._refresh_assistant_runtime_binding()
    assert worker.assistant_provider is bound
    assert bound.capabilities.local_lifecycle is True

    job = temp_db_for_api.create_job({
        "id": "first-job-after-boot",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
    })

    class Backend:
        is_local = True

    class Client:
        async def free_models(self, *, cancelled=None):
            calls.append("comfy:free")
            return ComfyFreeResult(
                outcome="released",
                accepted=True,
                vram_free_before=0,
                vram_free_after=1,
                freed_bytes=1,
            )

    runtime = JobRuntimeState()
    profile = type("Profile", (), {"utility": False})()
    await worker._prepare_runtime(
        job["id"],
        Backend(),
        Client(),
        profile,
        runtime,
    )
    assert runtime.assistant_provider is bound
    assert calls == ["assistant:unload", "comfy:free"]
    assert await worker._recover_runtime(job["id"], runtime) is None
    assert calls == ["assistant:unload", "comfy:free", "assistant:reload"]
    await worker._release_local_job(job["id"])

    temp_db_for_api.set_setting("assistant_provider", "opencode")
    assert await main._refresh_assistant_runtime_binding() is None
    assert worker.assistant_provider is None


@pytest.mark.asyncio
async def test_stale_binding_refresh_cannot_overwrite_new_provider(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app.schemas import SettingsUpdate

    started = asyncio.Event()
    release = asyncio.Event()
    old_provider = RecordingProvider("qwen-local")

    async def paused_qwen(selection, *, reuse_binding=True):
        started.set()
        await release.wait()
        old_provider.capabilities = ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            local_lifecycle=True,
        )
        return old_provider

    monkeypatch.setattr(main, "_qwen_provider", paused_qwen)
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    monkeypatch.setattr(main, "manager", worker)
    probe = asyncio.create_task(main._assistant_probe("chat"))
    await asyncio.wait_for(started.wait(), timeout=1)

    await main.update_settings(SettingsUpdate(
        assistant_provider="opencode",
    ))
    assert worker.assistant_provider is None
    release.set()
    await probe

    assert temp_db_for_api.get_setting("assistant_provider") == "opencode"
    assert worker.assistant_provider is None


@pytest.mark.asyncio
async def test_stack_controls_refresh_managed_llm_binding(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import stack

    owned = False
    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("local-llm",),
        url=main.config.LLM_URL,
    )
    monkeypatch.setitem(stack.SERVICES, "llm", service)

    async def status(service_id):
        return {
            "pid": 123 if owned else None,
            "state": "running" if owned else "stopped",
            "url": main.config.LLM_URL,
        }

    async def start(service_id):
        nonlocal owned
        owned = True
        return await status(service_id)

    async def stop(service_id):
        nonlocal owned
        owned = False
        return {
            **await status(service_id),
            "managed_stopped": True,
        }

    async def all_status():
        return {
            "services": {
                "llm": await status("llm"),
                "comfy": {"id": "comfy", "state": "stopped"},
            },
            "on": owned,
            "ready": False,
        }

    monkeypatch.setattr(main.stack_manager, "status", status)
    monkeypatch.setattr(main.stack_manager, "start", start)
    monkeypatch.setattr(main.stack_manager, "stop", stop)
    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    monkeypatch.setattr(main, "manager", worker)

    started = await main.control_stack({
        "action": "start",
        "service": "llm",
    })
    assert started["services"]["llm"]["state"] == "running"
    assert worker.assistant_provider is not None
    assert worker.assistant_provider.capabilities.local_lifecycle is True

    await main.control_stack({"action": "restart", "service": "llm"})
    assert worker.assistant_provider is not None

    await main.control_stack({"action": "stop", "service": "llm"})
    assert worker.assistant_provider is None


@pytest.mark.asyncio
async def test_chat_holds_local_gpu_lease_across_stream_and_releases(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    tracker = LeaseTracker()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )
    events = []

    async def stream(request):
        events.append("stream")
        assert tracker.acquires
        yield {"type": "start", "request_id": request.request_id}
        yield {"type": "done", "session_id": request.session_id}

    async def live_ui_state(ui, admin):
        return {"assistant": {"mode": "guide"}, "browser": {}}

    monkeypatch.setattr(provider, "stream", stream)
    monkeypatch.setattr(main, "_live_ui_state", live_ui_state)
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="leased-chat",
    ))
    "".join([chunk async for chunk in response.body_iterator])

    assert events == ["stream"]
    assert tracker.providers == [provider]
    assert tracker.acquires == ["assistant:leased-chat"]
    assert tracker.releases == ["assistant:leased-chat"]
    assert main._assistant_active == {}


@pytest.mark.asyncio
async def test_enhance_holds_local_gpu_lease_across_rewrite_and_releases(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    tracker = LeaseTracker()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )
    events = []

    async def rewrite(request):
        events.append("rewrite")
        assert tracker.acquires
        return "enhanced locally"

    monkeypatch.setattr(provider, "rewrite", rewrite)
    result = await main.prompt_enhance(
        main.PromptEnhance(prompt="fog")
    )

    assert result["prompt"] == "enhanced locally"
    assert events == ["rewrite"]
    assert tracker.providers == [provider]
    assert len(tracker.acquires) == 1
    assert tracker.releases == tracker.acquires


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["stream", "rewrite"])
async def test_local_gpu_lease_releases_when_provider_fails(
    temp_db_for_api,
    monkeypatch,
    operation,
):
    import app.main as main

    tracker = LeaseTracker()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )

    async def fail_stream(request):
        raise AssistantProviderError("fake stream failure")
        yield

    async def fail_rewrite(request):
        raise AssistantProviderError("fake rewrite failure")

    monkeypatch.setattr(provider, "stream", fail_stream)
    monkeypatch.setattr(provider, "rewrite", fail_rewrite)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )

    if operation == "stream":
        response = await main.chat_message(ChatRequest(
            message="hello",
            request_id="failed-stream-lease",
        ))
        "".join([chunk async for chunk in response.body_iterator])
    else:
        with pytest.raises(main.HTTPException) as exc:
            await main.prompt_enhance(
                main.PromptEnhance(prompt="fog")
            )
        assert exc.value.status_code == 503

    assert tracker.releases == tracker.acquires
    assert len(tracker.releases) == 1


@pytest.mark.asyncio
async def test_cancelled_wait_does_not_dispatch_or_lease_provider(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    class WaitingLeaseManager(LeaseTracker):
        def __init__(self):
            super().__init__()
            self.waiting = asyncio.Event()
            self.release_wait = asyncio.Event()

        async def acquire_local_assistant(self, owner_id):
            self.acquires.append(owner_id)
            self.waiting.set()
            await self.release_wait.wait()

    tracker = WaitingLeaseManager()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )
    provider.stream_calls = 0

    async def stream(request):
        provider.stream_calls += 1
        if False:
            yield {}

    async def live_ui_state(ui, admin):
        return {"assistant": {"mode": "guide"}, "browser": {}}

    monkeypatch.setattr(provider, "stream", stream)
    monkeypatch.setattr(main, "_live_ui_state", live_ui_state)
    request_task = asyncio.create_task(main.chat_message(ChatRequest(
        message="hello",
        request_id="cancel-waiting-lease",
    )))
    await asyncio.wait_for(tracker.waiting.wait(), timeout=1)

    cancelled = await main.chat_cancel(ChatCancelRequest(
        request_id="cancel-waiting-lease",
    ))
    response = await asyncio.wait_for(request_task, timeout=1)
    frame = await anext(response.body_iterator)
    assert cancelled["cancelled"] is True
    assert '"stopped"' in frame
    assert provider.stream_calls == 0
    assert tracker.releases == []


@pytest.mark.asyncio
async def test_real_resolver_waits_for_worker_recovery_and_stop_cancels(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    available = False
    posts = 0

    def transport(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        if request.method == "GET" and request.url.path.endswith("/models"):
            if not available:
                return httpx.Response(503, request=request)
            return httpx.Response(
                200,
                request=request,
                json={"data": [{"id": "qwen3"}]},
            )
        if request.method == "POST":
            posts += 1
            payload = json.loads(request.content)
            if payload.get("stream"):
                return httpx.Response(
                    200,
                    request=request,
                    text=(
                        'data: {"choices":[{"delta":{"content":"ready"}}]}\n'
                        "data: [DONE]\n"
                    ),
                    headers={"content-type": "text/event-stream"},
                )
            return httpx.Response(
                200,
                request=request,
                json={"choices": [{"message": {"content": "enhanced"}}]},
            )
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    monkeypatch.setattr(
        main,
        "ASSISTANT_PROVIDER_TRANSPORT",
        httpx.MockTransport(transport),
    )
    caps = ProviderCapabilities(
        chat_stream=True,
        rewrite=True,
        local_lifecycle=True,
    )
    model = ProviderModel(
        id="qwen3",
        name="Qwen3 Local",
        provider="qwen-local",
        context_limit=32_768,
        compact_at=24_576,
        capabilities=caps,
    )
    provider = LocalQwenProvider(
        base_url=main.config.LLM_URL,
        model=model,
        lifecycle=LocalLLMLifecycle(
            unload=lambda: None,
            reload=lambda: None,
        ),
        transport=main.ASSISTANT_PROVIDER_TRANSPORT,
    )
    class TestManagedRuntime:
        externally_configured = False

        async def status(self, *, integrity_mode="fresh"):
            return LlmStatus(
                contract="kiyora-llm-runtime-v1",
                runtime_id="macos-arm64-metal-qwen",
                state="ready" if available else "unavailable",
                kind="managed",
                endpoint={
                    "url": main.config.LLM_URL,
                    "reachable": available,
                    "models": ["qwen3"] if available else [],
                    "expected_model_id": "qwen3",
                    "model_ready": available,
                    "http_status": 200 if available else None,
                    "error": None if available else "offline",
                },
                completion_ready=available,
                renderer_impact="none",
                reasons=(),
            )

    monkeypatch.setattr(
        main.stack_manager,
        "llm_runtime",
        TestManagedRuntime(),
    )
    worker = JobManager(
        main.registry,
        main.backends,
        main.lora_registry,
        assistant_provider=provider,
    )
    monkeypatch.setattr(main, "manager", worker)
    async with worker._runtime_condition:
        worker._local_job_owner = "gpu-job"
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )

    chat_task = asyncio.create_task(main.chat_message(ChatRequest(
        message="hello",
        request_id="wait-cancel-real-worker",
    )))
    await asyncio.sleep(0)
    assert chat_task.done() is False
    cancelled = await main.chat_cancel(ChatCancelRequest(
        request_id="wait-cancel-real-worker",
    ))
    assert cancelled["cancelled"] is True
    response = await asyncio.wait_for(chat_task, timeout=1)
    assert '"stopped"' in await anext(response.body_iterator)
    assert posts == 0

    available = True
    waiting = asyncio.create_task(main.chat_message(ChatRequest(
        message="hello after recovery",
        request_id="wait-recovery-real-worker",
    )))
    await asyncio.sleep(0)
    assert waiting.done() is False
    await worker._release_local_job("gpu-job")
    response = await asyncio.wait_for(waiting, timeout=1)
    frames = "".join([chunk async for chunk in response.body_iterator])
    assert '"ready"' in frames
    assert posts == 1

    async with worker._runtime_condition:
        worker._local_job_owner = "gpu-job"
    cancelled_enhance = asyncio.create_task(main.prompt_enhance(
        main.PromptEnhance(prompt="cancelled fog"),
    ))
    await asyncio.sleep(0)
    assert cancelled_enhance.done() is False
    cancelled_enhance.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_enhance
    assert main._assistant_active == {}
    assert posts == 1

    async with worker._runtime_condition:
        worker._local_job_owner = "gpu-job"
    enhance_task = asyncio.create_task(main.prompt_enhance(
        main.PromptEnhance(prompt="fog"),
    ))
    await asyncio.sleep(0)
    assert enhance_task.done() is False
    await worker._release_local_job("gpu-job")
    enhanced = await asyncio.wait_for(enhance_task, timeout=1)
    assert enhanced["prompt"] == "enhanced"
    assert posts == 2


@pytest.mark.asyncio
async def test_active_local_stream_cancel_reaches_provider_and_releases(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    tracker = LeaseTracker()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )
    release = asyncio.Event()
    cancelled_ids = []

    async def stream(request):
        yield {"type": "start", "request_id": request.request_id}
        await release.wait()
        yield {"type": "stopped", "request_id": request.request_id}

    async def cancel(request_id):
        cancelled_ids.append(request_id)
        release.set()
        return True

    monkeypatch.setattr(provider, "stream", stream)
    monkeypatch.setattr(provider, "cancel", cancel)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="cancel-active-lease",
    ))
    iterator = response.body_iterator
    assert '"start"' in await anext(iterator)

    cancelled = await main.chat_cancel(ChatCancelRequest(
        request_id="cancel-active-lease",
    ))
    rest = "".join([chunk async for chunk in iterator])

    assert cancelled["cancelled"] is True
    assert '"stopped"' in rest
    assert cancelled_ids == ["cancel-active-lease"]
    assert tracker.releases == tracker.acquires


@pytest.mark.asyncio
async def test_asgi_header_disconnect_releases_real_local_owner_and_turn(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    worker = JobManager(
        main.registry,
        main.backends,
        main.lora_registry,
    )
    provider = RecordingProvider(
        "qwen-local",
        capabilities=ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            local_lifecycle=True,
        ),
    )
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        provider.capabilities,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    async def refresh(configured=None):
        worker.set_assistant_provider(provider)
        return provider

    monkeypatch.setattr(main, "manager", worker)
    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())
    monkeypatch.setattr(main, "_refresh_assistant_runtime_binding", refresh)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="disconnected-on-headers",
    ))
    assert worker._local_assistant_owners == {
        "assistant:disconnected-on-headers",
    }

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            raise OSError("client disconnected before body")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "query_string": b"",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    with pytest.raises(OSError, match="client disconnected"):
        await response(scope, receive, send)

    assert worker._local_assistant_owners == set()
    assert "disconnected-on-headers" not in main._assistant_active
    assert await worker._acquire_local_job("next-local-job") is True
    await worker._release_local_job("next-local-job")


@pytest.mark.asyncio
async def test_asgi_body_disconnect_waits_for_provider_close_before_release(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    worker = JobManager(
        main.registry,
        main.backends,
        main.lora_registry,
    )
    close_started = asyncio.Event()
    finish_close = asyncio.Event()

    class BlockingCloseProvider(RecordingProvider):
        def __init__(self):
            super().__init__(
                "qwen-local",
                capabilities=ProviderCapabilities(
                    chat_stream=True,
                    rewrite=True,
                    local_lifecycle=True,
                ),
            )

        async def stream(self, request):
            yield {
                "type": "delta",
                "text": "first delta",
            }
            await asyncio.Event().wait()

        async def aclose(self):
            close_started.set()
            await finish_close.wait()

    provider = BlockingCloseProvider()
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        provider.capabilities,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    async def refresh(configured=None):
        worker.set_assistant_provider(provider)
        return provider

    monkeypatch.setattr(main, "manager", worker)
    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())
    monkeypatch.setattr(main, "_refresh_assistant_runtime_binding", refresh)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="disconnected-on-body",
    ))

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("client disconnected during body")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "query_string": b"",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    response_task = asyncio.create_task(response(scope, receive, send))
    await asyncio.wait_for(close_started.wait(), timeout=1)
    next_job = asyncio.create_task(worker._acquire_local_job("next-local-job"))
    await asyncio.sleep(0.02)
    assert next_job.done() is False
    assert worker._local_assistant_owners == {
        "assistant:disconnected-on-body",
    }

    finish_close.set()
    with pytest.raises(OSError, match="client disconnected"):
        await asyncio.wait_for(response_task, timeout=1)
    assert await asyncio.wait_for(next_job, timeout=1) is True
    assert worker._local_assistant_owners == set()
    assert "disconnected-on-body" not in main._assistant_active
    await worker._release_local_job("next-local-job")


@pytest.mark.asyncio
async def test_asgi_receive_disconnect_closes_provider_before_release(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    worker = JobManager(
        main.registry,
        main.backends,
        main.lora_registry,
    )
    waiting_for_next_delta = asyncio.Event()
    first_body_sent = asyncio.Event()
    close_started = asyncio.Event()
    finish_close = asyncio.Event()
    provider_closed = False

    class ReceiveDisconnectProvider(RecordingProvider):
        def __init__(self):
            super().__init__(
                "qwen-local",
                capabilities=ProviderCapabilities(
                    chat_stream=True,
                    rewrite=True,
                    local_lifecycle=True,
                ),
            )

        async def stream(self, request):
            yield {
                "type": "delta",
                "text": "first delta",
            }
            waiting_for_next_delta.set()
            await asyncio.Event().wait()

        async def aclose(self):
            nonlocal provider_closed
            close_started.set()
            await finish_close.wait()
            provider_closed = True

    provider = ReceiveDisconnectProvider()
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat"),
        provider.models[0],
        provider.capabilities,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    async def refresh(configured=None):
        worker.set_assistant_provider(provider)
        return provider

    monkeypatch.setattr(main, "manager", worker)
    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())
    monkeypatch.setattr(main, "_refresh_assistant_runtime_binding", refresh)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )
    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="receive-disconnect",
    ))

    async def receive():
        await first_body_sent.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if (
            message["type"] == "http.response.body"
            and message.get("body")
        ):
            first_body_sent.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/chat",
        "raw_path": b"/api/chat",
        "query_string": b"",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    response_task = asyncio.create_task(response(scope, receive, send))
    await asyncio.wait_for(waiting_for_next_delta.wait(), timeout=1)
    await asyncio.wait_for(close_started.wait(), timeout=1)
    next_job = asyncio.create_task(worker._acquire_local_job("next-local-job"))
    await asyncio.sleep(0.02)
    assert next_job.done() is False
    assert provider_closed is False
    assert worker._local_assistant_owners == {
        "assistant:receive-disconnect",
    }

    finish_close.set()
    await asyncio.wait_for(response_task, timeout=1)
    assert provider_closed is True
    assert await asyncio.wait_for(next_job, timeout=1) is True
    assert worker._local_assistant_owners == set()
    assert "receive-disconnect" not in main._assistant_active
    await worker._release_local_job("next-local-job")


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_id", ["opencode", "openai-compatible"])
async def test_non_local_provider_bypasses_gpu_lease(
    temp_db_for_api,
    monkeypatch,
    provider_id,
):
    import app.main as main
    from app import db

    tracker = LeaseTracker()
    caps = ProviderCapabilities(
        chat_stream=True,
        rewrite=True,
        local_lifecycle=True,
    )
    provider = RecordingProvider(provider_id, capabilities=caps)
    resolved = ResolvedAssistantProvider(
        provider,
        ProviderSelection(use="chat", provider=provider_id),
        provider.models[0],
        caps,
    )

    class FixedResolver:
        async def resolve(self, selection):
            return resolved

    monkeypatch.setattr(main, "assistant_provider_resolver", FixedResolver())
    monkeypatch.setattr(main, "manager", tracker)
    db.set_setting("assistant_provider", provider_id)
    db.set_setting("assistant_model", "qwen3")
    if provider_id == "openai-compatible":
        db.set_setting(
            "assistant_endpoint",
            "https://assistant.example.test/v1",
        )
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )

    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id=f"isolated-{provider_id}",
    ))
    "".join([chunk async for chunk in response.body_iterator])

    assert tracker.providers == []
    assert tracker.acquires == []
    assert tracker.releases == []


@pytest.mark.asyncio
async def test_cleanup_failures_are_logged_and_later_steps_still_run(
    temp_db_for_api,
    monkeypatch,
    caplog,
):
    import app.main as main

    tracker = LeaseTracker()
    provider, _ = _local_resolved_provider(
        monkeypatch,
        main,
        tracker,
    )
    provider_closed = False

    async def cancel(request_id):
        raise RuntimeError("cancel failed")

    async def stream(request):
        yield {"type": "done", "session_id": request.session_id}

    async def aclose():
        nonlocal provider_closed
        provider_closed = True
        raise RuntimeError("close failed")

    monkeypatch.setattr(provider, "cancel", cancel)
    monkeypatch.setattr(provider, "stream", stream)
    monkeypatch.setattr(provider, "aclose", aclose)
    monkeypatch.setattr(
        main,
        "_live_ui_state",
        lambda ui, admin: asyncio.sleep(0, result={
            "assistant": {"mode": "guide"},
            "browser": {},
        }),
    )
    caplog.set_level(logging.WARNING, logger="kiyora")

    response = await main.chat_message(ChatRequest(
        message="hello",
        request_id="cleanup-failures",
    ))
    "".join([chunk async for chunk in response.body_iterator])

    assert provider_closed is True
    assert tracker.releases == tracker.acquires
    assert "cleanup-failures" not in main._assistant_active
    assert "assistant_disconnect_cancel_failed" in caplog.text
    assert "assistant_provider_close_failed" in caplog.text


@pytest.mark.asyncio
async def test_cancel_setup_task_releases_registered_turn(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    started = asyncio.Event()

    class PausedResolver:
        async def resolve(self, selection):
            started.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(main, "assistant_provider_resolver", PausedResolver())
    task = asyncio.create_task(main.chat_message(ChatRequest(
        message="hello",
        request_id="cancelled-setup-turn",
    )))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert "cancelled-setup-turn" not in main._assistant_active


@pytest.mark.asyncio
async def test_provider_probe_has_a_short_deadline(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    class HangingResolver:
        async def resolve(self, selection):
            await asyncio.Event().wait()

    monkeypatch.setattr(main, "assistant_provider_resolver", HangingResolver())
    monkeypatch.setattr(main, "ASSISTANT_PROBE_TIMEOUT_S", 0.01)

    body = await main._assistant_probe("chat")

    assert body["available"] is False
    assert "unavailable" in body["error"].lower()
