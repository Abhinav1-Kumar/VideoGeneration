"""Provider-neutral interface for structured LLM calls.

Every agent in the system asks for one thing: "given this system prompt and this input, return an
object matching this Pydantic schema". Keeping the interface that narrow makes agents easy to mock,
log and evaluate.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

log = logging.getLogger("vidgen.llm")

# USD per million tokens (input, output). Source: Anthropic pricing, November 2026.
PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = PRICING_PER_MTOK.get(model, (0.0, 0.0))
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000


@dataclass(frozen=True)
class LLMImage:
    """An image shown to the model with the user message (e.g. a frame for an eval judge)."""

    data: bytes
    media_type: str = "image/png"
    label: str = ""  # short caption placed before the image, e.g. "Frame 2" or "Reference: Maya"


@dataclass
class LLMRequest(Generic[T]):
    system: str
    user: str
    output_schema: type[T]
    name: str = ""  # who is asking, for logs: an agent ("screenwriter"), a judge ("judge:shot"), "router"
    # Used only by the mock client: produces a deterministic answer without a model.
    mock_response: Callable[[], T] | None = None
    max_tokens: int | None = None
    images: list[LLMImage] = field(default_factory=list)


@dataclass
class LLMResult(Generic[T]):
    output: T
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    latency_ms: int = 0
    raw: dict = field(default_factory=dict)


class LLMError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LLMClient(Protocol):
    model: str

    async def complete(self, request: LLMRequest[T]) -> LLMResult[T]: ...


def log_request(model: str, request: LLMRequest) -> None:
    """DEBUG: everything the model receives (the fixed system prompt, the input JSON, the attached images)."""
    if not log.isEnabledFor(logging.DEBUG):
        return
    images = "".join(f"\n  {i.label or 'image'} ({i.media_type}, {len(i.data):,} bytes)" for i in request.images)
    log.debug("LLM request %s → %s (output: %s)\n--- system prompt ---\n%s\n--- user message ---\n%s%s",
              request.name or "?", model, request.output_schema.__name__, request.system, request.user,
              f"\n--- images ---{images}" if images else "")


def log_result(request: LLMRequest, result: LLMResult) -> None:
    """INFO: one line per call. DEBUG: the full output JSON."""
    log.info("LLM %s → %s: %d in / %d out tokens, $%.4f, %d ms", request.name or "?", result.model,
             result.input_tokens, result.output_tokens, result.cost, result.latency_ms)
    if log.isEnabledFor(logging.DEBUG):
        log.debug("LLM output %s\n%s", request.name or "?", result.output.model_dump_json(indent=2))
