"""Apply SQL migrations and load the generated CSV files.

Run with ``python -m hospitalops.db migrate`` or ``python -m hospitalops.db load``.
"""

import argparse
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql

from hospitalops.config import get_settings

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
GENERATED = ROOT / "data" / "generated"

# Parents before children, so foreign keys hold while loading.
LOAD_ORDER = (
    "departments",
    "clinicians",
    "staff_shifts",
    "appointments",
    "visits",
    "wait_events",
)


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS) -> list[str]:
    """Apply each unapplied .sql file in name order. Returns the files applied."""
    with conn.transaction():
        conn.execute("CREATE SCHEMA IF NOT EXISTS app")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS app.schema_migrations ("
            "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
    applied: list[str] = []
    for path in sorted(directory.glob("*.sql")):
        # One transaction per file: a failing migration leaves nothing half done.
        with conn.transaction():
            done = conn.execute(
                "SELECT 1 FROM app.schema_migrations WHERE name = %s", (path.name,)
            ).fetchone()
            if done:
                continue
            # The text comes from our own repository, never from user input.
            conn.execute(cast(LiteralString, path.read_text(encoding="utf-8")))
            conn.execute("INSERT INTO app.schema_migrations (name) VALUES (%s)", (path.name,))
        applied.append(path.name)
    return applied


def load(conn: psycopg.Connection, directory: Path = GENERATED) -> dict[str, int]:
    """Replace the contents of every ops table with the CSV files, all or nothing."""
    counts: dict[str, int] = {}
    with conn.transaction(), conn.cursor() as cur:
        tables = sql.SQL(", ").join(sql.Identifier("ops", t) for t in LOAD_ORDER)
        cur.execute(sql.SQL("TRUNCATE {}").format(tables))
        for table in LOAD_ORDER:
            path = directory / f"{table}.csv"
            with path.open(encoding="utf-8") as handle:
                columns = handle.readline().strip().split(",")
                statement = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv)").format(
                    sql.Identifier("ops", table),
                    sql.SQL(", ").join(map(sql.Identifier, columns)),
                )
                with cur.copy(statement) as copy:
                    while chunk := handle.read(1 << 16):
                        copy.write(chunk)
            counts[table] = cur.rowcount
    conn.execute("ANALYZE")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate", "load"])
    command = parser.parse_args().command
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        if command == "migrate":
            applied = migrate(conn)
            print("applied: " + (", ".join(applied) or "nothing new"))
        else:
            for table, rows in load(conn).items():
                print(f"{table:<14}{rows:>8} rows")


if __name__ == "__main__":
    main()
