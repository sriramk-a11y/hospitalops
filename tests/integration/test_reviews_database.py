"""What each database role may do with analyses, reports and the audit log.

Run `make up && make seed` first.
"""

import uuid

import psycopg
import pytest

from hospitalops.config import Settings

pytestmark = pytest.mark.integration

ANALYSIS = "INSERT INTO app.analyses (id, question, asked_by) VALUES (%s, 'Why?', 'analyst')"
AUDIT = "INSERT INTO app.audit_log (analysis_id, actor, action) VALUES (%s, 'analyst', 'asked')"
DENIED = psycopg.errors.InsufficientPrivilege


def refused(url: str, *statements: str) -> None:
    for statement in statements:
        with psycopg.connect(url) as conn, pytest.raises(DENIED):
            conn.execute(statement)


def test_the_api_role_can_only_add_to_the_audit_log(review_settings: Settings) -> None:
    url, key = review_settings.app_database_url, uuid.uuid4()
    with psycopg.connect(url) as conn:
        conn.execute(ANALYSIS, (key,))
        conn.execute(AUDIT, (key,))
    refused(
        url,
        "UPDATE app.audit_log SET actor = 'someone else'",
        "DELETE FROM app.audit_log",
        "TRUNCATE app.audit_log",
    )


def test_the_api_role_cannot_change_a_report_or_delete_an_analysis(
    review_settings: Settings,
) -> None:
    refused(
        review_settings.app_database_url,
        "UPDATE app.reports SET approved_by = 'someone else'",
        "DELETE FROM app.reports",
        "DELETE FROM app.analyses",
        "SELECT count(*) FROM ops.visits",
        "CREATE TABLE graph.mine (id int)",
    )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.audit_log SET actor = 'someone else'",
        "DELETE FROM app.audit_log",
        "TRUNCATE app.audit_log",
        "UPDATE app.reports SET approved_by = 'someone else'",
        "DELETE FROM app.reports",
        "TRUNCATE app.reports",
    ],
)
def test_even_the_owner_cannot_rewrite_the_record(
    statement: str, review_settings: Settings
) -> None:
    # The trigger fires for the statement, so this holds whether or not there are rows.
    with (
        psycopg.connect(review_settings.database_url) as conn,
        pytest.raises(psycopg.errors.RaiseException, match="never changed"),
    ):
        conn.execute(statement)


def test_the_reporting_role_reads_approved_reports_and_nothing_else(
    review_settings: Settings,
) -> None:
    url = review_settings.reports_database_url
    with psycopg.connect(url) as conn:
        conn.execute("SELECT count(*) FROM app.reports")
    refused(
        url,
        "SELECT count(*) FROM app.analyses",
        "SELECT count(*) FROM app.audit_log",
        "SELECT count(*) FROM kb.chunks",
    )
    with psycopg.connect(url) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE t (id int)")


def test_the_data_roles_cannot_see_reviews(review_settings: Settings) -> None:
    s = review_settings
    for url in (s.ops_database_url, s.kb_database_url, s.graph_database_url):
        refused(url, "SELECT count(*) FROM app.analyses", "SELECT count(*) FROM app.reports")
