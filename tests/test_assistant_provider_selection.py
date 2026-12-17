from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from app.assistant_providers import (
    AssistantProvider,
    AssistantProviderUnavailable,
    AssistantProviderUnsupported,
    ProviderCapabilities,
    ProviderModel,
    ProviderRequest,
    ProviderResolver,
    ProviderSelection,
    ProviderStatus,
)


class FakeProvider(AssistantProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        capabilities: ProviderCapabilities | None = None,
        available: bool = True,
        status_model: str | None = None,
        model_id: str = "model-a",
    ) -> None:
        self.provider_id = provider_id
        self.name = provider_id
        self.available = available
        self.status_model = status_model
        model_caps = capabilities or ProviderCapabilities(
            chat_stream=True,
            rewrite=True,
            vision=True,
            tool_calls=True,
            repository_tools=True,
        )
        super().__init__(
            models=(
                ProviderModel(
                    id=model_id,
                    name=f"Safe {model_id}",
                    provider=provider_id,
                    context_limit=32_768,
                    compact_at=24_576,
                    capabilities=model_caps,
                ),
            ),
            capabilities=model_caps,
        )

    async def probe(self, model_id: str | None = None) -> ProviderStatus:
        selected = self.model_info(model_id).id if model_id else self.models[0].id
        return ProviderStatus(
            available=self.available,
            reason=None if self.available else "endpoint secret=do-not-leak",
            model=self.status_model or selected,
        )

    async def stream(self, request: ProviderRequest) -> AsyncIterator[dict]:
        if False:
            yield {"request": request}

    async def rewrite(self, request: ProviderRequest) -> str:
        return request.prompt

    async def cancel(self, request_id: str) -> bool:
        return bool(request_id)


def resolver_for(providers: dict[str, FakeProvider], calls: list[str]):
    return ProviderResolver({
        provider_id: (
            lambda selection, provider=provider, key=provider_id: (
                calls.append(key) or provider
            )
        )
        for provider_id, provider in providers.items()
    })


