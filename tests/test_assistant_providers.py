from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from app.assistant_providers import (
    AssistantProviderCancelled,
    AssistantProviderUnavailable,
    AssistantProviderUnsupported,
    LocalLLMLifecycle,
    LocalQwenProvider,
    OpenAICompatibleProvider,
    OpenCodeProvider,
    ProviderCapabilities,
    ProviderModel,
    ProviderRequest,
)


def model(
    *,
    provider: str = "openai-compatible",
    vision: bool = False,
) -> ProviderModel:
    return ProviderModel(
        id="qwen-standard",
        name="Qwen Standard",
        provider=provider,
        context_limit=32_768,
        compact_at=24_576,
        capabilities=ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            vision=vision,
        ),
    )


def request(**kwargs) -> ProviderRequest:
    values = {
        "prompt": "make a cinematic fox",
        "model": "qwen-standard",
        "request_id": "req-test",
    }
    values.update(kwargs)
    return ProviderRequest(**values)


def _stream_response(*chunks: str, usage: dict | None = None) -> str:
    lines = [
        "data: " + json.dumps({
            "choices": [{"delta": {"content": chunk}}],
        })
        for chunk in chunks
    ]
    if usage is not None:
        lines.append("data: " + json.dumps({"choices": [], "usage": usage}))
    lines.append("data: [DONE]")
    return "\n\n".join(lines) + "\n\n"


@pytest.mark.asyncio
async def test_openai_compatible_streams_sse_and_reports_context():
    seen: dict = {}

    async def handler(incoming: httpx.Request) -> httpx.Response:
        seen["authorization"] = incoming.headers.get("authorization")
        seen["path"] = incoming.url.path
        seen["body"] = json.loads(incoming.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response(
                "cinematic ",
                "fox",
                usage={"prompt_tokens": 420, "completion_tokens": 3},
            ),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        api_key="top-secret",
        transport=httpx.MockTransport(handler),
    )

    events = [event async for event in provider.stream(request())]

    assert seen == {
        "authorization": "Bearer top-secret",
        "path": "/v1/chat/completions",
        "body": {
            "model": "qwen-standard",
            "messages": [{"role": "user", "content": "make a cinematic fox"}],
            "stream": True,
        },
    }
    assert [event["text"] for event in events if event["type"] == "delta"] == [
        "cinematic ",
        "fox",
    ]
    assert events[-1]["context"] == {
        "model": "qwen-standard",
        "tokens": 420,
        "limit": 32_768,
        "compact_at": 24_576,
    }
    assert events[0] == {"type": "start", "request_id": "req-test"}


@pytest.mark.asyncio
async def test_openai_compatible_rewrite_is_one_shot():
    async def handler(incoming: httpx.Request) -> httpx.Response:
        body = json.loads(incoming.content)
        assert body["stream"] is False
        assert body["messages"][0] == {
            "role": "system",
            "content": "Return only the image prompt.",
        }
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "  low-key portrait of a fox  "}}
                ]
            },
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    result = await provider.rewrite(
        request(system_prompt="Return only the image prompt.")
    )

    assert result == "low-key portrait of a fox"


@pytest.mark.asyncio
async def test_openai_compatible_rewrite_propagates_style():
    async def handler(incoming: httpx.Request) -> httpx.Response:
        body = json.loads(incoming.content)
        assert body["messages"][0]["content"].startswith(
            "Rewrite the user's idea as one production-ready prompt"
        )
        assert body["messages"][1]["content"] == (
            "make a cinematic fox\n\nStyle direction: noir"
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "noir fox"}}]},
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    assert await provider.rewrite(request(style="noir")) == "noir fox"


@pytest.mark.asyncio
async def test_cancel_before_stream_dispatch_prevents_post():
    calls = 0

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response("unexpected"),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )
    stream = provider.stream(request())

    assert (await anext(stream))["type"] == "start"
    assert await provider.cancel("req-test") is True
    assert (await anext(stream))["type"] == "stopped"
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert calls == 0


@pytest.mark.asyncio
async def test_cancel_before_new_producer_starts_cannot_hang():
    calls = 0

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response("unexpected"),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )
    stream = provider.stream(request())
    assert (await anext(stream))["type"] == "start"
    assert (await anext(stream))["type"] == "mode"

    next_item = asyncio.create_task(anext(stream))
    cancel = asyncio.create_task(provider.cancel("req-test"))
    cancelled, outcome = await asyncio.gather(cancel, next_item)

    assert cancelled is True
    assert outcome["type"] == "stopped"
    assert calls == 0


@pytest.mark.asyncio
async def test_cancel_after_committed_success_is_rejected():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response("answer"),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )
    stream = provider.stream(request())
    assert (await anext(stream))["type"] == "start"
    assert (await anext(stream))["type"] == "mode"
    assert (await anext(stream)) == {"type": "delta", "text": "answer"}

    assert await provider.cancel("req-test") is False
    assert (await anext(stream))["type"] == "done"
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


