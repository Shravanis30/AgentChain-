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
