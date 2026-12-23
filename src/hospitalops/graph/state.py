"""The workflow's shared state. LangGraph saves it to Postgres after every step.

Fields marked with a reducer (Annotated[..., add]) collect results from steps that run
in parallel. Every other field is simply replaced by the step that returns it.
"""

import hashlib
import json
from operator import add
from typing import Annotated, Any, Literal

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic import BaseModel

from hospitalops.graph.schemas import AnalysisPlan, PolicyQuery, Report

Status = Literal["running", "refused", "planning_failed", "budget_spent", "failed", "done"]


class ToolCall(BaseModel):
    """One MCP request, decided by code from a checked plan."""

    call_id: str
    tool: str
    arguments: dict[str, str]

    @classmethod
    def create(cls, tool: str, arguments: dict[str, str]) -> "ToolCall":
        # The same tool and arguments always get the same id, in any run.
        key = json.dumps([tool, arguments], sort_keys=True)
        call_id = "T-" + hashlib.sha256(key.encode()).hexdigest()[:8]
        return cls(call_id=call_id, tool=tool, arguments=arguments)


class ToolResult(BaseModel):
    call_id: str
    tool: str
    arguments: dict[str, str]
    output: Any = None
    error: str | None = None


class Passage(BaseModel):
    chunk_id: str
    source_id: str
    title: str
    section: str
    content: str


class Usage(BaseModel):
    model_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tool_calls: int = 0

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            model_calls=self.model_calls + other.model_calls,
            tokens_in=self.tokens_in + other.tokens_in,
            tokens_out=self.tokens_out + other.tokens_out,
            tool_calls=self.tool_calls + other.tool_calls,
        )


class AnalysisState(BaseModel):
    question: str
    status: Status = "running"
    reason: str | None = None  # why a run was refused or stopped
    plan: AnalysisPlan | None = None
    plan_errors: list[str] = []
    planner_attempts: int = 0
    calls: list[ToolCall] = []
    queries: list[PolicyQuery] = []
    # Parallel steps add to these two; collect_evidence then puts the results in plan order.
    tool_results: Annotated[list[ToolResult], add] = []
    passages: Annotated[list[Passage], add] = []
    ledger: list[ToolResult] = []
    draft: Report | None = None
    problems: list[str] = []  # what the final checks found
    usage: Annotated[Usage, add] = Usage()


# When LangGraph reads a checkpoint back, it rebuilds only the classes on this list.
# Anything else in a checkpoint is refused, so a tampered checkpoint cannot load other code.
CHECKPOINT_TYPES = [
    *[
        ("hospitalops.graph.state", name)
        for name in ("AnalysisState", "ToolCall", "ToolResult", "Passage", "Usage", "RetrievalTask")
    ],
    *[
        ("hospitalops.graph.schemas", name)
        for name in (
            "AnalysisPlan",
            "DataRequest",
            "PolicyQuery",
            "Report",
            "Claim",
            "Analysis",
            "Period",
            "Scope",
        )
    ],
    ("hospitalops.domain", "Kpi"),
    ("hospitalops.domain", "Department"),
]


def checkpoint_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


class RetrievalTask(BaseModel):
    """The input of the retrieval step, sent alongside the tool calls."""

    queries: list[PolicyQuery]
