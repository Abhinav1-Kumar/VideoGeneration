"""Offline LLM client. Returns the request's `mock_response()`, so each agent supplies its own
deterministic fake output. Token counts are rough estimates (4 chars per token) so cost reports
still have numbers in them."""

from __future__ import annotations

import time

from .base import LLMError, LLMRequest, LLMResult, T, log_request, log_result


class MockLLMClient:
    model = "mock-llm"

    def __init__(self) -> None:
        self.calls: list[LLMRequest] = []

    async def complete(self, request: LLMRequest[T]) -> LLMResult[T]:
        self.calls.append(request)
        log_request(self.model, request)
        started = time.monotonic()
        if request.mock_response is None:
            raise LLMError(f"no mock response for {request.output_schema.__name__}")
        output = request.output_schema.model_validate(request.mock_response().model_dump())
        result = LLMResult(
            output=output,
            model=self.model,
            input_tokens=(len(request.system) + len(request.user)) // 4,
            output_tokens=len(output.model_dump_json()) // 4,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        log_result(request, result)
        return result
