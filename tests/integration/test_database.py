"""The seeded database matches the generated files. Run `make up && make seed` first."""

import json
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from hospitalops.config import get_settings
from hospitalops.db import GENERATED, LOAD_ORDER, load, migrate

pytestmark = pytest.mark.integration


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(get_settings().database_url, autocommit=True) as connection:
        yield connection


def count(conn: psycopg.Connection, table: str) -> int:
    row = conn.execute(
        sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier("ops", table))
    ).fetchone()
    assert row is not None
    return int(row[0])


def test_every_csv_row_is_loaded(conn: psycopg.Connection) -> None:
    for table in LOAD_ORDER:
        lines = (GENERATED / f"{table}.csv").read_text().count("\n")
        assert count(conn, table) == lines - 1


def test_migrating_again_changes_nothing(conn: psycopg.Connection) -> None:
    assert migrate(conn) == []


def test_failed_migration_leaves_nothing_behind(conn: psycopg.Connection, tmp_path: Path) -> None:
    (tmp_path / "999_broken.sql").write_text("CREATE TABLE app.half_done (id int); SELECT 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(conn, tmp_path)
    row = conn.execute("SELECT to_regclass('app.half_done')").fetchone()
    assert row == (None,)


def test_failed_load_keeps_the_old_data(conn: psycopg.Connection, tmp_path: Path) -> None:
    before = count(conn, "visits")
    (tmp_path / "departments.csv").write_text("department_id,code\n1,ONLY\n")
    with pytest.raises(psycopg.errors.NotNullViolation):
        load(conn, tmp_path)
    assert count(conn, "visits") == before


def test_database_shows_the_ortho_spike(conn: psycopg.Connection) -> None:
    row = conn.execute(
        """
        SELECT avg(extract(epoch FROM consult_started_at - arrived_at) / 60)
                   FILTER (WHERE arrived_at >= '2026-11-01'),
               avg(extract(epoch FROM consult_started_at - arrived_at) / 60)
                   FILTER (WHERE arrived_at < '2026-11-01')
        FROM ops.visits JOIN ops.departments USING (department_id)
        WHERE code = 'ORTHO'
        """
    ).fetchone()
    assert row is not None
    assert float(row[0]) > 1.5 * float(row[1])


def test_pgvector_is_installed(conn: psycopg.Connection) -> None:
    assert conn.execute("SELECT '[1,2]'::vector <-> '[1,2]'::vector").fetchone() == (0.0,)


def test_manifest_records_the_seed() -> None:
    assert json.loads((GENERATED / "manifest.json").read_text())["seed"] == 42
