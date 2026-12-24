"""The three model roles behind one small interface, with pacing for Groq's free plan.

Every model call goes through ChatModel.structured(), which returns a checked Pydantic
object and the tokens it used. Tests use ScriptedModel, so they never reach Groq.
"""

import asyncio
import json
import re
import time
from collections import deque
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from langchain_openai import ChatOpenAI
from openai import APIError, BadRequestError
from opentelemetry import trace
from pydantic import BaseModel, ValidationError

from hospitalops.config import Settings
from hospitalops.graph.state import Usage

tracer = trace.get_tracer("hospitalops.llm")


ACCOUNT_ID = re.compile(r"`?\borg_\w+`?")  # Groq puts it in errors, which we show and save


class Role(StrEnum):
    PLANNER = "planner"
    WRITER = "writer"
    JUDGE = "judge"


class ModelFailed(Exception):
    """The model gave no valid answer, even after the repair retry."""


class ModelUnavailable(Exception):
    """The model could not be reached or refused the request, such as at the daily limit.

    The run is not at fault, so it can be resumed later from its last checkpoint.
    """


def estimate_tokens(*texts: str) -> int:
    """A rough count, about four characters a token, used only for pacing and budgets."""
    return sum(len(text) for text in texts) // 4 + 1


class Pacer:
    """Keep one model under its requests and tokens a minute.

    It remembers what was sent in the last 60 seconds and waits until a new request fits.
    """

    def __init__(
        self,
        requests_per_minute: int,
        tokens_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.requests_per_minute = requests_per_minute
        self.tokens_per_minute = tokens_per_minute
        self.clock = clock
        self.sent: deque[tuple[float, int]] = deque()
        self.lock = asyncio.Lock()

    def wait_needed(self, tokens: int) -> float:
        """Seconds to wait before a request of this many tokens fits in the window."""
        now = self.clock()
        while self.sent and now - self.sent[0][0] >= 60:
            self.sent.popleft()
        used = sum(t for _, t in self.sent)
        if len(self.sent) < self.requests_per_minute and used + tokens <= self.tokens_per_minute:
            return 0.0
        if not self.sent:
            return 0.0  # a single request larger than the limit: send it and let Groq decide
        return 60 - (now - self.sent[0][0])

    async def acquire(self, tokens: int) -> None:
        async with self.lock:
            while (wait := self.wait_needed(tokens)) > 0:
                await asyncio.sleep(wait)
            self.sent.append((self.clock(), tokens))


class ChatModel(Protocol):
    async def structured[T: BaseModel](
        self, role: Role, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]: ...


class OpenAICompatibleModel:
    """Groq today, a Foundry deployment later: both speak the OpenAI chat API."""

    def __init__(self, settings: Settings) -> None:
        if settings.groq_api_key is None:
            raise ModelUnavailable("GROQ_API_KEY is not set. Add it as a Codespaces secret.")
        names = {
            Role.PLANNER: settings.planner_model,
            Role.WRITER: settings.writer_model,
            Role.JUDGE: settings.judge_model,
        }
        self.models = {
            role: ChatOpenAI(
                model=name,
                base_url=settings.llm_base_url,
                api_key=settings.groq_api_key,
                temperature=0,
                reasoning_effort=settings.judge_reasoning_effort
                if role is Role.JUDGE
                else settings.reasoning_effort,
                max_completion_tokens=settings.judge_max_output_tokens
                if role is Role.JUDGE
                else None,
                max_retries=3,  # the OpenAI client waits for Groq's retry-after on a 429
                timeout=90,
            )
            for role, name in names.items()
        }
        self.names = names
        # Limits are per model, so two roles on one model share one pacer.
        pacers = {
            name: Pacer(settings.requests_per_minute, settings.tokens_per_minute)
            for name in set(names.values())
        }
        pacers[settings.judge_model].requests_per_minute = min(
            settings.requests_per_minute, settings.judge_requests_per_minute
        )
        self.pacers = {role: pacers[name] for role, name in names.items()}
        self.log_prompts = settings.app_env == "dev"

    async def send(self, role: Role, runnable: Any, messages: list[Any]) -> dict[str, Any]:
        """One request. An API error becomes one of our two exceptions."""
        try:
            out: dict[str, Any] = await runnable.ainvoke(messages)
        except BadRequestError as error:
            raise ModelFailed(f"the {role} request was refused: {error.message}") from error
        except APIError as error:
            raise ModelUnavailable(
                f"the {role} model {self.names[role]} is unavailable: "
                + ACCOUNT_ID.sub("(yours)", error.message)
            ) from error
        return out

    async def structured[T: BaseModel](
        self, role: Role, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        usage = Usage()
        messages = [("system", system), ("user", user)]
        runnable = self.models[role].with_structured_output(
            schema, method="json_schema", strict=True, include_raw=True
        )
        for attempt in range(2):  # the second attempt is the one repair retry
            await self.pacers[role].acquire(estimate_tokens(system, user) + 2000)
            with tracer.start_as_current_span(f"llm {role}") as span:
                span.set_attribute("gen_ai.request.model", self.names[role])
                span.set_attribute("hospitalops.attempt", attempt + 1)
                if self.log_prompts:
                    span.set_attribute("hospitalops.prompt", user[:8000])
                out = await self.send(role, runnable, messages)
                tokens = getattr(out["raw"], "usage_metadata", None) or {}
                call = Usage(
                    model_calls=1,
                    tokens_in=tokens.get("input_tokens", 0),
                    tokens_out=tokens.get("output_tokens", 0),
                )
                span.set_attribute("gen_ai.usage.input_tokens", call.tokens_in)
                span.set_attribute("gen_ai.usage.output_tokens", call.tokens_out)
            usage += call
            parsed, error = out.get("parsed"), out.get("parsing_error")
            if isinstance(parsed, schema) and error is None:
                return parsed, usage
            messages += [
                ("assistant", str(getattr(out["raw"], "content", ""))[:2000]),
                ("user", f"That answer did not match the schema: {error}. Try again."),
            ]
        raise ModelFailed(f"the {role} gave no valid answer after a repair retry")


Responder = Callable[[str, str], BaseModel | dict[str, Any]]


def fixed(answers: list[dict[str, Any]]) -> Responder:
    """A responder that gives these answers in turn, then repeats the last one."""
    queue = list(answers)

    def respond(system: str, user: str) -> dict[str, Any]:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return respond


class ScriptedModel:
    """A fake model for tests: each role answers with a function of the prompts."""

    def __init__(self, responders: dict[Role, Responder]) -> None:
        self.responders = responders
        self.calls: list[tuple[Role, str]] = []

    @classmethod
    def from_file(cls, path: Path) -> "ScriptedModel":
        """Fixed answers from a JSON file with "planner", "writer" and "judge" keys.

        Each has one answer, or a list of answers to give in turn.
        """
        answers: dict[str, Any] = json.loads(path.read_text())
        return cls(
            {
                Role(role): fixed(answer if isinstance(answer, list) else [answer])
                for role, answer in answers.items()
            }
        )

    async def structured[T: BaseModel](
        self, role: Role, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        self.calls.append((role, user))
        answer = self.responders[role](system, user)
        try:
            parsed = schema.model_validate(
                answer.model_dump() if isinstance(answer, BaseModel) else answer
            )
        except ValidationError as error:
            raise ModelFailed(f"scripted {role} answer is invalid: {error}") from error
        usage = Usage(
            model_calls=1,
            tokens_in=estimate_tokens(system, user),
            tokens_out=estimate_tokens(parsed.model_dump_json()),
        )
        return parsed, usage
