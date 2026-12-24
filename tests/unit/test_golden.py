"""How a golden answer is marked."""

import pytest

from evals.golden import failures, warnings
from hospitalops.graph.state import AnalysisState, Problem, ProblemKind
from tests.fakes import honest_writer

DRAFT = honest_writer("", "Tool results, one per line:\n\n\nPolicy passages:\n")


def answer(kind: ProblemKind) -> AnalysisState:
    problem = Problem(kind=kind, text="has a problem", section="summary")
    return AnalysisState(question="q", status="awaiting_review", draft=DRAFT, problems=[problem])


@pytest.mark.parametrize("kind", [k for k in ProblemKind if k is not ProblemKind.PARTLY])
def test_an_open_problem_fails_the_question(kind: ProblemKind) -> None:
    assert failures({"status": "awaiting_review"}, answer(kind))


def test_a_partly_supported_claim_is_listed_but_does_not_fail() -> None:
    # It is advice for the reviewer, as in the workflow itself.
    state = answer(ProblemKind.PARTLY)
    assert failures({"status": "awaiting_review"}, state) == []
    assert warnings(state) == ["summary: has a problem"]
