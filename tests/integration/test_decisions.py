"""Approve and reject against the real database. Run `make up && make seed` first."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest

from hospitalops.config import Settings
from hospitalops.graph.review import MAX_REVIEW_ROUNDS, StaleDecision, report_hash
from hospitalops.graph.schemas import Claim, Report
from hospitalops.graph.state import AnalysisState, Problem, ProblemKind, ToolResult
from hospitalops.reviews import store
from hospitalops.reviews.decisions import ApprovalBlocked, approve, reject

pytestmark = pytest.mark.integration

URL = ""  # set by the fixture below
DRAFT = Report(
    summary="The wait rose from 14.1 to 33.2 minutes.",
    findings=[Claim(text="The average wait rose by 19.1 minutes.", evidence=["T-1"])],
    hypotheses=[],
    policy_points=[],
    limitations=["Synthetic data."],
    recommendations=[],
)
RESULT = ToolResult(
    call_id="T-1",
    tool="compare_periods",
    arguments={"kpi": "avg_wait_min"},
    output={"a": {"value": 14.09}, "b": {"value": 33.23}, "change": 19.14},
)


@pytest.fixture(scope="module", autouse=True)
def database(review_settings: Settings) -> None:
    global URL
    URL = review_settings.app_database_url


def waiting(draft: Report = DRAFT, review_round: int = 1) -> UUID:
    """An analysis whose run has ended with this draft."""
    with store.connect(URL) as conn:
        key = store.create(conn, "Why did waits rise?", "analyst").id
        conn.execute("UPDATE app.analyses SET status = 'running' WHERE id = %s", (key,))
        state = AnalysisState(
            question="Why did waits rise?",
            status="awaiting_review",
            draft=draft,
            ledger=[RESULT],
            review_round=review_round,
            problems=[Problem(kind=ProblemKind.PARTLY, text="is only partly supported")],
        )
        store.save_run(conn, key, state)
    return key


def saved(key: UUID) -> store.Analysis:
    with store.connect(URL) as conn:
        analysis = store.get(conn, key)
    assert analysis is not None
    return analysis


def actions(key: UUID) -> list[str]:
    with store.connect(URL) as conn:
        return [entry.action for entry in store.history(conn, key)]


@pytest.fixture
def key() -> Iterator[UUID]:
    yield waiting()


def test_approving_saves_the_report_the_audit_row_and_the_status(key: UUID) -> None:
    report = approve(URL, key, "reviewer", report_hash(DRAFT))
    assert report.report == DRAFT and report.report_hash == report.draft_hash == report_hash(DRAFT)
    assert report.approved_by == "reviewer" and report.evidence.ledger == [RESULT]
    assert [p.kind for p in report.draft_problems] == [ProblemKind.PARTLY]
    assert report.problems == []
    after = saved(key)
    assert after.status == "approved"
    assert after.decision is not None  # still to be passed on to the workflow
    assert actions(key) == ["asked", "draft_ready", "approved"]


def test_an_edited_draft_is_saved_beside_the_original(key: UUID) -> None:
    edited = DRAFT.model_copy(update={"summary": "Waits rose by 19.1 minutes."})
    report = approve(URL, key, "reviewer", report_hash(DRAFT), edited)
    assert (report.draft, report.report) == (DRAFT, edited)
    assert report.report_hash == report_hash(edited) != report.draft_hash


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"summary": "The wait rose by 45 minutes."}, "45"),
        ({"findings": [Claim(text="Waits rose.", evidence=[])]}, "cites"),
        ({"findings": [Claim(text="Waits rose.", evidence=["T-9"])]}, "T-9"),
        ({"findings": [Claim(text="The wait fell by 19.1 minutes.", evidence=["T-1"])]}, "fell"),
        ({"summary": "   "}, "empty"),
        ({"summary": "Waits\x00 rose."}, "character"),
    ],
)
def test_an_edit_that_breaks_a_check_blocks_approval(
    key: UUID, change: dict[str, Any], reason: str
) -> None:
    with pytest.raises(ApprovalBlocked, match=reason):
        approve(URL, key, "reviewer", report_hash(DRAFT), DRAFT.model_copy(update=change))
    assert saved(key).status == "awaiting_review"
    assert "approved" not in actions(key)


def test_a_draft_with_a_wrong_number_cannot_be_approved_as_it_is() -> None:
    wrong = DRAFT.model_copy(update={"summary": "The wait rose by 45 minutes."})
    with pytest.raises(ApprovalBlocked, match="45"):
        approve(URL, waiting(wrong), "reviewer", report_hash(wrong))


def test_the_same_approval_twice_returns_the_first_result(key: UUID) -> None:
    first = approve(URL, key, "reviewer", report_hash(DRAFT))
    assert approve(URL, key, "reviewer", report_hash(DRAFT)) == first
    assert actions(key).count("approved") == 1


def test_a_different_second_approval_is_refused(key: UUID) -> None:
    approve(URL, key, "reviewer", report_hash(DRAFT))
    edited = DRAFT.model_copy(update={"summary": "Waits rose by 19.1 minutes."})
    with pytest.raises(StaleDecision, match="approved"):
        approve(URL, key, "reviewer", report_hash(DRAFT), edited)
    with pytest.raises(StaleDecision, match="approved"):
        approve(URL, key, "another reviewer", report_hash(DRAFT))


def test_approving_an_old_draft_is_refused(key: UUID) -> None:
    with pytest.raises(StaleDecision, match="changed"):
        approve(URL, key, "reviewer", "the hash of an older draft")


def test_two_reviewers_at_once_get_one_decision(key: UUID) -> None:
    start = Barrier(2)

    def decide(action: str) -> str:
        start.wait()
        try:
            if action == "approve":
                approve(URL, key, "first", report_hash(DRAFT))
            else:
                reject(URL, key, "second", report_hash(DRAFT), "Shorter.", final=False)
        except StaleDecision:
            return "refused"
        return action

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(decide, ["approve", "reject"]))
    assert results.count("refused") == 1
    winner = "approved" if "approve" in results else "sent_back"
    assert actions(key) == ["asked", "draft_ready", winner]


def test_rejecting_with_notes_puts_the_run_back_in_the_queue(key: UUID) -> None:
    reject(URL, key, "reviewer", report_hash(DRAFT), "Say more about staffing.", final=False)
    after = saved(key)
    assert after.status == "queued"
    assert after.decision is not None and after.decision.notes == "Say more about staffing."
    assert actions(key)[-1] == "sent_back"
    with pytest.raises(StaleDecision):
        approve(URL, key, "reviewer", report_hash(DRAFT))


def test_rejecting_for_good_keeps_the_reason(key: UUID) -> None:
    reject(URL, key, "reviewer", report_hash(DRAFT), "Not needed.", final=True)
    after = saved(key)
    assert (after.status, after.reason) == ("rejected", "Not needed.")
    assert actions(key)[-1] == "rejected"


def test_the_last_round_cannot_be_sent_back() -> None:
    key = waiting(review_round=MAX_REVIEW_ROUNDS)
    with pytest.raises(StaleDecision, match="rounds"):
        reject(URL, key, "reviewer", report_hash(DRAFT), "Again.", final=False)
    reject(URL, key, "reviewer", report_hash(DRAFT), "Enough.", final=True)


def test_an_unknown_analysis() -> None:
    with pytest.raises(store.NotFound):
        approve(URL, uuid4(), "reviewer", "x")
