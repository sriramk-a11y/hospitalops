"""Live progress of the runs in this process, for the event stream.

It is kept in memory only. What must survive a restart is in Postgres.
"""

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

from pydantic import BaseModel


class Step(BaseModel):
    step: str
    finished: bool


class RunLog:
    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.ended = False
        self.changed = asyncio.Event()

    def notify(self) -> None:
        # Wake everyone waiting on the old event, and give later waiters a new one.
        self.changed.set()
        self.changed = asyncio.Event()


class Progress:
    def __init__(self) -> None:
        self.logs: dict[UUID, RunLog] = {}

    def add(self, key: UUID, step: str, finished: bool) -> None:
        log = self.logs.setdefault(key, RunLog())
        log.steps.append(Step(step=step, finished=finished))
        log.notify()

    def end(self, key: UUID) -> None:
        """Call this after the outcome is saved, so a reader who then looks will find it."""
        if log := self.logs.pop(key, None):
            log.ended = True
            log.notify()

    async def follow(self, key: UUID, check_seconds: float = 5) -> AsyncIterator[Step | None]:
        """Every step so far, then new ones until the run ends.

        It yields None now and then, so the caller can check whether the run is still active:
        one that ended just before we got here will never call end() on our log.
        """
        log = self.logs.setdefault(key, RunLog())
        yield None
        sent = 0
        while True:
            changed = log.changed
            while sent < len(log.steps):
                yield log.steps[sent]
                sent += 1
            if log.ended:
                return
            try:
                await asyncio.wait_for(changed.wait(), check_seconds)
            except TimeoutError:
                yield None
