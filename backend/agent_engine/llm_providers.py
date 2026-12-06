import os
import logging
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from urllib.parse import urlsplit
from backend.config import settings

logger = logging.getLogger("agentchain.llm_providers")

class LLMProviderError(Exception):
    """Base exception for LLM provider errors."""
    pass

class PermanentProviderError(LLMProviderError):
    """A provider problem that requires human intervention."""


class UnconfiguredProviderError(PermanentProviderError):
    """Raised when an LLM provider key is unconfigured."""
    pass

class LLMProvider(ABC):
    """Abstract Base Class for Production LLM Providers."""

    @abstractmethod
    async def generate_response(
        self,
        system_instructions: str,
        user_prompt: str,
        model_name: str,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        rag_context: Optional[str] = None
    ) -> Dict[str, Any]:
        """Generates LLM output and token usage telemetry."""
        pass

    @abstractmethod
    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        """Calculates exact server-side USD cost for token consumption."""
        pass


class OpenAIProvider(LLMProvider):
    """Production OpenAI LLM Provider."""

    def __init__(self):
        self.api_key = os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY)

    async def generate_response(
        self,
        system_instructions: str,
        user_prompt: str,
        model_name: str,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        rag_context: Optional[str] = None
    ) -> Dict[str, Any]:
        if not self.api_key or self.api_key.startswith(("sk-placeholder", "sk-test")):
            raise UnconfiguredProviderError("OPENAI_API_KEY is unconfigured.")

        try:
            import httpx
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model_name,
                        "messages": [
                            {"role": "system", "content": system_instructions},
                            {"role": "user", "content": f"{rag_context + '\n\n' if rag_context else ''}{user_prompt}"}
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens
                    }
                )
                if resp.status_code != 200:
                    if resp.status_code == 429:
                        try:
                            error = resp.json().get("error", {})
                            code = error.get("code") if isinstance(error, dict) else None
                        except (ValueError, AttributeError):
                            code = None
                        if code in {"credit_balance_exhausted", "insufficient_quota", "billing_hard_limit_reached"}:
                            raise PermanentProviderError(
                                "OpenAI API credits are exhausted or spending is capped. Check API billing before retrying."
                            )
                    raise LLMProviderError(f"OpenAI API Error ({resp.status_code})")

                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                prompt_tokens = usage.get("prompt_tokens", 100)
                completion_tokens = usage.get("completion_tokens", 200)
                cost = self.calculate_cost_usdc(model_name, prompt_tokens, completion_tokens)

                return {
                    "output_text": content,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "cost_usdc": cost,
                    "model_provider": "openai",
                    "model_name": model_name
                }
        except Exception as e:
            if isinstance(e, (UnconfiguredProviderError, LLMProviderError)):
                raise e
            raise LLMProviderError(f"OpenAI Client Error: {str(e)}")

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        # Rates per 1k tokens
        pricing_rates = {
            "gpt-4o": {"prompt": 0.0025 / 1000, "completion": 0.0100 / 1000},
            "gpt-4o-mini": {"prompt": 0.00015 / 1000, "completion": 0.0006 / 1000},
            "o1-mini": {"prompt": 0.0030 / 1000, "completion": 0.0120 / 1000}
        }
        rates = pricing_rates.get(model_name, pricing_rates["gpt-4o"])
        return round((prompt_tokens * rates["prompt"]) + (completion_tokens * rates["completion"]), 6)


class AnthropicProvider(LLMProvider):
    """Production Anthropic LLM Provider."""

    def __init__(self):
        self.api_key = os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY)

    async def generate_response(
        self,
        system_instructions: str,
        user_prompt: str,
        model_name: str,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        rag_context: Optional[str] = None
    ) -> Dict[str, Any]:
        if not self.api_key or self.api_key.startswith(("sk-placeholder", "sk-test")):
            raise UnconfiguredProviderError("ANTHROPIC_API_KEY is unconfigured.")

        try:
            import httpx
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json"
                    },
                    json={
                        "model": model_name,
                        "system": system_instructions,
                        "messages": [{"role": "user", "content": f"{rag_context + '\n\n' if rag_context else ''}{user_prompt}"}],
                        "max_tokens": max_tokens,
                        "temperature": temperature
                    }
                )
                if resp.status_code != 200:
                    raise LLMProviderError(f"Anthropic API Error ({resp.status_code})")

                data = resp.json()
                content = data["content"][0]["text"]
                usage = data.get("usage", {})
                prompt_tokens = usage.get("input_tokens", 100)
                completion_tokens = usage.get("output_tokens", 200)
                cost = self.calculate_cost_usdc(model_name, prompt_tokens, completion_tokens)

                return {
                    "output_text": content,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "cost_usdc": cost,
                    "model_provider": "anthropic",
                    "model_name": model_name
                }
        except Exception as e:
            if isinstance(e, (UnconfiguredProviderError, LLMProviderError)):
                raise e
            raise LLMProviderError(f"Anthropic Client Error: {str(e)}")

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        pricing_rates = {
            "claude-3-5-sonnet-20241022": {"prompt": 0.0030 / 1000, "completion": 0.0150 / 1000},
            "claude-3-haiku-20240307": {"prompt": 0.00025 / 1000, "completion": 0.00125 / 1000}
        }
        rates = pricing_rates.get(model_name, pricing_rates["claude-3-5-sonnet-20241022"])
        return round((prompt_tokens * rates["prompt"]) + (completion_tokens * rates["completion"]), 6)


