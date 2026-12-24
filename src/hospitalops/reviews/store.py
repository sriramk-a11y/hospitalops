"""The analyses, reports and audit log in Postgres.

Functions that change something take an open connection, so the caller decides what belongs
in one transaction. `with connect(url) as conn:` commits at the end, or rolls back on an error.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from hospitalops.graph.review import Decision, report_hash
from hospitalops.graph.schemas import Report
from hospitalops.graph.state import AnalysisState, Passage, Problem, ToolResult, Usage

type Conn = psycopg.Connection[DictRow]

# The first three are the API's own. The rest are how the workflow ended or paused.
AnalysisStatus = Literal[
    "queued",
    "running",
    "stopped",  # interrupted, for example by Groq's daily limit; it can be retried
    "refused",
    "planning_failed",
    "budget_spent",
    "failed",
    "awaiting_review",
    "approved",
    "rejected",
]
SYSTEM = "system"  # the actor for what the API does by itself


class NotFound(Exception):
    pass


class Evidence(BaseModel):
    ledger: list[ToolResult] = []
    passages: list[Passage] = []


class AnalysisSummary(BaseModel):
    """What a list of analyses shows."""

    id: UUID
    question: str
    asked_by: str
    status: AnalysisStatus
    reason: str | None
    created_at: datetime
    updated_at: datetime
    review_round: int


class Analysis(AnalysisSummary):
    draft: Report | None
    draft_hash: str | None
    problems: list[Problem]
    evidence: Evidence
    usage: Usage | None
    decision: Decision | None


class SavedReport(BaseModel):
    analysis_id: UUID
    question: str
    draft: Report
    draft_hash: str
    draft_problems: list[Problem]
    report: Report
    report_hash: str
    problems: list[Problem]
    evidence: Evidence
    approved_by: str
    approved_at: datetime


class AuditEntry(BaseModel):
    at: datetime
    actor: str
    action: str
    details: dict[str, Any]


def connect(url: str) -> Conn:
    return psycopg.connect(url, row_factory=dict_row)


def as_json(value: BaseModel | list[Problem]) -> Jsonb:
    if isinstance(value, BaseModel):
        return Jsonb(value.model_dump(mode="json"))
    return Jsonb([item.model_dump(mode="json") for item in value])


def record(conn: Conn, key: UUID, actor: str, action: str, **details: Any) -> None:
    conn.execute(
        "INSERT INTO app.audit_log (analysis_id, actor, action, details) VALUES (%s, %s, %s, %s)",
        (key, actor, action, Jsonb(details)),
    )


def history(conn: Conn, key: UUID) -> list[AuditEntry]:
    rows = conn.execute(
        "SELECT at, actor, action, details FROM app.audit_log WHERE analysis_id = %s ORDER BY id",
        (key,),
    )
    return [AuditEntry(**row) for row in rows]


def create(conn: Conn, question: str, asked_by: str) -> Analysis:
    row = conn.execute(
        "INSERT INTO app.analyses (id, question, asked_by) VALUES (%s, %s, %s) RETURNING *",
        (uuid4(), question, asked_by),
    ).fetchone()
    analysis = Analysis.model_validate(row)
    record(conn, analysis.id, asked_by, "asked")
    return analysis


def get(conn: Conn, key: UUID) -> Analysis | None:
    row = conn.execute("SELECT * FROM app.analyses WHERE id = %s", (key,)).fetchone()
    return Analysis.model_validate(row) if row else None


def lock(conn: Conn, key: UUID) -> Analysis:
    """Read an analysis and hold its row until the transaction ends."""
    row = conn.execute("SELECT * FROM app.analyses WHERE id = %s FOR UPDATE", (key,)).fetchone()
    if row is None:
        raise NotFound(f"there is no analysis {key}")
    return Analysis.model_validate(row)


def recent(conn: Conn, asked_by: str | None = None, limit: int = 100) -> list[AnalysisSummary]:
    """The newest analyses: one person's, or everyone's."""
    rows = conn.execute(
        "SELECT id, question, asked_by, status, reason, created_at, updated_at, review_round "
        "FROM app.analyses WHERE %(who)s::text IS NULL OR asked_by = %(who)s "
        "ORDER BY created_at DESC LIMIT %(limit)s",
        {"who": asked_by, "limit": limit},
    )
    return [AnalysisSummary.model_validate(row) for row in rows]


def get_report(conn: Conn, key: UUID) -> SavedReport | None:
    row = conn.execute("SELECT * FROM app.reports WHERE analysis_id = %s", (key,)).fetchone()
    return SavedReport.model_validate(row) if row else None


# --- What the runner does -------------------------------------------------------------


def requeue_cut_off(conn: Conn) -> list[UUID]:
    """On startup, nothing can really be running: put those analyses back in the queue."""
    rows = conn.execute(
        "UPDATE app.analyses SET status = 'queued', updated_at = now() "
        "WHERE status = 'running' RETURNING id"
    ).fetchall()
    for row in rows:
        record(conn, row["id"], SYSTEM, "resumed_after_restart")
    return [row["id"] for row in rows]


def claim_next(conn: Conn) -> Analysis | None:
    """Take the analysis that has waited longest and mark it as running."""
    row = conn.execute(
        "UPDATE app.analyses SET status = 'running', reason = NULL, updated_at = now() "
        "WHERE id = (SELECT id FROM app.analyses WHERE status = 'queued' "
        "ORDER BY queued_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *"
    ).fetchone()
    return Analysis.model_validate(row) if row else None


def save_run(conn: Conn, key: UUID, state: AnalysisState) -> None:
    """Save how a run ended or paused, with everything the reviewer needs to see."""
    evidence = Evidence(ledger=state.ledger, passages=state.passages)
    conn.execute(
        "UPDATE app.analyses SET status = %(status)s, reason = %(reason)s, draft = %(draft)s, "
        "draft_hash = %(hash)s, problems = %(problems)s, evidence = %(evidence)s, "
        "usage = %(usage)s, review_round = %(round)s, decision = NULL, updated_at = now() "
        "WHERE id = %(id)s AND status = 'running'",
        {
            "id": key,
            "status": state.status,
            "reason": state.reason,
            "draft": as_json(state.draft) if state.draft else None,
            "hash": report_hash(state.draft) if state.draft else None,
            "problems": as_json(state.problems),
            "evidence": as_json(evidence),
            "usage": as_json(state.usage),
            "round": state.review_round,
        },
    )
    action = "draft_ready" if state.status == "awaiting_review" else state.status
    record(conn, key, SYSTEM, action, round=state.review_round, tokens=state.usage.tokens)


def stop(conn: Conn, key: UUID, reason: str) -> None:
    """The run was interrupted. Its saved steps and any decision are kept for a retry."""
    conn.execute(
        "UPDATE app.analyses SET status = 'stopped', reason = %s, updated_at = now() "
        "WHERE id = %s AND status = 'running'",
        (reason, key),
    )
    record(conn, key, SYSTEM, "stopped", reason=reason)


def retry(conn: Conn, key: UUID, actor: str) -> bool:
    """Queue a stopped analysis again. False when it is not stopped."""
    changed = conn.execute(
        "UPDATE app.analyses SET status = 'queued', reason = NULL, queued_at = now(), "
        "updated_at = now() WHERE id = %s AND status = 'stopped'",
        (key,),
    ).rowcount
    if changed:
        record(conn, key, actor, "retried")
    return bool(changed)


def undelivered(conn: Conn) -> list[Analysis]:
    """Final decisions that are saved here but have not closed the workflow yet."""
    rows = conn.execute(
        "SELECT * FROM app.analyses WHERE decision IS NOT NULL "
        "AND status IN ('approved', 'rejected') ORDER BY updated_at"
    )
    return [Analysis.model_validate(row) for row in rows]


def delivered(conn: Conn, key: UUID) -> None:
    conn.execute("UPDATE app.analyses SET decision = NULL WHERE id = %s", (key,))