@pytest.mark.asyncio
async def test_cancel_stream_before_response_headers_stops_dispatch_task():
    entered = asyncio.Event()
    never = asyncio.Event()

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        entered.set()
        await never.wait()
        raise AssertionError("unreachable")

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    async def consume() -> list[dict]:
        return [event async for event in provider.stream(request())]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(entered.wait(), timeout=1)

    assert await provider.cancel("req-test") is True
    events = await asyncio.wait_for(task, timeout=1)
    assert events[-1]["type"] == "stopped"


@pytest.mark.asyncio
async def test_cancel_rewrite_before_response_headers_stops_dispatch_task():
    entered = asyncio.Event()
    never = asyncio.Event()

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        entered.set()
        await never.wait()
        raise AssertionError("unreachable")

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )
    task = asyncio.create_task(provider.rewrite(request()))
    await asyncio.wait_for(entered.wait(), timeout=1)

    assert await provider.cancel("req-test") is True
    with pytest.raises(AssistantProviderCancelled):
        await asyncio.wait_for(task, timeout=1)


class BlockingJSON(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.closed = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.entered.set()
        await self.closed.wait()
        yield b"{}"

    async def aclose(self) -> None:
        self.closed.set()


@pytest.mark.asyncio
async def test_openai_compatible_rewrite_is_cancellable():
    body = BlockingJSON()

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=body)

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )
    task = asyncio.create_task(provider.rewrite(request()))
    await asyncio.wait_for(body.entered.wait(), timeout=1)

    assert await provider.cancel("req-test") is True
    with pytest.raises(AssistantProviderCancelled):
        await asyncio.wait_for(task, timeout=1)


class BlockingSSE(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.closed = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        self.entered.set()
        await self.closed.wait()

    async def aclose(self) -> None:
        self.closed.set()


@pytest.mark.asyncio
async def test_openai_compatible_cancel_closes_stream():
    body = BlockingSSE()

    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=body,
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    async def consume() -> list[dict]:
        return [event async for event in provider.stream(request())]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(body.entered.wait(), timeout=1)

    assert await provider.cancel("req-test") is True
    events = await asyncio.wait_for(task, timeout=1)

    assert any(event.get("text") == "partial" for event in events)
    assert events[-1]["type"] == "stopped"
    assert await provider.cancel("req-test") is False


@pytest.mark.asyncio
async def test_probe_reports_unavailable_without_exposing_secret():
    secret = "Bearer do-not-print-this"

    async def handler(incoming: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(secret, request=incoming)

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        api_key=secret,
        transport=httpx.MockTransport(handler),
    )

    status = await provider.probe()

    assert status.available is False
    assert status.reason == "assistant provider endpoint is unavailable"
    assert secret not in repr(status)
    assert secret not in str(status.as_dict())
    assert "do-not-print-this" not in repr(provider)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (401, "authentication failed"),
        (404, "does not support"),
        (429, "rate limit"),
        (503, "unavailable"),
    ],
)
async def test_openai_errors_are_bounded_and_secret_safe(status_code, message):
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            text="private response with credential=top-secret",
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        api_key="top-secret",
        transport=httpx.MockTransport(handler),
    )

    events = [event async for event in provider.stream(request())]

    assert events[-1]["type"] == "error"
    assert message in events[-1]["error"]
    assert "private response" not in events[-1]["error"]
    assert "top-secret" not in events[-1]["error"]


@pytest.mark.asyncio
async def test_provider_rejects_unknown_models_and_unsupported_images():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        raise AssertionError("unsupported requests must not reach the endpoint")

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(AssistantProviderUnsupported, match="model"):
        _ = [
            event
            async for event in provider.stream(request(model="other"))
        ]
    with pytest.raises(AssistantProviderUnsupported, match="images"):
        _ = [
            event
            async for event in provider.stream(
                request(image_payload={"data": "data:image/png;base64,AA=="})
            )
        ]
    assert await provider.cancel("req-test") is False


@pytest.mark.asyncio
async def test_openai_compatible_image_request_is_provider_gated():
    async def handler(incoming: httpx.Request) -> httpx.Response:
        body = json.loads(incoming.content)
        assert body["messages"][0]["content"][1]["image_url"]["url"] == (
            "data:image/png;base64,AA=="
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response("described"),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(vision=True),),
        capabilities=ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            vision=True,
        ),
        transport=httpx.MockTransport(handler),
    )

    events = [
        event
        async for event in provider.stream(
            request(image_payload={"data": "data:image/png;base64,AA=="})
        )
    ]

    assert any(event.get("text") == "described" for event in events)


@pytest.mark.asyncio
async def test_stream_requires_terminal_signal_and_preserves_partial_delta():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text='data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    events = [event async for event in provider.stream(request())]

    assert events[2] == {"type": "delta", "text": "partial"}
    assert events[-1] == {
        "type": "error",
        "error": "assistant provider stream ended before a completion signal",
    }


