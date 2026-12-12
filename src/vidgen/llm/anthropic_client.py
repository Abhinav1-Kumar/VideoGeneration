"""Claude implementation of LLMClient, using structured outputs (messages.parse + a Pydantic schema).

Credentials are resolved by the SDK (ANTHROPIC_API_KEY, or an `ant auth login` profile).
Server-side refusal fallbacks are enabled, so a policy decline is retried on a fallback model
inside the same call.
"""

from __future__ import annotations

import base64
import time

from .base import LLMError, LLMRequest, LLMResult, T, estimate_cost, log_request, log_result

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicLLMClient:
    def __init__(self, model: str = "claude-opus-5-5", max_tokens: int = 16000, client=None,
                 api_key: str | None = None):
        import anthropic

        self.model = model
        self.max_tokens = max_tokens
        self._anthropic = anthropic
        self._client = client or (anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic())

    async def complete(self, request: LLMRequest[T]) -> LLMResult[T]:
        log_request(self.model, request)
        started = time.monotonic()
        try:
            response = await self._client.messages.parse(
                model=self.model,
                max_tokens=request.max_tokens or self.max_tokens,
                system=request.system,
                messages=[{"role": "user", "content": _content(request)}],
                output_format=request.output_schema,
                extra_headers={"anthropic-beta": FALLBACK_BETA},
                extra_body={"fallbacks": "default"},
            )
        except self._anthropic.RateLimitError as exc:
            raise LLMError(f"rate limited: {exc}", retryable=True) from exc
        except self._anthropic.APIConnectionError as exc:
            raise LLMError(f"connection error: {exc}", retryable=True) from exc
        except self._anthropic.APIStatusError as exc:
            raise LLMError(f"API error {exc.status_code}: {exc}", retryable=exc.status_code >= 500) from exc

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise LLMError(f"model declined the request: {getattr(details, 'explanation', None) or 'no details'}")
        if response.stop_reason == "max_tokens":
            raise LLMError("output was cut off at max_tokens", retryable=False)
        output = response.parsed_output
        if output is None:
            raise LLMError("model returned no parsable output")

        usage = response.usage
        model_used = getattr(response, "model", None) or self.model
        result = LLMResult(
            output=output,
            model=model_used,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost=estimate_cost(model_used, usage.input_tokens, usage.output_tokens),
            latency_ms=int((time.monotonic() - started) * 1000),
            raw={"id": response.id, "stop_reason": response.stop_reason},
        )
        log_result(request, result)
        return result


def _content(request: LLMRequest) -> str | list[dict]:
    if not request.images:
        return request.user
    blocks: list[dict] = []
    for image in request.images:
        if image.label:
            blocks.append({"type": "text", "text": image.label})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": image.media_type,
                                                   "data": base64.standard_b64encode(image.data).decode()}})
    blocks.append({"type": "text", "text": request.user})
    return blocks
