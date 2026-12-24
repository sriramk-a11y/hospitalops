"""Wire the steps into a LangGraph StateGraph, and run it with a Postgres checkpointer.

    input_guard -> planner -> validate_plan --(plan has problems, retry)--> planner
                                   |
                                   +-- Send, in parallel --> run_tool (one per call)
                                   |                         retrieve_knowledge
                                   v
                         collect_evidence -> analyst_writer <--> verifier -> human_review
                                                    ^                          |
                                                    +---- reject with notes ---+

Any step can end the run early by setting a status other than "running".
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, RetryPolicy, Send
from opentelemetry import trace

from hospitalops.config import Settings
from hospitalops.graph import nodes
from hospitalops.graph.llm import ChatModel, ModelUnavailable
from hospitalops.graph.nodes import Deps, Tools
from hospitalops.graph.review import Decision, check_decision
from hospitalops.graph.state import AnalysisState, RetrievalTask, checkpoint_serde

tracer = trace.get_tracer("hospitalops.graph")

# A safety net under the budgets: no run should ever need this many steps.
RECURSION_LIMIT = 40


def running_or_end(next_step: str) -> Any:
    def route(state: AnalysisState) -> str:
        return next_step if state.status == "running" else END

    return route


def after_writer(state: AnalysisState) -> str:
    # A failed redraft goes straight to the reviewer, who gets the last draft that worked.
    return {"running": "verifier", "awaiting_review": "human_review"}.get(state.status, END)


def after_verifier(state: AnalysisState) -> str:
    # The Verifier leaves the status at "running" only when it wants a fix.
    return {"running": "analyst_writer", "awaiting_review": "human_review"}.get(state.status, END)


def after_validation(state: AnalysisState) -> str | Sequence[Send]:
    if state.status != "running":
        return END
    if state.plan_errors:
        return "planner"
    sends = [Send("run_tool", call) for call in state.calls]
    if state.queries:
        sends.append(Send("retrieve_knowledge", RetrievalTask(queries=state.queries)))
    return sends


def build_graph(
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[AnalysisState, Deps, AnalysisState, AnalysisState]:
    graph = StateGraph(AnalysisState, context_schema=Deps)
    graph.add_node("input_guard", nodes.input_guard)
    graph.add_node("planner", nodes.planner, timeout=120)
    graph.add_node("validate_plan", nodes.validate_plan)
    # Retry only unexpected failures such as a dropped connection. A tool that refuses the
    # call is not retried: run_tool records that as a gap.
    retry = RetryPolicy(max_attempts=3, initial_interval=1.0)
    # These two receive a Send payload, not the state. LangGraph reads the payload's type
    # (ToolCall, RetrievalTask) from the type hint of each step's first argument. Its type
    # stubs do not cover a step whose input differs from the state, hence the ignores.
    graph.add_node("run_tool", nodes.run_tool, retry_policy=retry, timeout=60)  # type: ignore[call-overload]
    graph.add_node(
        "retrieve_knowledge",
        nodes.retrieve_knowledge,  # type: ignore[call-overload]
        retry_policy=retry,
        timeout=60,
    )
    graph.add_node("collect_evidence", nodes.collect_evidence)
    graph.add_node("analyst_writer", nodes.analyst_writer, timeout=180)
    graph.add_node("verifier", nodes.verifier, timeout=180)
    graph.add_node("human_review", nodes.human_review)

    graph.add_edge(START, "input_guard")
    graph.add_conditional_edges("input_guard", running_or_end("planner"), ["planner", END])
    graph.add_conditional_edges("planner", running_or_end("validate_plan"), ["validate_plan", END])
    graph.add_conditional_edges(
        "validate_plan", after_validation, ["planner", "run_tool", "retrieve_knowledge", END]
    )
    graph.add_edge("run_tool", "collect_evidence")
    graph.add_edge("retrieve_knowledge", "collect_evidence")
    graph.add_edge("collect_evidence", "analyst_writer")
    graph.add_conditional_edges("analyst_writer", after_writer, ["verifier", "human_review", END])
    graph.add_conditional_edges("verifier", after_verifier, ["analyst_writer", "human_review", END])
    graph.add_conditional_edges(
        "human_review", running_or_end("analyst_writer"), ["analyst_writer", END]
    )
    return graph.compile(checkpointer=checkpointer)


@dataclass
class RunResult:
    thread_id: str
    state: AnalysisState
    timed_out: bool = False
    unavailable: str | None = None  # why a model could not be used; the run can be resumed


async def run_graph(
    graph: CompiledStateGraph[AnalysisState, Deps, AnalysisState, AnalysisState],
    deps: Deps,
    thread_id: str,
    question: str | None,
    decision: Decision | None = None,
    on_step: Callable[[str, bool], None] | None = None,
) -> RunResult:
    """Start a run, resume it when question is None, or give a paused run its decision.

    on_step is told when each step starts (False) and finishes (True).
    Steps already saved are not redone. A decision that no longer fits raises StaleDecision.
    """
    config: Any = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
    start: Any = None if question is None else AnalysisState(question=question)
    if decision is not None:
        waiting = await graph.aget_state(config)
        check_decision(decision, AnalysisState.model_validate(waiting.values))
        start = Command(resume=decision.model_dump(mode="json"))
    timed_out, unavailable = False, None
    with tracer.start_as_current_span("run") as span:
        span.set_attribute("hospitalops.thread_id", thread_id)
        span.set_attribute("hospitalops.resumed", question is None)
        try:
            async with asyncio.timeout(deps.settings.max_run_seconds):
                # durability="sync": a step counts as done only once its checkpoint is saved.
                stream = graph.astream(
                    start, config, context=deps, durability="sync", stream_mode="tasks"
                )
                async for task in stream:
                    # The review pause is not progress: the run ends there and waits.
                    if on_step and task["name"] != "human_review":
                        on_step(task["name"], "result" in task)
        except TimeoutError:
            timed_out = True
        except ModelUnavailable as error:
            unavailable = str(error)
        snapshot = await graph.aget_state(config)
        state = AnalysisState.model_validate(snapshot.values)
        span.set_attribute("hospitalops.status", state.status)
        span.set_attribute("hospitalops.tokens", state.usage.tokens)
    return RunResult(thread_id, state, timed_out, unavailable)


async def run_with_postgres(
    settings: Settings,
    model: ChatModel,
    tools: Tools,
    thread_id: str,
    question: str | None,
    decision: Decision | None = None,
) -> RunResult:
    async with AsyncPostgresSaver.from_conn_string(
        settings.graph_database_url, serde=checkpoint_serde()
    ) as saver:
        await saver.setup()
        deps = Deps(model, tools, settings)
        return await run_graph(build_graph(saver), deps, thread_id, question, decision)
