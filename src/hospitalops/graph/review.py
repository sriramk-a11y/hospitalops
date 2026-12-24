"""What a reviewer can decide, and the checks on a decision before it reaches the graph.

There is no model code here, and there must not be: approving uses this module.
"""

import hashlib
import json
from enum import StrEnum

from pydantic import BaseModel, model_validator

from hospitalops.graph.schemas import Report
from hospitalops.graph.state import AnalysisState

MAX_REVIEW_ROUNDS = 3


class Action(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"  # write it again, using the notes
    CLOSE = "close"  # reject for good


class Decision(BaseModel):
    action: Action
    draft_hash: str  # the draft the reviewer was looking at
    notes: str = ""

    @model_validator(mode="after")
    def rejections_say_why(self) -> "Decision":
        if self.action is Action.REJECT and not self.notes.strip():
            raise ValueError("a rejection needs notes, so the writer knows what to change")
        return self


class StaleDecision(Exception):
    """The decision does not fit the run as it is now, so nothing was changed."""


def report_hash(report: Report) -> str:
    """The same report always gives the same hash, and any changed word gives another."""
    text = json.dumps(report.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def check_decision(decision: Decision, state: AnalysisState) -> None:
    """Raise StaleDecision unless this decision is about the draft now waiting for review."""
    if state.status != "awaiting_review" or state.draft is None:
        raise StaleDecision(f"this analysis is not waiting for review (it is {state.status})")
    if decision.draft_hash != report_hash(state.draft):
        raise StaleDecision("the draft has changed since you opened it: read the new one first")
    if decision.action is Action.REJECT and state.review_round >= MAX_REVIEW_ROUNDS:
        raise StaleDecision(
            f"this analysis has used its {MAX_REVIEW_ROUNDS} review rounds: "
            "approve it or reject it for good"
        )
