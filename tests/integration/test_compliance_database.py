"""Saved results are never changed. Run `make up && make seed` first."""

import csv
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import psycopg
import pytest

from hospitalops.compliance import store
from hospitalops.compliance.__main__ import RECORDS, show
from hospitalops.compliance.policy import PolicyError
from hospitalops.compliance.records import RawRecord
from hospitalops.compliance.store import Conn
from hospitalops.config import Settings
from tests.compliance_data import V3, many, raw, rule, rules_with
from tests.throwaway import throwaway_database

pytestmark = pytest.mark.integration

SOP = V3["policy"]["policy_id"]
AUGUST, SEPTEMBER = date(2026, 8, 1), date(2026, 9, 1)
TABLES = ("policies", "extracts", "raw_records", "runs", "record_results", "verdicts")


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    with throwaway_database() as made:
        yield made


@pytest.fixture
def conn(settings: Settings) -> Iterator[Conn]:
    """Every test starts empty, because nothing a test does here is kept."""
    with store.connect(settings.compliance_database_url) as connection:
        yield connection
        connection.rollback()


def write(path: Path, rows: list[RawRecord]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, store.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.fixture
def two_months() -> list[RawRecord]:
    """87% on time in August and September: enough for 85%, too little for 90%."""
    return [row for month in (8, 9) for row in many(87, 13, month=month)]


def snapshot(conn: Conn, run_id: int) -> list[object]:
    return [
        conn.execute(query, (run_id,)).fetchall()
        for query in (
            "SELECT * FROM compliance.verdicts WHERE run_id = %s ORDER BY department, month",
            "SELECT * FROM compliance.record_results WHERE run_id = %s ORDER BY record_id",
        )
    ]


def test_a_new_sop_version_never_rewrites_a_saved_result(
    conn: Conn, tmp_path: Path, two_months: list[RawRecord]
) -> None:
    store.add_policy(conn, V3)
    extract = store.add_extract(conn, write(tmp_path / "a.csv", two_months))
    first = store.run_check(conn, SOP, extract)
    before = snapshot(conn, first.id)

    store.add_policy(conn, rules_with("4.0", "2026-09-01", 90.0))
    second = store.run_check(conn, SOP, extract)
    assert second.is_new and second.id != first.id
    assert snapshot(conn, first.id) == before

    august = store.history(conn, "KPI-01", "ORTH", AUGUST)
    assert [(v.version, v.result) for v in august] == [("3.0", "COMPLIANT")] * 2
    assert store.what_differs(*august) == []

    september = store.history(conn, "KPI-01", "ORTH", SEPTEMBER)
    assert [(v.version, v.result) for v in september] == [
        ("4.0", "VIOLATION"),
        ("3.0", "COMPLIANT"),
    ]
    assert store.what_differs(*september) == ["another policy version"]


def test_a_version_that_starts_later_adds_no_new_results(
    conn: Conn, tmp_path: Path, two_months: list[RawRecord]
) -> None:
    store.add_policy(conn, V3)
    extract = store.add_extract(conn, write(tmp_path / "a.csv", two_months))
    first = store.run_check(conn, SOP, extract)
    store.add_policy(conn, rules_with("4.0", "2027-01-01", 90.0))
    assert store.run_check(conn, SOP, extract) == store.Run(first.id, is_new=False)


def test_corrected_patient_data_gives_a_second_result_beside_the_first(
    conn: Conn, tmp_path: Path, two_months: list[RawRecord]
) -> None:
    store.add_policy(conn, V3)
    first = store.run_check(
        conn, SOP, store.add_extract(conn, write(tmp_path / "a.csv", two_months))
    )
    before = snapshot(conn, first.id)
    corrected = [*two_months, *many(0, 5, month=8)]
    store.run_check(conn, SOP, store.add_extract(conn, write(tmp_path / "b.csv", corrected)))
    assert snapshot(conn, first.id) == before
    august = store.history(conn, "KPI-01", "ORTH", AUGUST)
    assert [v.result for v in august] == ["VIOLATION", "COMPLIANT"]
    assert store.what_differs(*august) == ["other patient data"]


def test_the_same_version_number_with_other_rules_needs_a_reason(conn: Conn) -> None:
    store.add_policy(conn, V3)
    corrected = rules_with()
    rule(corrected, "CLS-15")["evaluation"]["when"]["right"]["value"] = 240
    with pytest.raises(PolicyError, match="already saved with different rules"):
        store.add_policy(conn, corrected)
    saved = store.add_policy(conn, corrected, reason="We misread clause 7.5.4")
    assert [p.fingerprint for p in store.policies(conn, SOP)] == [saved.fingerprint]
    with pytest.raises(PolicyError, match="already starts on"):
        store.add_policy(conn, rules_with("4.0"))
    with pytest.raises(PolicyError, match="another start date"):
        store.add_policy(conn, rules_with(start="2026-05-01"), reason="Wrong date")


def test_a_failed_check_saves_nothing(settings: Settings, tmp_path: Path) -> None:
    """A version that starts mid-month stops the check, and the load is undone with it."""
    path = write(tmp_path / "a.csv", many(40, 0, month=9))
    with (
        pytest.raises(PolicyError, match="part way through September"),
        store.connect(settings.compliance_database_url) as conn,
    ):
        store.add_policy(conn, V3)
        store.add_policy(conn, rules_with("4.0", "2026-09-15"))
        store.run_check(conn, SOP, store.add_extract(conn, path))
    with store.connect(settings.compliance_database_url) as conn:
        for table in TABLES:
            row = conn.execute(f"SELECT count(*) AS n FROM compliance.{table}").fetchone()  # noqa: S608
            assert row == {"n": 0}


@pytest.mark.parametrize("table", TABLES)
def test_nobody_can_change_or_delete_what_is_saved(settings: Settings, table: str) -> None:
    statements = (f"DELETE FROM compliance.{table}", f"TRUNCATE compliance.{table} CASCADE")  # noqa: S608
    for statement in statements:
        with (
            psycopg.connect(settings.compliance_database_url) as conn,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            conn.execute(statement)
        # The owner has every right, so a trigger refuses it instead.
        with (
            psycopg.connect(settings.database_url) as conn,
            pytest.raises(psycopg.errors.RaiseException, match="never changed or deleted"),
        ):
            conn.execute(statement)


def test_the_real_files_are_saved_as_received_and_every_row_is_placed(conn: Conn) -> None:
    store.add_policy(conn, V3)
    extract = store.add_extract(conn, RECORDS)
    with RECORDS.open(encoding="utf-8", newline="") as handle:
        assert store.raw_records(conn, extract) == list(csv.DictReader(handle))
    run = store.run_check(conn, SOP, extract)
    row = conn.execute(
        "SELECT count(*) AS n FROM compliance.record_results WHERE run_id = %s", (run.id,)
    ).fetchone()
    assert row == {"n": 4575}
    assert len(store.verdicts_of(conn, run.id)) == 5 * 6


def test_a_file_with_other_columns_is_refused(conn: Conn, tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("record_id,name\nR1,Asha\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected columns"):
        store.add_extract(conn, path)


def test_the_verdict_shows_its_clause_calculation_and_what_could_change(
    conn: Conn, tmp_path: Path
) -> None:
    store.add_policy(conn, V3)
    rows = [*many(99, 16, 5), raw(department="OPD-2")]
    store.run_check(conn, SOP, store.add_extract(conn, write(tmp_path / "a.csv", rows)))
    text = show(conn, "ORTH", date(2026, 6, 1))
    for expected in (
        "RESULT  Compliant",
        "version 3.0, in force from 1 April 2026",
        "8.1 (page 6): A department is within policy",
        "99 on time / 115 counted = 86.1%, and the limit is 85.0% or above",
        "unusable     5  Consultation start missing (SOP 6.4.1, 7.5.1)",
        "2 of them, if late, is enough",
        "1 record this month had no recognisable department",
    ):
        assert expected in text
    assert "confiden" not in text