@pytest.mark.asyncio
@pytest.mark.parametrize("use", ["chat", "enhance"])
async def test_absent_provider_uses_qwen_local_despite_legacy_metadata(use):
    calls: list[str] = []
    providers = {
        "qwen-local": FakeProvider("qwen-local"),
        "opencode": FakeProvider("opencode"),
        "openai-compatible": FakeProvider("openai-compatible"),
    }
    resolver = resolver_for(providers, calls)

    resolved = await resolver.resolve(ProviderSelection(
        use=use,
        legacy_engine="lumi",
        legacy_session_provider="opencode",
    ))

    assert calls == ["qwen-local"]
    assert resolved.provider is providers["qwen-local"]
    assert resolved.selection.is_explicit is False
    assert resolved.public_info()["selection"] == {
        "use": use,
        "provider": "qwen-local",
        "model": None,
        "explicit": False,
        "vision": False,
        "admin": False,
        "workspace": False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_id", ["opencode", "openai-compatible"])
async def test_explicit_provider_uses_only_that_factory(provider_id):
    calls: list[str] = []
    providers = {
        "qwen-local": FakeProvider("qwen-local"),
        "opencode": FakeProvider("opencode"),
        "openai-compatible": FakeProvider("openai-compatible"),
    }
    resolver = resolver_for(providers, calls)

    resolved = await resolver.resolve(ProviderSelection(
        use="chat",
        provider=provider_id,
        legacy_engine="lumi",
        legacy_session_provider="opencode",
    ))

    assert calls == [provider_id]
    assert resolved.provider is providers[provider_id]
    assert resolved.selection.is_explicit is True


@pytest.mark.asyncio
async def test_async_factory_is_supported():
    provider = FakeProvider("qwen-local")

    async def factory(_selection):
        return provider

    resolved = await ProviderResolver({"qwen-local": factory}).resolve(
        ProviderSelection(use="chat")
    )

    assert resolved.provider is provider


@pytest.mark.asyncio
async def test_effective_capabilities_intersect_adapter_and_model():
    model_capabilities = ProviderCapabilities(
        chat_stream=True,
        rewrite=True,
        vision=True,
        tool_calls=True,
        repository_tools=True,
        session_context=True,
        local_lifecycle=True,
    )
    adapter_capabilities = ProviderCapabilities(
        chat_stream=True,
        rewrite=True,
        vision=False,
        tool_calls=False,
        repository_tools=False,
        session_context=True,
        local_lifecycle=True,
    )

    class SplitCapabilitiesProvider(FakeProvider):
        def __init__(self) -> None:
            super().__init__(
                "openai-compatible",
                capabilities=adapter_capabilities,
            )
            self._models = (
                ProviderModel(
                    id="model-a",
                    name="Model with broad capabilities",
                    provider="openai-compatible",
                    context_limit=32_768,
                    compact_at=24_576,
                    capabilities=model_capabilities,
                ),
            )

    provider = SplitCapabilitiesProvider()
    resolver = ProviderResolver({
        "openai-compatible": lambda selection: provider,
    })

    resolved = await resolver.resolve(ProviderSelection(
        use="chat",
        provider="openai-compatible",
    ))
    metadata = resolved.public_info()

    expected = {
        "chat_stream": True,
        "rewrite": True,
        "vision": False,
        "tool_calls": False,
        "repository_tools": False,
        "session_context": True,
        "local_lifecycle": True,
    }
    assert resolved.capabilities.as_dict() == expected
    assert metadata["capabilities"] == expected
    assert metadata["model"]["capabilities"] == expected

    with pytest.raises(AssistantProviderUnsupported, match="vision"):
        await resolver.resolve(ProviderSelection(
            use="chat",
            provider="openai-compatible",
            vision=True,
        ))
    with pytest.raises(AssistantProviderUnsupported, match="mode"):
        await resolver.resolve(ProviderSelection(
            use="chat",
            provider="openai-compatible",
            admin=True,
        ))


@pytest.mark.asyncio
async def test_unavailable_explicit_provider_never_falls_back():
    calls: list[str] = []
    resolver = resolver_for(
        {
            "qwen-local": FakeProvider("qwen-local"),
            "opencode": FakeProvider("opencode", available=False),
        },
        calls,
    )

    with pytest.raises(AssistantProviderUnavailable, match="unavailable"):
        await resolver.resolve(ProviderSelection(
            use="chat",
            provider="opencode",
        ))

    assert calls == ["opencode"]


@pytest.mark.asyncio
async def test_unavailable_default_provider_never_tries_endpoint():
    calls: list[str] = []
    resolver = resolver_for(
        {
            "qwen-local": FakeProvider("qwen-local", available=False),
            "openai-compatible": FakeProvider("openai-compatible"),
        },
        calls,
    )

    with pytest.raises(AssistantProviderUnavailable, match="unavailable"):
        await resolver.resolve(ProviderSelection(use="enhance"))

    assert calls == ["qwen-local"]


@pytest.mark.asyncio
async def test_missing_model_is_a_no_fit_error_without_fallback():
    calls: list[str] = []
    resolver = resolver_for(
        {
            "qwen-local": FakeProvider("qwen-local"),
            "openai-compatible": FakeProvider("openai-compatible"),
        },
        calls,
    )

    with pytest.raises(AssistantProviderUnavailable, match="model"):
        await resolver.resolve(ProviderSelection(
            use="chat",
            model="missing-model",
        ))

    assert calls == ["qwen-local"]


@pytest.mark.asyncio
async def test_probe_must_confirm_selected_model():
    calls: list[str] = []
    resolver = resolver_for(
        {
            "qwen-local": FakeProvider(
                "qwen-local",
                status_model="different-model",
            ),
            "openai-compatible": FakeProvider("openai-compatible"),
        },
        calls,
    )

    with pytest.raises(AssistantProviderUnavailable, match="unavailable"):
        await resolver.resolve(ProviderSelection(use="enhance"))

    assert calls == ["qwen-local"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("use", "selection", "message"),
    [
        ("chat", {"admin": True}, "mode"),
        ("chat", {"workspace": True}, "mode"),
        ("chat", {"vision": True}, "vision"),
        ("enhance", {}, "rewrite"),
    ],
)
async def test_unsupported_operation_or_mode_fails_before_probe(
    use,
    selection,
    message,
):
    capabilities = ProviderCapabilities(
        chat_stream=use != "enhance",
        rewrite=use != "enhance",
        vision=False,
        repository_tools=False,
    )

    class TrackingProvider(FakeProvider):
        def __init__(self) -> None:
            super().__init__("qwen-local", capabilities=capabilities)
            self.probes = 0

        async def probe(self, model_id: str | None = None) -> ProviderStatus:
            self.probes += 1
            return await super().probe(model_id)

    provider = TrackingProvider()
    resolver = ProviderResolver({"qwen-local": lambda selection: provider})

    with pytest.raises(AssistantProviderUnsupported, match=message):
        await resolver.resolve(ProviderSelection(use=use, **selection))

    assert provider.probes == 0


@pytest.mark.asyncio
async def test_factory_and_probe_errors_are_secret_safe():
    secret = "https://user:password@example.test/v1?key=secret"

    def factory(_selection):
        raise AssistantProviderUnavailable(secret)

    resolver = ProviderResolver({"qwen-local": factory})

    with pytest.raises(AssistantProviderUnavailable) as exc:
        await resolver.resolve(ProviderSelection(use="chat"))

    assert secret not in str(exc.value)
    assert exc.value.__cause__ is None


@pytest.mark.asyncio
async def test_probe_exception_is_secret_safe():
    secret = "Authorization: Bearer do-not-leak"

    class FailingProbe(FakeProvider):
        async def probe(self, model_id: str | None = None) -> ProviderStatus:
            raise AssistantProviderUnavailable(secret)

    provider = FailingProbe("qwen-local")
    resolver = resolver_for({"qwen-local": provider}, [])

    with pytest.raises(AssistantProviderUnavailable) as exc:
        await resolver.resolve(ProviderSelection(use="chat"))

    assert secret not in str(exc.value)
    assert exc.value.__cause__ is None
    assert "unavailable" in str(exc.value)

    provider = FakeProvider("qwen-local", available=False)
    provider.status_model = secret
    resolver = resolver_for({"qwen-local": provider}, [])

    with pytest.raises(AssistantProviderUnavailable) as exc:
        await resolver.resolve(ProviderSelection(use="chat"))

    assert secret not in str(exc.value)


@pytest.mark.asyncio
async def test_resolution_public_metadata_contains_no_provider_secrets():
    class SecretProvider(FakeProvider):
        endpoint = "https://example.test/v1?token=secret"
        api_key = "secret-key"

    calls: list[str] = []
    provider = SecretProvider("openai-compatible")
    resolver = resolver_for({"openai-compatible": provider}, calls)

    resolved = await resolver.resolve(ProviderSelection(
        use="chat",
        provider="openai-compatible",
    ))
    metadata = repr(resolved.public_info())

    assert "secret" not in metadata
    assert "example.test" not in metadata
    assert calls == ["openai-compatible"]


@pytest.mark.asyncio
async def test_unregistered_explicit_provider_is_clear_and_does_not_fallback():
    calls: list[str] = []
    resolver = resolver_for({"qwen-local": FakeProvider("qwen-local")}, calls)

    with pytest.raises(AssistantProviderUnsupported, match="not registered"):
        await resolver.resolve(ProviderSelection(
            use="chat",
            provider="unknown-provider",
        ))

    assert calls == []
