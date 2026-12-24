"""The steps of the workflow. Three call a model (planner, analyst_writer and verifier).

Each step reads the state and returns only the fields it changes. Its dependencies (the
model, the MCP tools, the settings) arrive through LangGraph's runtime context, so tests
can pass fakes.
"""

import asyncio
import functools
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from langgraph.errors import GraphInterrupt
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from opentelemetry import trace
from opentelemetry.trace import Status as SpanStatus
from opentelemetry.trace import StatusCode

from hospitalops.config import Settings
from hospitalops.graph.checks import check_report, refusal
from hospitalops.graph.judge import judge_problems
from hospitalops.graph.llm import (
    ChatModel,
    ModelFailed,
    ModelUnavailable,
    Role,
    estimate_tokens,
)
from hospitalops.graph.planning import check_plan
from hospitalops.graph.prompts import (
    JUDGE_SYSTEM,
    WRITER_SYSTEM,
    judge_user,
    planner_system,
    planner_user,
    writer_user,
)
from hospitalops.graph.review import MAX_REVIEW_ROUNDS, Action, Decision, report_hash
from hospitalops.graph.schemas import AnalysisPlan, JudgeReport, Report, Scope
from hospitalops.graph.state import (
    AnalysisState,
    Passage,
    Problem,
    ProblemKind,
    RetrievalTask,
    ToolCall,
    ToolResult,
    Usage,
)
from hospitalops.graph.tools import DATA_TOOLS, POLICY_TOOLS, ToolFailed

tracer = trace.get_tracer("hospitalops.graph")

MAX_PLANNER_ATTEMPTS = 3
PASSAGES_PER_QUERY = 5
MAX_PASSAGES = 8
WRITER_OUTPUT_ALLOWANCE = 3000  # tokens kept free for the report and the model's reasoning
JUDGE_OUTPUT_ALLOWANCE = 2000
JUDGE_SECONDS = 150  # then the draft goes to the reviewer without a judge


class Tools(Protocol):
    async def call(
        self, tool: str, arguments: Mapping[str, Any], *, call_id: str, allowed: frozenset[str]
    ) -> Any: ...


@dataclass
class Deps:
    model: ChatModel
    tools: Tools
    settings: Settings


type Update = dict[str, Any]


