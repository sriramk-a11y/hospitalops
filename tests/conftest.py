"""Shared fixtures."""

import re
from collections.abc import Iterator
from uuid import uuid4

import psycopg
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import sql

from hospitalops.config import Settings, get_settings
from hospitalops.db import MIGRATIONS


@pytest.fixture(scope="session")
def exporter() -> InMemorySpanExporter:
    """OpenTelemetry accepts one provider per process, so every test file shares this one."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return exporter


@pytest.fixture
def spans(exporter: InMemorySpanExporter) -> Iterator[InMemorySpanExporter]:
    """The spans this test has produced."""
    exporter.clear()
    yield exporter


@pytest.fixture(scope="session")
def review_settings() -> Iterator[Settings]:
    """Settings for a new, empty database that is dropped at the end.

    Tests leave analyses in the queue. In the development database the API would later find
    them there, run them, and spend Groq requests on them.
    """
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
