"""Runs the queued analyses, one at a time, in the background of the API.

The queue is the app.analyses table, so nothing is lost in a restart. Groq's 8,000 tokens a
minute leave little room for a second run at the same time.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel

from hospitalops.api.progress import Progress
from hospitalops.config import Settings
from hospitalops.graph.build import RunResult, build_graph, run_graph
from hospitalops.graph.llm import ChatModel, Role
from hospitalops.graph.nodes import Deps, Tools
from hospitalops.graph.state import AnalysisState, Usage, checkpoint_serde
from hospitalops.graph.tools import ToolFailed
from hospitalops.reviews import store
from hospitalops.reviews.store import Analysis

log = logging.getLogger(__name__)

type ConnectTools = Callable[[], AbstractAsyncContextManager[Tools]]


class LazyModel:
    """Makes the real client at the first model call, so approving works without a key."""

    def __init__(self, make: Callable[[], ChatModel]) -> None:
        self.make = make
        self.model: ChatModel | None = None

    async def structured[T: BaseModel](
        self, role: Role, system: str, user: str, schema: type[T]
    ) -> tuple[T, Usage]:
        # One client for the life of the API: it also keeps count of Groq's limits.
        if self.model is None:
            self.model = self.make()
        return await self.model.structured(role, system, user, schema)


class NoTools:
    """For the steps after the evidence is collected, which must not fetch anything."""

    async def call(self, tool: str, *args: Any, **kwargs: Any) -> Any:
        raise ToolFailed(f"{tool} is not available after the evidence is collected")


class Runner:
    def __init__(
        self, settings: Settings, make_model: Callable[[], ChatModel], connect_tools: ConnectTools
    ) -> None:
        self.settings = settings
        self.model = LazyModel(make_model)
        self.connect_tools = connect_tools
        self.progress = Progress()
        self.work = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.undeliverable: set[UUID] = set()  # tried and failed; tried again after a restart

    async def db[T](self, action: Callable[..., T], *args: Any) -> T:
        """Run one store function in its own transaction, outside the event loop."""

        def run() -> T:
            with store.connect(self.settings.app_database_url) as conn:
                return action(conn, *args)

        return await asyncio.to_thread(run)

    async def start(self) -> None:
        self.task = asyncio.create_task(self.loop())

    async def stop(self) -> None:
        """Stop at once. A run that this cuts off is marked "running", so it resumes later."""
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    def wake(self) -> None:
        self.work.set()

    async def loop(self) -> None:
        while True:
            self.work.clear()
            try:
                # Only this loop runs analyses, so one marked "running" here was cut off,
                # by a restart or by losing the database.
                await self.db(store.requeue_cut_off)
                await self.deliver_decisions()
                analysis = await self.db(store.claim_next)
                if analysis:
                    await self.run(analysis)
                    continue
            except Exception:
                log.exception("the runner failed; trying again in 5 seconds")
                await asyncio.sleep(5)
                continue
            await self.work.wait()

    async def run(self, analysis: Analysis) -> None:
        key = analysis.id
        try:
            await self.save(key, await self.advance(analysis))
        except Exception:
            log.exception("analysis %s failed", key)
            reason = "Something went wrong during the run. The API's log has the details."
            await self.db(store.stop, key, reason)
        finally:
            self.progress.end(key)

    async def save(self, key: UUID, result: RunResult) -> None:
        if result.unavailable:
            await self.db(store.stop, key, result.unavailable)
        elif result.timed_out:
            limit = self.settings.max_run_seconds
            await self.db(store.stop, key, f"The run reached its limit of {limit:.0f} seconds.")
        else:
            await self.db(store.save_run, key, result.state)

    async def advance(self, analysis: Analysis) -> RunResult:
        """Start the workflow, or carry on from wherever its last checkpoint is."""
        thread = str(analysis.id)
        async with AsyncPostgresSaver.from_conn_string(
            self.settings.graph_database_url, serde=checkpoint_serde()
        ) as saver:
            await saver.setup()
            graph = build_graph(saver)
            saved = (await graph.aget_state({"configurable": {"thread_id": thread}})).values
            state = AnalysisState.model_validate(saved) if saved else None
            question = analysis.question if state is None else None
            decision = None
            if state and state.status != "running":
                # It is paused or has ended. Only a decision on this round can move it on. One
                # that was taken before a restart has already started the next round.
                if (
                    state.status == "awaiting_review"
                    and state.review_round == analysis.review_round
                ):
                    decision = analysis.decision
                if decision is None:
                    return RunResult(thread, state)

            def on_step(step: str, finished: bool) -> None:
                self.progress.add(analysis.id, step, finished)

            async def go(tools: Tools) -> RunResult:
                deps = Deps(self.model, tools, self.settings)
                return await run_graph(graph, deps, thread, question, decision, on_step)

            if state and state.draft:
                return await go(NoTools())
            async with self.connect_tools() as tools:
                return await go(tools)

    async def deliver_decisions(self) -> None:
        """Tell the workflow about final decisions, so its thread closes."""
        for analysis in await self.db(store.undelivered):
            if analysis.id in self.undeliverable:
                continue
            try:
                await self.advance(analysis)
                await self.db(store.delivered, analysis.id)
            except Exception:
                # The decision is saved and stands. Only the workflow's own record is behind.
                log.exception("could not close the workflow of analysis %s", analysis.id)
                self.undeliverable.add(analysis.id)