def traced[F: Callable[..., Awaitable[Update]]](step: F) -> F:
    """Wrap a step in a span named after it."""

    @functools.wraps(step)
    async def run(state: Any, *, runtime: Runtime[Deps]) -> Update:
        with tracer.start_as_current_span(
            f"step {step.__name__}", record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                return await step(state, runtime=runtime)
            except GraphInterrupt:
                raise  # LangGraph's signal for a pause: not an error, so the span stays clean
            except Exception as error:
                span.record_exception(error)
                span.set_status(SpanStatus(StatusCode.ERROR, str(error)))
                raise

    return cast(F, run)


def over_budget(usage: Usage, settings: Settings, tokens_needed: int) -> str | None:
    if usage.model_calls + 1 > settings.max_model_calls_per_run:
        return f"the run has used its {settings.max_model_calls_per_run} model calls"
    if usage.tokens + tokens_needed > settings.max_tokens_per_run:
        return (
            f"the next model call needs about {tokens_needed} tokens and the run has "
            f"{settings.max_tokens_per_run - usage.tokens} of its "
            f"{settings.max_tokens_per_run} left"
        )
    return None


@traced
async def input_guard(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    if reason := refusal(state.question):
        return {"status": "refused", "reason": reason}
    return {}


@traced
async def planner(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    deps = runtime.context
    last_plan = state.plan.model_dump_json() if state.plan and state.plan_errors else None
    system, user = planner_system(), planner_user(state.question, state.plan_errors, last_plan)
    if reason := over_budget(
        state.round_usage, deps.settings, estimate_tokens(system, user) + 1500
    ):
        return {"status": "budget_spent", "reason": reason}
    try:
        plan, usage = await deps.model.structured(Role.PLANNER, system, user, AnalysisPlan)
    except ModelFailed as error:
        return {"status": "planning_failed", "reason": str(error)}
    return {"plan": plan, "planner_attempts": state.planner_attempts + 1, "usage": usage}


@traced
async def validate_plan(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    if state.plan is None:
        return {"status": "planning_failed", "reason": "The planner returned no plan."}
    if state.plan.out_of_scope:
        return {"status": "refused", "reason": state.plan.out_of_scope}
    checked = check_plan(state.plan, runtime.context.settings.max_tool_calls_per_run)
    if checked.errors:
        update: Update = {"plan_errors": checked.errors}
        if state.planner_attempts >= MAX_PLANNER_ATTEMPTS:
            update |= {
                "status": "planning_failed",
                "reason": "The plan was still invalid after "
                f"{MAX_PLANNER_ATTEMPTS} attempts: " + "; ".join(checked.errors),
            }
        return update
    return {"calls": checked.calls, "queries": checked.queries, "plan_errors": []}


@traced
async def run_tool(call: ToolCall, *, runtime: Runtime[Deps]) -> Update:
    """One data call. A refused call becomes a gap in the evidence, not a crash."""
    result = ToolResult(call_id=call.call_id, tool=call.tool, arguments=call.arguments)
    try:
        result.output = await runtime.context.tools.call(
            call.tool, call.arguments, call_id=call.call_id, allowed=DATA_TOOLS
        )
    except ToolFailed as error:
        result.error = str(error)
    return {"tool_results": [result], "usage": Usage(tool_calls=1)}


@traced
async def retrieve_knowledge(task: RetrievalTask, *, runtime: Runtime[Deps]) -> Update:
    """Search the policies for each query, then keep the best passages across queries."""
    ranked: list[list[Passage]] = []
    gaps: list[ToolResult] = []
    for query in task.queries:
        arguments = {"question": query.text, "k": str(PASSAGES_PER_QUERY)}
        if query.department is not Scope.ALL:
            arguments["department"] = query.department.value
        call = ToolCall.create("search_policies", arguments)
        try:
            found = await runtime.context.tools.call(
                call.tool,
                {**arguments, "k": PASSAGES_PER_QUERY},
                call_id=call.call_id,
                allowed=POLICY_TOOLS,
            )
            ranked.append([Passage.model_validate(item) for item in found])
        except ToolFailed as error:
            gaps.append(ToolResult(**call.model_dump(), error=str(error)))
    # Take the best passage of each query in turn, so every query is represented.
    passages: dict[str, Passage] = {}
    for rank in range(PASSAGES_PER_QUERY):
        for found in ranked:
            if rank < len(found) and len(passages) < MAX_PASSAGES:
                passages.setdefault(found[rank].chunk_id, found[rank])
    return {
        "passages": list(passages.values()),
        "tool_results": gaps,
        "usage": Usage(tool_calls=len(task.queries)),
    }


@traced
async def collect_evidence(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    """Put the results in plan order, so the report reads the same on every run."""
    order = {call.call_id: number for number, call in enumerate(state.calls)}
    ledger = sorted(state.tool_results, key=lambda r: (order.get(r.call_id, len(order)), r.call_id))
    return {"ledger": ledger}


def writer_prompt(state: AnalysisState, problems: list[Problem]) -> str:
    fixes = [problem for problem in problems if problem.needs_fix]
    return writer_user(
        state.question, state.ledger, state.passages, state.draft, fixes, state.review_notes
    )


def writer_tokens(prompt: str) -> int:
    return estimate_tokens(WRITER_SYSTEM, prompt) + WRITER_OUTPUT_ALLOWANCE


@traced
async def analyst_writer(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    """Write the draft, or write it again to fix problems or follow the reviewer's notes."""
    deps = runtime.context
    user = writer_prompt(state, state.problems)
    try:
        if reason := over_budget(state.round_usage, deps.settings, writer_tokens(user)):
            if state.draft is None:
                return {"status": "budget_spent", "reason": reason}
            raise ModelFailed(reason)
        draft, usage = await deps.model.structured(Role.WRITER, WRITER_SYSTEM, user, Report)
    except ModelFailed as error:
        if state.draft is None:
            return {"status": "failed", "reason": str(error)}
        # There is an earlier draft, so the reviewer gets that one with its problems.
        failed = Problem(kind=ProblemKind.REDRAFT_FAILED, text=f"The last fix failed: {error}")
        return {"status": "awaiting_review", "problems": [*state.problems, failed]}
    return {"draft": draft, "usage": usage}


async def ask_judge(draft: Report, state: AnalysisState, deps: Deps) -> tuple[list[Problem], Usage]:
    """What the judge found, and what it cost. No answer is a problem, never a pass."""
    user = judge_user(draft, state.ledger, state.passages)
    needed = estimate_tokens(JUDGE_SYSTEM, user) + JUDGE_OUTPUT_ALLOWANCE
    reason = over_budget(state.round_usage, deps.settings, needed)
    if reason is None:
        try:
            async with asyncio.timeout(JUDGE_SECONDS):
                answer, usage = await deps.model.structured(
                    Role.JUDGE, JUDGE_SYSTEM, user, JudgeReport
                )
            return judge_problems(draft, answer), usage
        except (ModelFailed, ModelUnavailable) as error:
            reason = str(error)
        except TimeoutError:
            reason = f"no answer within {JUDGE_SECONDS} seconds"
    text = f"The judge did not run: {reason}"
    return [Problem(kind=ProblemKind.JUDGE_DID_NOT_RUN, text=text)], Usage()


@traced
async def verifier(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    """Check the draft with code, then with the judge. Send it back or on to the reviewer.

    The judge costs a request, so it only reads a draft that the code checks have passed,
    or one that has no fixes left and no problem that blocks approval.
    """
    if state.draft is None:
        return {"status": "failed", "reason": "The writer returned no draft."}
    settings = runtime.context.settings

    def can_fix(problems: list[Problem], usage: Usage) -> bool:
        return (
            any(problem.needs_fix for problem in problems)
            and state.revisions < settings.max_revisions
            and not over_budget(usage, settings, writer_tokens(writer_prompt(state, problems)))
        )

    problems = check_report(state.draft, state.ledger, state.passages)
    if can_fix(problems, state.round_usage):
        return {"problems": problems, "revisions": state.revisions + 1}
    if any(problem.blocking for problem in problems):
        text = "The judge did not run: the code checks already found errors."
        problems.append(Problem(kind=ProblemKind.JUDGE_DID_NOT_RUN, text=text))
        return {"problems": problems, "status": "awaiting_review"}
    judged, usage = await ask_judge(state.draft, state, runtime.context)
    problems += judged
    if can_fix(problems, state.round_usage + usage):
        return {"problems": problems, "revisions": state.revisions + 1, "usage": usage}
    return {"problems": problems, "status": "awaiting_review", "usage": usage}


@traced
async def human_review(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    """Pause until a reviewer decides, which may be hours later and in another process.

    On resume LangGraph runs this step again from its first line, so nothing with an effect
    may come before interrupt().
    """
    if state.draft is None:
        return {"status": "failed", "reason": "There is no draft to review."}
    answer = interrupt({"draft_hash": report_hash(state.draft), "round": state.review_round})
    decision = Decision.model_validate(answer)
    if decision.action is Action.APPROVE:
        return {"status": "approved"}
    if decision.action is Action.CLOSE or state.review_round >= MAX_REVIEW_ROUNDS:
        return {"status": "rejected", "reason": decision.notes}
    return {
        "status": "running",
        "review_round": state.review_round + 1,
        "review_notes": decision.notes,
        "revisions": 0,
        "round_start": state.usage,
        "problems": [problem for problem in state.problems if problem.needs_fix],
    }
