"""The workflow's shared state. LangGraph saves it to Postgres after every step.

Fields marked with a reducer (Annotated[..., add]) collect results from steps that run
in parallel. Every other field is simply replaced by the step that returns it.
"""

import hashlib
import json
from enum import StrEnum
from operator import add
from typing import Annotated, Any, Literal

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic import BaseModel

from hospitalops.graph.schemas import AnalysisPlan, PolicyQuery, Report

Status = Literal[
    "running",
    "refused",
    "planning_failed",
    "budget_spent",
    "failed",
    "awaiting_review",
    "approved",
    "rejected",
]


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

    def __sub__(self, other: "Usage") -> "Usage":
        return Usage(
            model_calls=self.model_calls - other.model_calls,
            tokens_in=self.tokens_in - other.tokens_in,
            tokens_out=self.tokens_out - other.tokens_out,
            tool_calls=self.tool_calls - other.tool_calls,
        )

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            model_calls=self.model_calls + other.model_calls,
            tokens_in=self.tokens_in + other.tokens_in,
            tokens_out=self.tokens_out + other.tokens_out,
            tool_calls=self.tool_calls + other.tool_calls,
        )


class ProblemKind(StrEnum):
    UNKNOWN_ID = "unknown_id"  # cites an id that does not exist
    UNCITED = "uncited"  # a claim without the evidence it needs
    NUMBER = "number"  # a number that is not in the cited evidence
    DIRECTION = "direction"  # says a value rose when it fell, or the reverse
    NO_FINDINGS = "no_findings"
    CAUSAL = "causal"  # states a cause as a fact
    # From the judge. These never block approval: a model's opinion is advice.
    UNSUPPORTED = "unsupported"
    PARTLY = "partly"
    NOT_JUDGED = "not_judged"  # the judge skipped this claim
    JUDGE_DID_NOT_RUN = "judge_did_not_run"
    REDRAFT_FAILED = "redraft_failed"  # the draft is the last one that worked


BLOCKING = frozenset(
    {ProblemKind.UNKNOWN_ID, ProblemKind.UNCITED, ProblemKind.NUMBER, ProblemKind.DIRECTION}
)
FIXABLE = frozenset({ProblemKind.NO_FINDINGS, ProblemKind.CAUSAL, ProblemKind.UNSUPPORTED})


class Problem(BaseModel):
    """One thing wrong with a draft, and where: the section and the claim's place in it."""

    kind: ProblemKind
    text: str
    section: str = ""
    index: int = 0

    @property
    def blocking(self) -> bool:
        """True when a report with this problem must never be approved."""
        return self.kind in BLOCKING

    @property
    def needs_fix(self) -> bool:
        """True when the Writer should try again."""
        return self.blocking or self.kind in FIXABLE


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
    problems: list[Problem] = []  # what the Verifier found in the draft
    revisions: int = 0  # fixes asked for by the Verifier in this review round
    review_round: int = 1
    review_notes: str = ""  # what the reviewer asked for when starting this round
    round_start: Usage = Usage()  # the usage when this round began; budgets are per round
    usage: Annotated[Usage, add] = Usage()

    @property
    def round_usage(self) -> Usage:
        return self.usage - self.round_start


# When LangGraph reads a checkpoint back, it rebuilds only the classes on this list.
# Anything else in a checkpoint is refused, so a tampered checkpoint cannot load other code.
CHECKPOINT_TYPES = [
    *[
        ("hospitalops.graph.state", name)
        for name in (
            "AnalysisState",
            "ToolCall",
            "ToolResult",
            "Passage",
            "Usage",
            "RetrievalTask",
            "Problem",
            "ProblemKind",
        )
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
