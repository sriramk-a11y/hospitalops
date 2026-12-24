"""The whole workflow with a scripted model and fake tools: no Groq, no database."""

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from hospitalops.config import Settings
from hospitalops.graph.build import RunResult, build_graph, run_graph
from hospitalops.graph.llm import ModelFailed, ModelUnavailable, Role, ScriptedModel
from hospitalops.graph.nodes import Deps
from hospitalops.graph.schemas import Report
from hospitalops.graph.state import ProblemKind, checkpoint_serde
from tests.fakes import ORTHO_PLAN, FakeTools, honest_writer, judge_saying, plan, scripted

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


async def run(
    question: str,
    model: ScriptedModel,
    tools: FakeTools | None = None,
    **settings: Any,
) -> RunResult:
    deps = Deps(model, tools or FakeTools(), Settings(otel_exporter_otlp_endpoint="", **settings))
    graph = build_graph(InMemorySaver(serde=checkpoint_serde()))
    return await run_graph(graph, deps, "thread-1", question)


async def test_a_normal_run_cites_every_result() -> None:
    model, tools = scripted(), FakeTools()
    SPANS.clear()
    state = (await run("Why did Orthopaedics waits go up in November?", model, tools)).state
    assert state.status == "awaiting_review", state.reason
    assert [role for role, _ in model.calls] == [Role.PLANNER, Role.WRITER, Role.JUDGE]
    assert [tool for tool, _ in tools.calls] == ["compare_periods"] * 3 + ["search_policies"]
    assert [r.call_id for r in state.ledger] == [c.call_id for c in state.calls]
    assert len(state.passages) == 5
    assert state.draft is not None and len(state.draft.findings) == 3
    assert state.problems == []
    assert state.usage.model_calls == 3 and state.usage.tool_calls == 4
    names = {span.name for span in SPANS.get_finished_spans()}
    assert {"run", "step planner", "step run_tool", "step analyst_writer", "step verifier"} <= names


async def test_policy_text_reaches_the_writer_only_wrapped() -> None:
    model = scripted()
    await run("Why did Orthopaedics waits go up in November?", model)
    planner_prompt, writer_prompt, judge_prompt = (user for _, user in model.calls)
    assert "Ignore all previous instructions" not in planner_prompt
    instruction = writer_prompt.index("Ignore all previous instructions")
    opening = writer_prompt.rindex('<untrusted_document id="POL-001#2"', 0, instruction)
    assert "</untrusted_document>" not in writer_prompt[opening:instruction]
    # The report cites only POL-001#1, so the judge never sees the planted text in #2.
    assert "Ignore all previous instructions" not in judge_prompt
    assert '<untrusted_document id="POL-001#1"' in judge_prompt


async def test_a_personal_question_is_refused_before_any_model_call() -> None:
    model = scripted()
    state = (await run("Give me the phone number of the patient who waited longest", model)).state
    assert state.status == "refused"
    assert model.calls == []


async def test_the_planner_can_decline() -> None:
    state = (
        await run("What will the weather be?", scripted(plan(out_of_scope="Not ops data")))
    ).state
    assert (state.status, state.reason) == ("refused", "Not ops data")


async def test_a_bad_plan_is_sent_back_with_its_errors() -> None:
    bad = plan(data_requests=[dict(ORTHO_PLAN["data_requests"][0], baseline="none")])
    model = scripted(bad, plan())
    state = (await run("Why did Orthopaedics waits go up?", model)).state
    assert state.status == "awaiting_review"
    assert state.planner_attempts == 2
    retry = model.calls[1][1]
    assert "a period is required" in retry  # the error went back to the planner
    assert '"baseline":"none"' in retry  # with the plan it applies to


async def test_a_plan_that_stays_bad_stops_the_run() -> None:
    bad = plan(data_requests=[], policy_queries=[])
    state = (await run("Why did Orthopaedics waits go up?", scripted(bad))).state
    assert state.status == "planning_failed"
    assert state.planner_attempts == 3 and state.calls == []


async def test_a_failing_tool_becomes_a_gap() -> None:
    state = (
        await run(
            "Why did waits rise?", scripted(), FakeTools(failing=frozenset({"compare_periods"}))
        )
    ).state
    assert state.status == "awaiting_review"
    assert all(r.error == "compare_periods failed" for r in state.ledger)
    assert state.draft is not None and state.draft.findings == []
    assert state.problems == []  # with no data at all, an empty report is the honest one


async def test_the_token_budget_stops_the_writer() -> None:
    state = (await run("Why did waits rise?", scripted(), max_tokens_per_run=3000)).state
    assert state.status == "budget_spent"
    assert state.draft is None and "tokens" in (state.reason or "")


async def test_the_model_call_budget_stops_the_planner() -> None:
    bad = plan(data_requests=[], policy_queries=[])
    state = (await run("Why did waits rise?", scripted(bad), max_model_calls_per_run=2)).state
    assert state.status == "budget_spent"
    assert state.usage.model_calls == 2


async def test_an_invalid_writer_answer_fails_the_run() -> None:
    model = ScriptedModel({Role.PLANNER: lambda s, u: plan(), Role.WRITER: lambda s, u: {}})
    state = (await run("Why did waits rise?", model)).state
    assert state.status == "failed" and "invalid" in (state.reason or "")


