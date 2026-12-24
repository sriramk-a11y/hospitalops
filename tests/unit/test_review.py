"""The review pause: approve, reject with notes, reject for good, and resuming later."""

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from hospitalops.config import Settings
from hospitalops.graph.build import RunResult, build_graph, run_graph
from hospitalops.graph.llm import Role, ScriptedModel
from hospitalops.graph.nodes import Deps
from hospitalops.graph.review import (
    MAX_REVIEW_ROUNDS,
    Action,
    Decision,
    StaleDecision,
    report_hash,
)
from hospitalops.graph.schemas import Report
from hospitalops.graph.state import checkpoint_serde
from tests.fakes import FakeTools, honest_writer, scripted

pytestmark = pytest.mark.anyio

QUESTION = "Why did Orthopaedics waits go up in November?"
SPANS = InMemorySpanExporter()


@pytest.fixture(scope="module", autouse=True)
def tracing() -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(SPANS))
    trace.set_tracer_provider(provider)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def takes_notes(system: str, user: str) -> Report:
    """Puts the reviewer's notes in the summary, so a test can see they arrived."""
    draft = honest_writer(system, user)
    if "The reviewer's notes:\n" in user:
        notes = user.split("The reviewer's notes:\n", 1)[1].splitlines()[0]
        draft.summary = f"Revised for: {notes}"
    return draft


class Thread:
    """One analysis, with a new graph for every step, as after a restart."""

    def __init__(self, model: ScriptedModel | None = None, **settings: Any) -> None:
        self.model = model or scripted(writer=takes_notes)
        self.tools = FakeTools()
        self.saver = InMemorySaver(serde=checkpoint_serde())
        self.settings = Settings(otel_exporter_otlp_endpoint="", **settings)

    async def step(
        self, question: str | None = None, decision: Decision | None = None
    ) -> RunResult:
        deps = Deps(self.model, self.tools, self.settings)
        return await run_graph(build_graph(self.saver), deps, "t", question, decision)

    async def decide(self, result: RunResult, action: Action, notes: str = "") -> RunResult:
        assert result.state.draft is not None
        seen = report_hash(result.state.draft)
        return await self.step(decision=Decision(action=action, draft_hash=seen, notes=notes))


async def test_the_run_pauses_and_approval_calls_no_model() -> None:
    thread = Thread()
    SPANS.clear()
    paused = await thread.step(QUESTION)
    assert paused.state.status == "awaiting_review"
    # A pause is not an error, so it must not look like one in Jaeger.
    review = [s for s in SPANS.get_finished_spans() if s.name == "step human_review"]
    assert len(review) == 1
    assert review[0].status.status_code is not StatusCode.ERROR and not review[0].events
    calls = len(thread.model.calls)
    done = await thread.decide(paused, Action.APPROVE)
    assert done.state.status == "approved"
    assert done.state.draft == paused.state.draft
    assert len(thread.model.calls) == calls


async def test_reject_with_notes_gives_a_revised_draft() -> None:
    thread = Thread()
    paused = await thread.step(QUESTION)
    again = await thread.decide(paused, Action.REJECT, "Say more about staffing.")
    assert again.state.status == "awaiting_review"
    assert again.state.review_round == 2
    assert again.state.draft is not None and paused.state.draft is not None
    assert again.state.draft.summary == "Revised for: Say more about staffing."
    assert report_hash(again.state.draft) != report_hash(paused.state.draft)
    assert [r for r, _ in thread.model.calls][-2:] == [Role.WRITER, Role.JUDGE]
    assert len(thread.tools.calls) == 4  # the same evidence, not fetched again


async def test_notes_stay_in_the_prompt_while_the_verifier_asks_for_fixes() -> None:
    def wrong_after_notes(system: str, user: str) -> Report:
        draft = takes_notes(system, user)
        if "reviewer's notes" in user and "found these problems" not in user:
            draft.findings[0].text = "The wait changed by 45.0."
        return draft

    thread = Thread(scripted(writer=wrong_after_notes))
    again = await thread.decide(await thread.step(QUESTION), Action.REJECT, "Be brief.")
    assert again.state.draft is not None and again.state.draft.summary == "Revised for: Be brief."
    assert again.state.problems == [] and again.state.revisions == 1


async def test_each_round_has_its_own_budget() -> None:
    # One round uses 3 model calls, so a budget for the whole analysis would end at 4.
    thread = Thread(max_model_calls_per_run=4)
    result = await thread.step(QUESTION)
    for _ in range(MAX_REVIEW_ROUNDS - 1):
        result = await thread.decide(result, Action.REJECT, "Again.")
        assert result.state.status == "awaiting_review" and result.state.problems == []
    assert result.state.usage.model_calls == 7  # the total still counts everything


async def test_the_last_round_allows_no_more_redrafts() -> None:
    thread = Thread()
    result = await thread.step(QUESTION)
    for _ in range(MAX_REVIEW_ROUNDS - 1):
        result = await thread.decide(result, Action.REJECT, "Again.")
    with pytest.raises(StaleDecision, match="rounds"):
        await thread.decide(result, Action.REJECT, "Once more.")
    assert (await thread.decide(result, Action.APPROVE)).state.status == "approved"


async def test_reject_for_good_ends_the_run() -> None:
    thread = Thread()
    done = await thread.decide(await thread.step(QUESTION), Action.CLOSE, "Not needed.")
    assert (done.state.status, done.state.reason) == ("rejected", "Not needed.")
    with pytest.raises(StaleDecision, match="not waiting"):
        await thread.decide(done, Action.APPROVE)


async def test_a_decision_on_an_old_draft_is_refused() -> None:
    thread = Thread()
    first = await thread.step(QUESTION)
    second = await thread.decide(first, Action.REJECT, "Shorter.")
    with pytest.raises(StaleDecision, match="changed"):
        await thread.decide(first, Action.APPROVE)
    assert (await thread.decide(second, Action.APPROVE)).state.status == "approved"


async def test_resuming_a_paused_run_without_a_decision_keeps_it_paused() -> None:
    thread = Thread()
    await thread.step(QUESTION)
    calls = len(thread.model.calls)
    still = await thread.step()
    assert still.state.status == "awaiting_review"
    assert len(thread.model.calls) == calls


def test_a_rejection_needs_notes() -> None:
    with pytest.raises(ValueError, match="notes"):
        Decision(action=Action.REJECT, draft_hash="x", notes="  ")


def test_the_hash_changes_with_any_word() -> None:
    draft = honest_writer("", "Tool results, one per line:\n\n\nPolicy passages:\n")
    assert report_hash(draft) == report_hash(draft.model_copy(deep=True))
    assert report_hash(draft) != report_hash(draft.model_copy(update={"summary": "Other."}))
