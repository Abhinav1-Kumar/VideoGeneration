"""Agent = input schema + output schema + system prompt (a file in prompts/) + a deterministic mock.

AgentRunner is the only place that calls the LLM. It validates the output with the agent's own rules,
retries once with the error message, and records an AgentRun (input, output, tokens, cost, latency, and
the checksum of the prompt used) for every call.
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from vidgen.domain import AgentRun, PipelineRun
from vidgen.llm import LLMClient, LLMError, LLMRequest

In = TypeVar("In", bound=BaseModel)
Out = TypeVar("Out", bound=BaseModel)

PROMPTS_DIR = Path(__file__).parent / "prompts"

log = logging.getLogger(__name__)


class AgentOutputError(RuntimeError):
    pass


class Agent(Generic[In, Out]):
    name: str
    input_schema: type[In]
    output_schema: type[Out]

    def default_prompt(self) -> str:
        return (PROMPTS_DIR / f"{self.name}.md").read_text()

    def mock(self, inp: In) -> Out:
        raise NotImplementedError

    def validate(self, inp: In, out: Out) -> str | None:
        """Return an error message if `out` is unusable; the runner retries once with it."""
        return None


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class AgentRunner:
    def __init__(self, llm: LLMClient, prompt_overrides: dict[str, str] | None = None):
        self.llm = llm
        self.prompt_overrides = prompt_overrides or {}  # agent name → prompt text (evals test variants)

    def prompt(self, agent: Agent) -> str:
        return self.prompt_overrides.get(agent.name) or agent.default_prompt()

    async def run(self, session: Session, agent: Agent[In, Out], inp: In, *,
                  run: PipelineRun | None = None) -> Out:
        system = self.prompt(agent)
        user = f"Input (JSON):\n{inp.model_dump_json(indent=2)}"
        error: str | None = None
        out: Out | None = None
        for attempt in (1, 2):
            prompt = user if error is None else (
                f"{user}\n\nYour previous answer was rejected: {error}\n"
                f"Previous answer:\n{out.model_dump_json(indent=2) if out else ''}\nReturn a corrected answer."
            )
            started = time.monotonic()
            record = AgentRun(id=uuid.uuid4(), pipeline_run_id=run.id if run else None, agent=agent.name,
                              prompt_checksum=checksum(system), model=self.llm.model,
                              input={"input": inp.model_dump(mode="json"), "attempt": attempt, "previous_error": error})
            session.add(record)
            try:
                result = await self.llm.complete(LLMRequest(
                    system=system, user=prompt, output_schema=agent.output_schema, name=agent.name,
                    mock_response=lambda: agent.mock(inp)))
            except LLMError as exc:
                log.warning("agent %s failed: %s", agent.name, exc)
                record.error = str(exc)
                record.latency_ms = int((time.monotonic() - started) * 1000)
                session.flush()
                raise
            out = result.output
            record.model = result.model
            record.output = out.model_dump(mode="json")
            record.input_tokens, record.output_tokens = result.input_tokens, result.output_tokens
            record.cost = result.cost
            record.latency_ms = result.latency_ms or int((time.monotonic() - started) * 1000)
            if run is not None:
                run.actual_cost = (run.actual_cost or 0.0) + result.cost
            error = agent.validate(inp, out)
            if error is None:
                session.flush()
                return out
            log.warning("agent %s output rejected (attempt %d): %s", agent.name, attempt, error)
            record.error = f"validation: {error}"
            session.flush()
        raise AgentOutputError(f"{agent.name} produced invalid output twice: {error}")
