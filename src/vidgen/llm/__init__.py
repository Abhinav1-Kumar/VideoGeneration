from .base import PRICING_PER_MTOK, LLMClient, LLMError, LLMImage, LLMRequest, LLMResult, estimate_cost
from .mock import MockLLMClient


def make_llm_client(backend: str, model: str, max_tokens: int = 16000, api_key: str | None = None) -> LLMClient:
    if backend == "mock":
        return MockLLMClient()
    if backend == "anthropic":
        from .anthropic_client import AnthropicLLMClient

        return AnthropicLLMClient(model=model, max_tokens=max_tokens, api_key=api_key)
    raise ValueError(f"unknown LLM backend {backend!r}")


__all__ = [
    "PRICING_PER_MTOK", "LLMClient", "LLMError", "LLMImage", "LLMRequest", "LLMResult", "MockLLMClient",
    "estimate_cost", "make_llm_client",
]
