"""What the three servers share: read-only queries and argument checks."""

from collections.abc import Mapping
from datetime import date
from enum import StrEnum
from typing import Annotated, Any, LiteralString

import psycopg
from mcp.server.mcpserver.exceptions import ToolError
from psycopg.rows import DictRow, dict_row
from pydantic import Field

from hospitalops.domain import period_problem

Day = Annotated[date, Field(description="A date such as 2026-11-01. The day is included.")]


class Grain(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


def query(url: str, statement: LiteralString, params: Mapping[str, Any]) -> list[DictRow]:
    """Run one SELECT. A new connection per call keeps the servers free of shared state."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return conn.execute(statement, params).fetchall()


def require_period(start: date, end: date) -> None:
    if problem := period_problem(start, end):
        raise ToolError(problem)
