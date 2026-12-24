"""A new, empty database for one test run, dropped at the end.

Tests leave analyses in the queue. In the development database the API would later find
them there, run them, and spend Groq requests on them.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql

from hospitalops.config import Settings, get_settings
from hospitalops.db import MIGRATIONS


@contextmanager
def throwaway_database() -> Iterator[Settings]:
    """Settings that point to the new database."""
    settings = get_settings()
    name = f"test_{uuid4().hex[:12]}"

    def moved(url: str) -> str:
        return url.rsplit("/", 1)[0] + "/" + name

    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(moved(settings.database_url), autocommit=True) as new:
                for path in sorted(MIGRATIONS.glob("*.sql")):
                    # Roles belong to the whole server, so `make seed` has made them already.
                    text = re.sub(r"(?m)^CREATE ROLE .*;$", "", path.read_text(encoding="utf-8"))
                    new.execute(text)
            urls = [field for field in Settings.model_fields if field.endswith("database_url")]
            changes = {field: moved(getattr(settings, field)) for field in urls}
            yield settings.model_copy(update=changes | {"otel_exporter_otlp_endpoint": ""})
        finally:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
