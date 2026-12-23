"""The steps of the workflow. Two call a model (planner and analyst_writer); the rest are code.

Each step reads the state and returns only the fields it changes. Its dependencies (the
model, the MCP tools, the settings) arrive through LangGraph's runtime context, so tests
can pass fakes.
"""

import functools
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from langgraph.runtime import Runtime
from opentelemetry import trace

from hospitalops.config import Settings
from hospitalops.graph.checks import check_report, refusal
from hospitalops.graph.llm import ChatModel, ModelFailed, Role, estimate_tokens
from hospitalops.graph.planning import check_plan
from hospitalops.graph.prompts import WRITER_SYSTEM, planner_system, planner_user, writer_user
from hospitalops.graph.schemas import AnalysisPlan, Report
from hospitalops.graph.state import (
    AnalysisState,
    Passage,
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


class Step[S](Protocol):
    """A step as LangGraph calls it: the state, and the runtime as a keyword."""

    __name__: str

    def __call__(self, state: S, *, runtime: Runtime[Deps]) -> Awaitable[Update]: ...


def traced[S](step: Step[S]) -> Step[S]:
    """Wrap a step in a span named after it."""

    @functools.wraps(step)
    async def run(state: S, *, runtime: Runtime[Deps]) -> Update:
        with tracer.start_as_current_span(f"step {step.__name__}"):
            return await step(state, runtime=runtime)

    return run


def over_budget(usage: Usage, settings: Settings, tokens_needed: int) -> str | None:
    if usage.model_calls + 1 > settings.max_model_calls_per_run:
        return f"the run has used its {settings.max_model_calls_per_run} model calls"
    if usage.tokens + tokens_needed > settings.max_tokens_per_run:
        return (
            f"the next model call needs about {tokens_needed} tokens and the run has "
            f"{settings.max_tokens_per_run - usage.tokens} of its {settings.max_tokens_per_run} left"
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
    system, user = planner_system(), planner_user(state.question, state.plan_errors)
    if reason := over_budget(state.usage, deps.settings, estimate_tokens(system, user) + 1500):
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
        if query.department:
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


@traced
async def analyst_writer(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    deps = runtime.context
    user = writer_user(state.question, state.ledger, state.passages)
    needed = estimate_tokens(WRITER_SYSTEM, user) + WRITER_OUTPUT_ALLOWANCE
    if reason := over_budget(state.usage, deps.settings, needed):
        return {"status": "budget_spent", "reason": reason}
    try:
        draft, usage = await deps.model.structured(Role.WRITER, WRITER_SYSTEM, user, Report)
    except ModelFailed as error:
        return {"status": "failed", "reason": str(error)}
    return {"draft": draft, "usage": usage}


@traced
async def finish(state: AnalysisState, *, runtime: Runtime[Deps]) -> Update:
    if state.draft is None:
        return {"status": "failed", "reason": "The writer returned no draft."}
    return {"status": "done", "problems": check_report(state.draft, state.ledger, state.passages)}
