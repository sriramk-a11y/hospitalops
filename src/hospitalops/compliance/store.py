"""Policies, records and results in Postgres. This file only ever adds rows.

Callers open the connection, so `with connect(url) as conn:` saves everything or nothing.
"""

import csv
import hashlib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, LiteralString

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb

from hospitalops.compliance.engine import Check, check, engine_version
from hospitalops.compliance.policy import Json, Policy, PolicyError, fingerprint
from hospitalops.compliance.records import RawRecord

type Conn = psycopg.Connection[DictRow]

COLUMNS = (
    *("record_id", "patient_id", "appointment_id", "department", "registration_timestamp"),
    *("appointment_timestamp", "consultation_start_timestamp", "consultation_end_timestamp"),
    *("patient_category", "visit_type", "consultation_status", "delay_reason"),
    *("consultant_code", "data_source", "record_creation_timestamp"),
)


def connect(url: str) -> Conn:
    return psycopg.connect(url, row_factory=dict_row)


def one_writer(conn: Conn) -> None:
    """Make a second load or check wait until this one has finished."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('compliance'))")


# --- Loading ---------------------------------------------------------------------------


def add_policy(conn: Conn, document: Json, reason: str | None = None) -> Policy:
    """Save a policy version. The same rules again change nothing.

    Different rules under a version we already have need a reason, because they correct our
    reading of that version. A changed SOP must come with a new version number instead.
    """
    one_writer(conn)
    policy = Policy(document)
    saved = conn.execute(
        "SELECT fingerprint, version, effective_from FROM compliance.policies "
        "WHERE policy_id = %s ORDER BY revision",
        (policy.policy_id,),
    ).fetchall()
    if policy.fingerprint in {row["fingerprint"] for row in saved}:
        return policy
    same = [row for row in saved if row["version"] == policy.version]
    if same and not reason:
        raise PolicyError(
            f"{policy.label} is already saved with different rules. If the SOP changed, it needs "
            "a new version number. If our reading of it was wrong, give the reason."
        )
    if same and same[0]["effective_from"] != policy.effective_from:
        raise PolicyError(f"{policy.label} is already saved with another start date")
    if any(
        row["effective_from"] == policy.effective_from and row["version"] != policy.version
        for row in saved
    ):
        raise PolicyError(f"another version already starts on {policy.effective_from}")
    conn.execute(
        "INSERT INTO compliance.policies "
        "(fingerprint, policy_id, version, revision, effective_from, reason, document) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            policy.fingerprint,
            policy.policy_id,
            policy.version,
            len(same) + 1,
            policy.effective_from,
            reason if same else None,
            Jsonb(document),
        ),
    )
    return policy


def policies(conn: Conn, policy_id: str) -> list[Policy]:
    """The latest revision of every version of one SOP."""
    rows = conn.execute(
        "SELECT DISTINCT ON (version) fingerprint, document FROM compliance.policies "
        "WHERE policy_id = %s ORDER BY version, revision DESC",
        (policy_id,),
    ).fetchall()
    for row in rows:
        if fingerprint(row["document"]) != row["fingerprint"]:
            raise PolicyError("a saved policy no longer matches its fingerprint")
    return [Policy(row["document"]) for row in rows]


def add_extract(conn: Conn, path: Path) -> str:
    """Save every row of a file as received. The same file again changes nothing."""
    one_writer(conn)
    content = path.read_bytes()
    key = hashlib.sha256(content).hexdigest()
    if conn.execute("SELECT 1 FROM compliance.extracts WHERE fingerprint = %s", (key,)).fetchone():
        return key
    reader = csv.DictReader(content.decode("utf-8-sig").splitlines(), strict=True)
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise ValueError(f"{path.name} doesn't have the expected columns")
    rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError(f"{path.name} has a row with too many or too few values")
    conn.execute(
        "INSERT INTO compliance.extracts (fingerprint, file_name, row_count) VALUES (%s, %s, %s)",
        (key, path.name, len(rows)),
    )
    copy_rows(
        conn, "raw_records", ("extract", *COLUMNS), [(key, *(r[c] for c in COLUMNS)) for r in rows]
    )
    return key


def raw_records(conn: Conn, extract: str) -> list[RawRecord]:
    query = sql.SQL("SELECT {} FROM compliance.raw_records WHERE extract = %s ORDER BY 1").format(
        sql.SQL(", ").join(map(sql.Identifier, COLUMNS))
    )
    return [dict(row) for row in conn.execute(query, (extract,))]


def copy_rows(
    conn: Conn, table: LiteralString, columns: tuple[str, ...], rows: list[tuple[Any, ...]]
) -> None:
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier("compliance", table), sql.SQL(", ").join(map(sql.Identifier, columns))
    )
    with conn.cursor() as cur, cur.copy(statement) as copy:
        for row in rows:
            copy.write_row(row)


# --- Checking --------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    id: int
    is_new: bool


def run_check(conn: Conn, policy_id: str, extract: str) -> Run:
    """Check an extract and save the results beside any earlier ones."""
    one_writer(conn)
    outcome = check(raw_records(conn, extract), policies(conn, policy_id))
    used = [policy.fingerprint for policy in outcome.policies]
    inputs = (extract, used, engine_version())
    earlier = conn.execute(
        "SELECT id FROM compliance.runs "
        "WHERE extract = %s AND policies = %s AND engine_version = %s",
        inputs,
    ).fetchone()
    if earlier:
        return Run(earlier["id"], is_new=False)
    row = conn.execute(
        "INSERT INTO compliance.runs (extract, policies, engine_version) "
        "VALUES (%s, %s, %s) RETURNING id",
        inputs,
    ).fetchone()
    assert row is not None  # noqa: S101 - an INSERT that returns no row has raised already
    save_results(conn, row["id"], outcome)
    return Run(row["id"], is_new=True)


def save_results(conn: Conn, run_id: int, outcome: Check) -> None:
    copy_rows(
        conn,
        "record_results",
        (
            *("run_id", "record_id", "policy", "department", "month", "record_group", "outcome"),
            *("rule_id", "duplicate_of", "booking_class", "waiting_minutes", "target_minutes"),
            "on_time",
        ),
        [
            (
                *(run_id, r.record_id, policy.fingerprint, r.department, r.month, r.group),
                *(r.outcome, r.rule_id, r.duplicate_of, r.booking_class, r.waiting_minutes),
                *(r.target_minutes, r.on_time),
            )
            for policy, r in outcome.records
        ],
    )
    copy_rows(
        conn,
        "verdicts",
        (
            *("run_id", "rule_id", "department", "month", "policy", "result", "severity"),
            *("threshold", "counted", "on_time", "excluded", "unusable", "duplicates"),
            *("unassigned", "needed_to_change"),
        ),
        [
            (
                *(run_id, v.rule_id, v.department, v.month, v.policy.fingerprint, v.result),
                *(v.severity, v.policy.target["threshold"], v.counted, v.on_time, v.excluded),
                *(v.unusable, v.duplicates, v.unassigned, v.needed_to_change),
            )
            for v in outcome.verdicts
        ],
    )


# --- Reading saved results -------------------------------------------------------------


@dataclass(frozen=True)
class SavedVerdict:
    run_id: int
    ran_at: datetime
    extract: str
    engine_version: str
    policy: str
    version: str
    revision: int
    result: str
    severity: str | None
    counted: int
    on_time: int
    excluded: int
    unusable: int
    duplicates: int
    unassigned: int
    needed_to_change: int | None


def history(conn: Conn, rule_id: str, department: str, month: date) -> list[SavedVerdict]:
    """Every result ever saved for one rule, department and month, newest first."""
    rows = conn.execute(
        "SELECT r.id AS run_id, r.ran_at, r.extract, r.engine_version, v.policy, p.version, "
        "p.revision, v.result, v.severity, v.counted, v.on_time, v.excluded, v.unusable, "
        "v.duplicates, v.unassigned, v.needed_to_change "
        "FROM compliance.verdicts v JOIN compliance.runs r ON r.id = v.run_id "
        "JOIN compliance.policies p ON p.fingerprint = v.policy "
        "WHERE v.rule_id = %s AND v.department = %s AND v.month = %s ORDER BY r.id DESC",
        (rule_id, department, month),
    )
    return [SavedVerdict(**row) for row in rows]


def what_differs(newer: SavedVerdict, older: SavedVerdict) -> list[str]:
    """Why a month was checked again: the policy, the data or our code."""
    reasons = []
    if newer.version != older.version:
        reasons.append("another policy version")
    elif newer.policy != older.policy:
        reasons.append("a corrected reading of the same policy version")
    if newer.extract != older.extract:
        reasons.append("other patient data")
    if newer.engine_version != older.engine_version:
        reasons.append("other code")
    return reasons


def left_out(conn: Conn, run_id: int, department: str, month: date) -> list[DictRow]:
    """How many records were left out for each reason, and by which rule."""
    return conn.execute(
        "SELECT record_group, outcome, rule_id, count(*) AS records "
        "FROM compliance.record_results WHERE run_id = %s AND department = %s AND month = %s "
        "AND record_group <> 'counted' GROUP BY record_group, outcome, rule_id "
        "ORDER BY record_group, records DESC, rule_id",
        (run_id, department, month),
    ).fetchall()


def policy_by_fingerprint(conn: Conn, key: str) -> Policy:
    row = conn.execute(
        "SELECT document FROM compliance.policies WHERE fingerprint = %s", (key,)
    ).fetchone()
    if row is None:
        raise PolicyError("this policy is not saved")
    return Policy(row["document"])


def latest_run(conn: Conn) -> int | None:
    row = conn.execute("SELECT max(id) AS id FROM compliance.runs").fetchone()
    return row["id"] if row else None


def verdicts_of(conn: Conn, run_id: int) -> list[DictRow]:
    return conn.execute(
        "SELECT * FROM compliance.verdicts WHERE run_id = %s ORDER BY department, month", (run_id,)
    ).fetchall()