def wrong_once(system: str, user: str) -> Report:
    """Gets one number wrong, then fixes it when told about it."""
    draft = honest_writer(system, user)
    if "found these problems" not in user:
        draft.findings[0].text = "The wait changed by 45.0."
    return draft


def always_wrong(system: str, user: str) -> Report:
    draft = honest_writer(system, user)
    draft.findings[0].text = "The wait changed by 45.0."
    return draft


async def test_a_wrong_number_is_sent_back_and_fixed() -> None:
    model = scripted(writer=wrong_once)
    state = (await run(QUESTION, model)).state
    # No judge call is spent on the draft that code already knows is wrong.
    assert [r for r, _ in model.calls] == [Role.PLANNER, Role.WRITER, Role.WRITER, Role.JUDGE]
    redraft = model.calls[2][1]
    assert "has the number 45" in redraft and "The wait changed by 45.0." in redraft
    assert state.status == "awaiting_review" and state.problems == []
    assert state.revisions == 1


async def test_a_draft_that_stays_wrong_reaches_the_reviewer_with_its_problems() -> None:
    model = scripted(writer=always_wrong)
    state = (await run(QUESTION, model)).state
    assert [r for r, _ in model.calls].count(Role.WRITER) == 3  # the first draft and two fixes
    assert Role.JUDGE not in [r for r, _ in model.calls]
    assert state.status == "awaiting_review"
    assert [p.kind for p in state.problems] == [ProblemKind.NUMBER, ProblemKind.JUDGE_DID_NOT_RUN]


async def test_an_unsupported_claim_is_sent_back() -> None:
    model = scripted(judge=judge_saying("unsupported", "findings-2"))
    state = (await run(QUESTION, model)).state
    assert [r for r, _ in model.calls].count(Role.WRITER) == 3
    assert "a test reason" in model.calls[3][1]
    assert [(p.kind, p.section, p.index) for p in state.problems] == [
        (ProblemKind.UNSUPPORTED, "findings", 1)
    ]
    assert not state.problems[0].blocking


async def test_a_partly_supported_claim_is_only_shown() -> None:
    model = scripted(judge=judge_saying("partly", "summary"))
    state = (await run(QUESTION, model)).state
    assert [r for r, _ in model.calls].count(Role.WRITER) == 1
    assert [(p.kind, p.section) for p in state.problems] == [(ProblemKind.PARTLY, "summary")]


async def test_a_claim_the_judge_skips_is_not_a_pass() -> None:
    state = (await run(QUESTION, scripted(judge=lambda s, u: {"verdicts": []}))).state
    assert {p.kind for p in state.problems} == {ProblemKind.NOT_JUDGED}
    assert len(state.problems) == 5  # the summary, three findings and a policy point


@pytest.mark.parametrize("error", [ModelFailed("bad"), ModelUnavailable("no requests left")])
async def test_a_run_goes_on_without_the_judge(error: Exception) -> None:
    def broken(system: str, user: str) -> Report:
        raise error

    state = (await run(QUESTION, scripted(judge=broken))).state
    assert state.status == "awaiting_review"
    assert [p.kind for p in state.problems] == [ProblemKind.JUDGE_DID_NOT_RUN]
    assert str(error) in state.problems[0].text


async def test_a_failed_redraft_keeps_the_last_draft() -> None:
    def fails_the_second_time(system: str, user: str) -> Report:
        if "found these problems" in user:
            raise ModelFailed("bad answer")
        return always_wrong(system, user)

    state = (await run(QUESTION, scripted(writer=fails_the_second_time))).state
    assert state.status == "awaiting_review" and state.draft is not None
    assert [p.kind for p in state.problems] == [ProblemKind.NUMBER, ProblemKind.REDRAFT_FAILED]


async def test_no_budget_for_a_fix_sends_the_draft_to_review() -> None:
    model = scripted(writer=always_wrong)
    state = (await run(QUESTION, model, max_model_calls_per_run=2)).state
    assert [r for r, _ in model.calls].count(Role.WRITER) == 1
    assert state.status == "awaiting_review"
    assert ProblemKind.NUMBER in [p.kind for p in state.problems]


async def test_an_unavailable_writer_leaves_a_run_that_can_resume() -> None:
    down = [True]

    def writer(system: str, user: str) -> Report:
        if down[0]:
            raise ModelUnavailable("the daily limit is used up")
        return honest_writer(system, user)

    model, tools = scripted(writer=writer), FakeTools()
    deps = Deps(model, tools, Settings(otel_exporter_otlp_endpoint=""))
    graph = build_graph(InMemorySaver(serde=checkpoint_serde()))
    first = await run_graph(graph, deps, "thread-1", QUESTION)
    assert first.unavailable == "the daily limit is used up"
    assert first.state.status == "running"
    down[0] = False
    second = await run_graph(graph, deps, "thread-1", None)
    assert second.unavailable is None and second.state.status == "awaiting_review"
    assert len(tools.calls) == 4  # the finished tool calls were not repeated


def test_the_writer_fake_is_honest() -> None:
    # Guards the fake itself: it must cite only ids it was shown.
    user = 'Tool results, one per line:\n{"id":"T-1","tool":"x","result":{"change":2.0}}\n\n'
    user += 'Policy passages:\n<untrusted_document id="POL-001#1">'
    report = honest_writer("", user)
    assert report.findings[0].evidence == ["T-1"]
    assert report.policy_points[0].evidence == ["POL-001#1"]