@pytest.mark.asyncio
async def test_stream_without_usage_does_not_report_measured_zero():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_stream_response("answer"),
        )

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    events = [event async for event in provider.stream(request())]

    assert events[-1]["tokens"] is None
    assert events[-1]["context"]["tokens"] is None


@pytest.mark.asyncio
async def test_probe_requires_configured_model_membership():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "different-model"}]})

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    status = await provider.probe()

    assert status.available is False
    assert "not available" in (status.reason or "")


@pytest.mark.asyncio
async def test_generic_provider_rejects_admin_before_dispatch():
    async def handler(_incoming: httpx.Request) -> httpx.Response:
        raise AssertionError("unsupported admin request reached endpoint")

    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1",
        models=(model(),),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(AssistantProviderUnsupported, match="admin"):
        _ = [
            event async for event in provider.stream(request(admin=True))
        ]


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "file:///tmp/assistant",
        "https://user:secret@example.test/v1",
        "https://example.test/v1?token=secret",
    ],
)
def test_invalid_endpoint_configuration_is_rejected(base_url):
    with pytest.raises(AssistantProviderUnavailable):
        OpenAICompatibleProvider(
            base_url=base_url,
            models=(model(),),
        )


@pytest.mark.asyncio
async def test_local_qwen_lifecycle_hooks_are_optional_and_awaited():
    calls: list[str] = []

    async def unload() -> None:
        calls.append("unload")

    def reload() -> None:
        calls.append("reload")

    provider = LocalQwenProvider(
        base_url="http://127.0.0.1:8080/v1",
        model=model(provider="qwen-local"),
        lifecycle=LocalLLMLifecycle(unload=unload, reload=reload),
    )

    await provider.unload()
    await provider.reload()

    assert calls == ["unload", "reload"]
    assert provider.capabilities.local_lifecycle is True
    with pytest.raises(AssistantProviderUnsupported, match="hook"):
        without_hooks = LocalQwenProvider(
            base_url="http://127.0.0.1:8080/v1",
            model=model(provider="qwen-local"),
        )
        assert without_hooks.capabilities.local_lifecycle is False
        await without_hooks.unload()


@pytest.mark.asyncio
async def test_opencode_provider_preserves_chat_manager_contract():
    class Manager:
        def __init__(self) -> None:
            self.stream_args: dict | None = None
            self.rewrite_args = None
            self.cancelled: list[str] = []

        async def stream(self, **kwargs):
            self.stream_args = kwargs
            yield {"type": "start", "request_id": kwargs["request_id"]}
            yield {"type": "delta", "text": "answer"}

        async def rewrite_prompt(
            self,
            prompt,
            style=None,
            *,
            model=None,
            request_id=None,
        ):
            self.rewrite_args = (prompt, style, model, request_id)
            return "rewritten"

        async def cancel(self, request_id):
            self.cancelled.append(request_id)
            return True

    manager = Manager()
    provider = OpenCodeProvider(
        manager,
        models=(model(provider="opencode"),),
        available=lambda: True,
    )
    selected = request(
        session_id="ses-1",
        admin=True,
        workspace=True,
        agent="kira-admin",
        ui_state={"settings": {"nsfw_enabled": False}},
    )

    events = [event async for event in provider.stream(selected)]
    rewritten = await provider.rewrite(request(style="noir"))
    cancelled = await provider.cancel("req-test")
    status = await provider.probe()

    assert events[-1] == {"type": "delta", "text": "answer"}
    assert manager.stream_args["admin"] is True
    assert manager.stream_args["workspace"] is True
    assert manager.stream_args["agent"] == "kira-admin"
    assert rewritten == "rewritten"
    assert manager.rewrite_args == (
        "make a cinematic fox",
        "noir",
        "qwen-standard",
        "req-test",
    )
    assert cancelled is True
    assert status.available is True


@pytest.mark.asyncio
async def test_chat_manager_exposes_opencode_provider_without_changing_defaults(
    monkeypatch,
):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    manager = chat.ChatManager()

    adapter = manager.as_provider()
    status = await adapter.probe()

    assert adapter.provider_id == "opencode"
    assert status.available is True
    assert [item.id for item in adapter.models] == [
        item["id"] for item in chat.CURATED_MODELS
    ]
    assert chat.default_model(False) == chat.CURATED_MODELS[0]["id"]


@pytest.mark.asyncio
async def test_chat_manager_rewrite_does_not_return_partial_text_after_stop(
    monkeypatch,
):
    from app import chat

    manager = chat.ChatManager()

    async def stream(**kwargs):
        assert kwargs["request_id"] == "rewrite-cancelled"
        yield {"type": "delta", "text": "partial prompt"}
        yield {
            "type": "stopped",
            "session_id": "ses-test",
            "request_id": "rewrite-cancelled",
        }

    monkeypatch.setattr(manager, "stream", stream)

    with pytest.raises(chat.ChatError, match="cancelled"):
        await manager.rewrite_prompt(
            "fog over a lake",
            request_id="rewrite-cancelled",
        )
