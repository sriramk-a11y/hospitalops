"""Approve or reject a draft. This is plain code: it never calls a model.

Each decision is one transaction that starts by locking the analysis, so of two reviewers
who decide at the same moment, the second sees what the first one did. The decision is saved
here before the workflow hears about it. If passing it on fails, the approval still stands.
"""

from uuid import UUID

from hospitalops.graph.checks import check_report, describe
from hospitalops.graph.review import (
    Action,
    Decision,
    StaleDecision,
    check_decision,
    report_hash,
)
from hospitalops.graph.schemas import Report
from hospitalops.graph.state import AnalysisState
from hospitalops.reviews import store
from hospitalops.reviews.store import Analysis, Conn, SavedReport, as_json


class ApprovalBlocked(Exception):
    """The text cannot be approved, because the code checks found errors in it."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def require_waiting(analysis: Analysis, decision: Decision) -> Report:
    """The draft this decision is about, or StaleDecision."""
    if analysis.status != "awaiting_review" or analysis.draft is None:
        raise StaleDecision(f"this analysis is not waiting for review (it is {analysis.status})")
    state = AnalysisState(
        question=analysis.question,
        status="awaiting_review",
        draft=analysis.draft,
        review_round=analysis.review_round,
    )
    check_decision(decision, state)
    return analysis.draft


def unreadable(report: Report) -> list[str]:
    """Problems with the text itself, which only an edit can introduce."""
    claims = [
        *report.findings,
        *report.hypotheses,
        *report.policy_points,
        *report.recommendations,
    ]
    texts = [report.summary, *report.limitations, *(claim.text for claim in claims)]
    reasons = []
    if any(not text.strip() for text in texts):
        reasons.append("the summary or one of the points is empty")
    if any("\x00" in text for text in [*texts, *(i for claim in claims for i in claim.evidence)]):
        reasons.append("the text has a character that cannot be saved")
    return reasons


def save_decision(conn: Conn, key: UUID, decision: Decision, status: str) -> None:
    conn.execute(
        "UPDATE app.analyses SET status = %s, decision = %s, updated_at = now(), "
        "queued_at = now() WHERE id = %s",
        (status, as_json(decision), key),
    )


def approve(
    url: str, key: UUID, reviewer: str, draft_hash: str, edited: Report | None = None
) -> SavedReport:
    """Save the report, the audit row and the new status: all three, or none."""
    with store.connect(url) as conn:
        analysis = store.lock(conn, key)
        if analysis.status == "approved":
            return same_approval(conn, key, reviewer, draft_hash, edited)
        decision = Decision(action=Action.APPROVE, draft_hash=draft_hash)
        draft = require_waiting(analysis, decision)
        final = edited or draft
        if reasons := unreadable(final):
            raise ApprovalBlocked(reasons)
        evidence = analysis.evidence
        problems = check_report(final, evidence.ledger, evidence.passages)
        if errors := [describe(problem, final) for problem in problems if problem.blocking]:
            raise ApprovalBlocked(errors)
        conn.execute(
            "INSERT INTO app.reports (analysis_id, question, draft, draft_hash, draft_problems, "
            "report, report_hash, problems, evidence, approved_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                key,
                analysis.question,
                as_json(draft),
                draft_hash,
                as_json(analysis.problems),
                as_json(final),
                report_hash(final),
                as_json(problems),
                as_json(evidence),
                reviewer,
            ),
        )
        save_decision(conn, key, decision, "approved")
        store.record(
            conn,
            key,
            reviewer,
            "approved",
            draft_hash=draft_hash,
            report_hash=report_hash(final),
            edited=final != draft,
        )
        report = store.get_report(conn, key)
    if report is None:
        raise RuntimeError("the report was not saved")
    return report


def same_approval(
    conn: Conn, key: UUID, reviewer: str, draft_hash: str, edited: Report | None
) -> SavedReport:
    """A repeat of the approval already saved returns that one. Anything else is refused."""
    report = store.get_report(conn, key)
    if report is None:
        raise RuntimeError("the analysis is approved but has no report")
    wanted = report_hash(edited) if edited else draft_hash
    if (report.approved_by, report.draft_hash, report.report_hash) == (
        reviewer,
        draft_hash,
        wanted,
    ):
        return report
    raise StaleDecision(f"this analysis was already approved by {report.approved_by}")


def reject(url: str, key: UUID, reviewer: str, draft_hash: str, notes: str, *, final: bool) -> None:
    """Send the draft back to be rewritten, or end the analysis for good."""
    action = Action.CLOSE if final else Action.REJECT
    decision = Decision(action=action, draft_hash=draft_hash, notes=notes)
    with store.connect(url) as conn:
        require_waiting(store.lock(conn, key), decision)
        save_decision(conn, key, decision, "rejected" if final else "queued")
        conn.execute("UPDATE app.analyses SET reason = %s WHERE id = %s", (notes, key))
        name = "rejected" if final else "sent_back"
        store.record(conn, key, reviewer, name, draft_hash=draft_hash, notes=notes)
