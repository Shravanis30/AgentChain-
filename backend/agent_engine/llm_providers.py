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


def _clean_key(key: Optional[str]) -> str:
    return (key or "").strip().strip('"').strip("'")


def _is_usable_key(key: str) -> bool:
    cleaned = _clean_key(key)
    return bool(cleaned) and not cleaned.startswith(("sk-placeholder", "sk-test", "sk-mock", "test", "placeholder", "mock"))


def _short_http_error(resp) -> str:
    try:
        payload = resp.json()
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:140]
        if isinstance(payload, dict) and payload.get("message"):
            return str(payload["message"])[:140]
    except Exception:
        pass
    return (getattr(resp, "text", "") or "")[:140].strip()


class OpenAICompatibleProvider(LLMProvider):
    """Shared chat-completions implementation for OpenAI-compatible HTTP APIs."""

    provider_id: str = "openai"
    env_key_name: str = "OPENAI_API_KEY"
    base_url: str = "https://api.openai.com/v1"
    allow_custom_billing_msg: bool = False

    def __init__(self, api_key: str, base_url: Optional[str] = None):
        self.api_key = _clean_key(api_key)
        if base_url:
            self.base_url = base_url.strip().rstrip("/")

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
            raise UnconfiguredProviderError(f"{self.env_key_name} is unconfigured.")

        endpoint = f"{self.base_url.rstrip('/')}/chat/completions"
        try:
            import httpx
            async with httpx.AsyncClient(timeout=15.0) as client:
                headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
                if self.provider_id == "openrouter":
                    headers["HTTP-Referer"] = settings.FRONTEND_URL or "https://agent-chain-xi.vercel.app"
                    headers["X-Title"] = "AgentChain"
                resp = await client.post(
                    endpoint,
                    headers=headers,
                    json={
                        "model": model_name,
                        "messages": [
                            {"role": "system", "content": system_instructions},
                            {"role": "user", "content": f"{rag_context + chr(10)*2 if rag_context else ''}{user_prompt}"}
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens
                    }
                )
                if resp.status_code != 200:
                    detail = _short_http_error(resp)
                    if resp.status_code == 429:
                        try:
                            error = resp.json().get("error", {})
                            code = error.get("code") if isinstance(error, dict) else None
                        except (ValueError, AttributeError):
                            code = None
                        if self.allow_custom_billing_msg and code in {
                            "credit_balance_exhausted", "insufficient_quota", "billing_hard_limit_reached"
                        }:
                            raise PermanentProviderError(
                                "OpenAI API credits are exhausted or spending is capped. Check API billing before retrying."
                            )
                        raise LLMProviderError(f"{self.provider_id} rate limit or quota reached (429){': ' + detail if detail else ''}")
                    raise LLMProviderError(f"{self.provider_id} API Error ({resp.status_code}){': ' + detail if detail else ''}")

                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                prompt_tokens = int(usage.get("prompt_tokens", 100))
                completion_tokens = int(usage.get("completion_tokens", 200))
                cost = self.calculate_cost_usdc(model_name, prompt_tokens, completion_tokens)

                return {
                    "output_text": content,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "cost_usdc": cost,
                    "model_provider": self.provider_id,
                    "model_name": model_name
                }
        except Exception as e:
            if isinstance(e, (UnconfiguredProviderError, LLMProviderError)):
                raise e
            raise LLMProviderError(f"{self.provider_id} Client Error: {str(e)}")

    def calculate_cost_usdc(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        return 0.0


class OpenAIProvider(OpenAICompatibleProvider):
    """Production OpenAI (or OpenAI-compatible custom endpoint) LLM Provider."""

    provider_id = "openai"
    env_key_name = "OPENAI_API_KEY"
    allow_custom_billing_msg = True

    def __init__(self):
        base = os.getenv("OPENAI_BASE_URL", settings.OPENAI_BASE_URL) or "https://api.openai.com/v1"
        super().__init__(api_key=os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY), base_url=base)

    async def generate_response(
        self,
        system_instructions: str,
        user_prompt: str,
        model_name: str,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        rag_context: Optional[str] = None
    ) -> Dict[str, Any]:
        override_model = os.getenv("OPENAI_MODEL", settings.OPENAI_MODEL).strip()
        eff_model = override_model if (override_model and self.base_url != "https://api.openai.com/v1") else model_name
        res = await super().generate_response(
            system_instructions, user_prompt, eff_model, temperature, max_tokens, rag_context
        )
        res["cost_usdc"] = self.calculate_cost_usdc(eff_model, res["prompt_tokens"], res["completion_tokens"])
        return res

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
        self.api_key = _clean_key(os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY))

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
            async with httpx.AsyncClient(timeout=15.0) as client:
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
                    detail = _short_http_error(resp)
                    raise LLMProviderError(f"Anthropic API Error ({resp.status_code}){': ' + detail if detail else ''}")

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
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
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
        self.api_key = _clean_key(os.getenv("GOOGLE_API_KEY", settings.GOOGLE_API_KEY))

    async def generate_response(
        self, system_instructions: str, user_prompt: str, model_name: str,
        temperature: float = 0.7, max_tokens: int = 4096, rag_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.api_key or self.api_key.startswith(("test", "placeholder")):
            raise UnconfiguredProviderError("GOOGLE_API_KEY is unconfigured.")
        import httpx
        prompt = f"{rag_context}\n\n{user_prompt}" if rag_context else user_prompt
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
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
                    detail = _short_http_error(resp)
                    raise LLMProviderError(f"Google Gemini API Error ({resp.status_code}){': ' + detail if detail else ''}")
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


class OpenRouterProvider(OpenAICompatibleProvider):
    """Production OpenRouter LLM Provider (supports free `:free` models and multi-model routing)."""

    provider_id = "openrouter"
    env_key_name = "OPENROUTER_API_KEY"
    base_url = "https://openrouter.ai/api/v1"

    def __init__(self):
        super().__init__(api_key=os.getenv("OPENROUTER_API_KEY", settings.OPENROUTER_API_KEY))


class GroqProvider(OpenAICompatibleProvider):
    """Production Groq LLM Provider (generous free tier + sub-second Llama 3.3 inference)."""

    provider_id = "groq"
    env_key_name = "GROQ_API_KEY"
    base_url = "https://api.groq.com/openai/v1"

    def __init__(self):
        super().__init__(api_key=os.getenv("GROQ_API_KEY", settings.GROQ_API_KEY))


class LLMProviderFactory:
    """Factory creating configured LLM provider instances and resilient quota fallbacks."""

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
        elif p_name == "groq":
            return GroqProvider()
        elif p_name == "local":
            return OllamaProvider()
        else:
            raise ValueError(f"Unsupported LLM provider: {provider_name}")

    @staticmethod
    def configured_fallbacks(exclude_provider: Optional[str] = None) -> list[tuple[str, str]]:
        """Ordered list of configured backup (provider, model) pairs for quota/error failover."""
        groq_key = _clean_key(os.getenv("GROQ_API_KEY", settings.GROQ_API_KEY))
        google_key = _clean_key(os.getenv("GOOGLE_API_KEY", settings.GOOGLE_API_KEY))
        openrouter_key = _clean_key(os.getenv("OPENROUTER_API_KEY", settings.OPENROUTER_API_KEY))
        openai_key = _clean_key(os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY))
        anthropic_key = _clean_key(os.getenv("ANTHROPIC_API_KEY", settings.ANTHROPIC_API_KEY))

        groq_primary = (os.getenv("GROQ_MODEL", settings.GROQ_MODEL) or "llama-3.3-70b-versatile").strip()
        google_primary = (os.getenv("GOOGLE_MODEL", settings.GOOGLE_MODEL) or "gemini-2.5-flash").strip()
        openrouter_primary = (os.getenv("OPENROUTER_MODEL", settings.OPENROUTER_MODEL) or "openrouter/free").strip()

        raw_candidates = [
            ("groq", groq_primary, groq_key),
            ("groq", "llama-3.1-8b-instant", groq_key),
            ("google", google_primary, google_key),
            ("google", "gemini-2.0-flash", google_key),
            ("openrouter", openrouter_primary, openrouter_key),
            ("openrouter", "meta-llama/llama-3.3-70b-instruct:free", openrouter_key),
            ("openai", os.getenv("OPENAI_MODEL", settings.OPENAI_MODEL) or "gpt-4o-mini", openai_key),
            ("anthropic", "claude-haiku-4-5", anthropic_key),
            ("anthropic", "claude-3-5-haiku-20241022", anthropic_key),
        ]
        excluded = (exclude_provider or "").lower()
        seen: set[tuple[str, str]] = set()
        result: list[tuple[str, str]] = []
        for name, model, key in raw_candidates:
            if name == excluded or not _is_usable_key(key) or (name, model) in seen:
                continue
            seen.add((name, model))
            result.append((name, model))
        if excluded != "local" and settings.OLLAMA_BASE_URL:
            result.append(("local", settings.OLLAMA_MODEL))
        return result

    def resolve_default_provider_and_model(self) -> tuple[str, str]:
        """Selects the best configured default (provider, model) for newly deployed workspace agents."""
        if _is_usable_key(os.getenv("OPENAI_API_KEY", settings.OPENAI_API_KEY)):
            model = os.getenv("OPENAI_MODEL", settings.OPENAI_MODEL) or "gpt-4o"
            return ("openai", model)
        fallbacks = self.configured_fallbacks()
        if fallbacks:
            return fallbacks[0]
        return ("local", settings.OLLAMA_MODEL)

    async def generate_with_fallback(
        self,
        provider_name: str,
        model_name: str,
        system_instructions: str,
        user_prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        rag_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Calls the requested provider and automatically fails over to configured backup providers on quota/API failures."""
        primary_provider = self.get_provider(provider_name)
        try:
            return await primary_provider.generate_response(
                system_instructions=system_instructions,
                user_prompt=user_prompt,
                model_name=model_name,
                temperature=temperature,
                max_tokens=max_tokens,
                rag_context=rag_context,
            )
        except LLMProviderError as primary_err:
            fallbacks = self.configured_fallbacks(exclude_provider=provider_name)
            if not fallbacks:
                raise primary_err
            fallback_errors: list[str] = []
            for fb_provider, fb_model in fallbacks:
                logger.warning(
                    "[LLM FALLBACK] %s/%s failed (%s); failing over to %s/%s",
                    provider_name, model_name, primary_err, fb_provider, fb_model,
                )
                try:
                    return await self.get_provider(fb_provider).generate_response(
                        system_instructions=system_instructions,
                        user_prompt=user_prompt,
                        model_name=fb_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        rag_context=rag_context,
                    )
                except LLMProviderError as fb_err:
                    logger.warning("[LLM FALLBACK] %s/%s also failed: %s", fb_provider, fb_model, fb_err)
                    fallback_errors.append(f"{fb_provider}/{fb_model}: {fb_err}")
            err_cls = type(primary_err)
            raise err_cls(
                f"{primary_err} Backup providers also failed: {'; '.join(fallback_errors)}"
            ) from primary_err

llm_provider_factory = LLMProviderFactory()
