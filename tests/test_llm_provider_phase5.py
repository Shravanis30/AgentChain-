import httpx
import pytest
from backend.agent_engine.llm_providers import (
    llm_provider_factory, OpenAIProvider, AnthropicProvider, PermanentProviderError, UnconfiguredProviderError
)

@pytest.mark.asyncio
async def test_openai_exhausted_credits_are_not_retryable(monkeypatch):
    provider = OpenAIProvider()
    provider.api_key = "test-provider-key"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(429, json={"error": {"code": "credit_balance_exhausted"}})
    )
    async_client = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client)

    with pytest.raises(PermanentProviderError, match="Check API billing"):
        await provider.generate_response("System", "Prompt", "gpt-4o")

@pytest.mark.asyncio
async def test_unconfigured_openai_provider_raises_explicit_exception():
    provider = OpenAIProvider()
    provider.api_key = "" # Unconfigured

    with pytest.raises(UnconfiguredProviderError) as exc_info:
        await provider.generate_response(
            system_instructions="System",
            user_prompt="Prompt",
            model_name="gpt-4o"
        )
    assert "OPENAI_API_KEY is unconfigured" in str(exc_info.value)

@pytest.mark.asyncio
async def test_unconfigured_anthropic_provider_raises_explicit_exception():
    provider = AnthropicProvider()
    provider.api_key = "" # Unconfigured

    with pytest.raises(UnconfiguredProviderError) as exc_info:
        await provider.generate_response(
            system_instructions="System",
            user_prompt="Prompt",
            model_name="claude-3-5-sonnet-20241022"
        )
    assert "ANTHROPIC_API_KEY is unconfigured" in str(exc_info.value)

def test_openai_token_cost_calculation():
    provider = OpenAIProvider()
    # 1000 prompt tokens ($0.0025) + 1000 completion tokens ($0.0100) = $0.0125
    cost = provider.calculate_cost_usdc(model_name="gpt-4o", prompt_tokens=1000, completion_tokens=1000)
    assert cost == 0.0125


@pytest.mark.asyncio
async def test_groq_provider_works_with_openai_compatible_endpoint(monkeypatch):
    from backend.agent_engine.llm_providers import GroqProvider

    monkeypatch.setenv("GROQ_API_KEY", "gsk_live_test_123")
    seen_urls = []

    def handler(request: httpx.Request):
        seen_urls.append(str(request.url))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Groq response ok"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        })

    orig_client_cls = httpx.AsyncClient
    async_client = orig_client_cls(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client)

    res = await GroqProvider().generate_response("Sys", "Hello", "llama-3.3-70b-versatile")
    assert seen_urls == ["https://api.groq.com/openai/v1/chat/completions"]
    assert res["output_text"] == "Groq response ok"
    assert res["model_provider"] == "groq"


@pytest.mark.asyncio
async def test_generate_with_fallback_switches_to_groq_when_openai_exhausted(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-exhausted")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-live-backup")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def handler(request: httpx.Request):
        if "api.openai.com" in str(request.url):
            return httpx.Response(429, json={"error": {"code": "insufficient_quota"}})
        if "api.groq.com" in str(request.url):
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "Recovered via Groq"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            })
        return httpx.Response(500)

    orig_client_cls = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: orig_client_cls(transport=httpx.MockTransport(handler)),
    )

    res = await llm_provider_factory.generate_with_fallback(
        provider_name="openai",
        model_name="gpt-4o",
        system_instructions="Sys",
        user_prompt="Prompt",
    )
    assert res["output_text"] == "Recovered via Groq"
    assert res["model_provider"] == "groq"


@pytest.mark.asyncio
async def test_generate_with_fallback_reports_fallback_errors_when_all_fail(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-exhausted")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-bad-key")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def handler(request: httpx.Request):
        if "api.openai.com" in str(request.url):
            return httpx.Response(429, json={"error": {"code": "insufficient_quota"}})
        if "api.groq.com" in str(request.url):
            return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
        return httpx.Response(500)

    orig_client_cls = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: orig_client_cls(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(PermanentProviderError, match="Backup providers also failed: groq/llama-3.3-70b-versatile"):
        await llm_provider_factory.generate_with_fallback(
            provider_name="openai",
            model_name="gpt-4o",
            system_instructions="Sys",
            user_prompt="Prompt",
        )