class OllamaProvider(LLMProvider):
    async def generate_response(
        self, system_instructions: str, user_prompt: str, model_name: str,
        temperature: float = 0.7, max_tokens: int = 4096, rag_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        import httpx

        base_url = settings.OLLAMA_BASE_URL.rstrip("/")
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}
                or url.username or url.password or url.path or url.query or url.fragment):
            raise UnconfiguredProviderError("Local AI requires a loopback OLLAMA_BASE_URL.")
        if model_name != settings.OLLAMA_MODEL:
            raise UnconfiguredProviderError(f"Use the installed local model {settings.OLLAMA_MODEL}.")
        prompt = f"{rag_context}\n\n{user_prompt}" if rag_context else user_prompt
        try:
            async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
                response = await client.post(f"{base_url}/api/chat", json={
                    "model": model_name,
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": system_instructions},
                        {"role": "user", "content": prompt},
                    ],
                    "options": {"temperature": temperature, "num_predict": min(max_tokens, 768), "num_ctx": 4096},
                })
                if response.status_code == 404:
                    raise UnconfiguredProviderError(f"Install {model_name} in the local Ollama server.")
                response.raise_for_status()
                result = response.json()
                content = result["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise LLMProviderError("The local model returned an empty response.")
                prompt_tokens = int(result.get("prompt_eval_count", 0))
                completion_tokens = int(result.get("eval_count", 0))
        except httpx.ConnectError:
            raise UnconfiguredProviderError("Start the local Ollama server and try again.") from None
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise LLMProviderError("The local Ollama request failed.") from None
        return {
            "output_text": content, "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens,
            "cost_usdc": 0.0, "model_provider": "local", "model_name": model_name,
        }

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        return 0.0


class GoogleProvider(LLMProvider):
    """Production Google Gemini LLM Provider."""

    def __init__(self):
        self.api_key = os.getenv("GOOGLE_API_KEY", settings.GOOGLE_API_KEY)

    async def generate_response(
        self, system_instructions: str, user_prompt: str, model_name: str,
        temperature: float = 0.7, max_tokens: int = 4096, rag_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.api_key or self.api_key.startswith(("test", "placeholder")):
            raise UnconfiguredProviderError("GOOGLE_API_KEY is unconfigured.")
        import httpx
        prompt = f"{rag_context}\n\n{user_prompt}" if rag_context else user_prompt
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                    params={"key": self.api_key},
                    json={
                        "systemInstruction": {"parts": [{"text": system_instructions}]},
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
                    },
                )
                if resp.status_code != 200:
                    raise LLMProviderError(f"Google Gemini API Error ({resp.status_code})")
                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                usage = data.get("usageMetadata", {})
                prompt_tokens = int(usage.get("promptTokenCount", 0))
                completion_tokens = int(usage.get("candidatesTokenCount", 0))
                return {
                    "output_text": text,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "cost_usdc": self.calculate_cost_usdc(model_name, prompt_tokens, completion_tokens),
                    "model_provider": "google",
                    "model_name": model_name,
                }
        except Exception as e:
            if isinstance(e, (UnconfiguredProviderError, LLMProviderError)):
                raise e
            raise LLMProviderError(f"Google Gemini Client Error: {str(e)}")

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        return round((prompt_tokens * 0.0001 / 1000) + (completion_tokens * 0.0004 / 1000), 6)


class OpenRouterProvider(LLMProvider):
    """Production OpenRouter LLM Provider."""

    def __init__(self):
        self.api_key = os.getenv("OPENROUTER_API_KEY", "")

    async def generate_response(
        self, system_instructions: str, user_prompt: str, model_name: str,
        temperature: float = 0.7, max_tokens: int = 4096, rag_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.api_key or self.api_key.startswith(("sk-placeholder", "sk-test")):
            raise UnconfiguredProviderError("OPENROUTER_API_KEY is unconfigured.")
        import httpx
        prompt = f"{rag_context}\n\n{user_prompt}" if rag_context else user_prompt
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model_name,
                        "messages": [
                            {"role": "system", "content": system_instructions},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    },
                )
                if resp.status_code != 200:
                    raise LLMProviderError(f"OpenRouter API Error ({resp.status_code})")
                data = resp.json()
                text = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                prompt_tokens = int(usage.get("prompt_tokens", 0))
                completion_tokens = int(usage.get("completion_tokens", 0))
                return {
                    "output_text": text,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "cost_usdc": 0.0,
                    "model_provider": "openrouter",
                    "model_name": model_name,
                }
        except Exception as e:
            if isinstance(e, (UnconfiguredProviderError, LLMProviderError)):
                raise e
            raise LLMProviderError(f"OpenRouter Client Error: {str(e)}")

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        return 0.0


class LLMProviderFactory:
    """Factory creating configured LLM provider instances."""

    @staticmethod
    def get_provider(provider_name: str) -> LLMProvider:
        p_name = provider_name.lower()
        if p_name == "openai":
            return OpenAIProvider()
        elif p_name == "anthropic":
            return AnthropicProvider()
        elif p_name == "google":
            return GoogleProvider()
        elif p_name == "openrouter":
            return OpenRouterProvider()
        elif p_name == "local":
            return OllamaProvider()
        else:
            raise UnconfiguredProviderError(f"Unsupported LLM provider '{provider_name}'.")

llm_provider_factory = LLMProviderFactory()
