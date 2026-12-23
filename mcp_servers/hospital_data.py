"""MCP server for aggregated operational data. Run: python -m mcp_servers.hospital_data

It answers "what happened?" with counts and averages. It never returns a single visit,
and no tool accepts SQL.
"""

from datetime import date

from mcp.server import MCPServer
from pydantic import BaseModel

from hospitalops.config import get_settings
from hospitalops.domain import KPI_DEFINITIONS, Department
from mcp_servers.common import Day, Grain, query, require_period

server = MCPServer(
    "hospital-data",
    instructions="Aggregated, synthetic hospital operations data. Read-only.",
    log_level="WARNING",
)


class DepartmentInfo(BaseModel):
    department: Department
    name: str
    opens_at: str
    closes_at: str
    open_sundays: bool
    data_from: date
    data_to: date


class AppointmentCounts(BaseModel):
    period_start: date
    booked: int
    completed: int
    no_show: int
    cancelled: int


class WaitTimes(BaseModel):
    period_start: date
    visits: int
    avg_wait_min: float
    p90_wait_min: float


class HourlyWait(BaseModel):
    arrival_hour: int
    visits: int
    avg_wait_min: float


class Staffing(BaseModel):
    period_start: date
    sessions: int
    avg_clinicians: float


@server.tool()
def list_departments() -> list[DepartmentInfo]:
    """List the departments, their opening hours and the dates the data covers."""
    rows = query(
        get_settings().ops_database_url,
        """
        SELECT department, name, opens_at::text, closes_at::text, open_sundays,
               min(day) AS data_from, max(day) AS data_to
        FROM ops_api.departments JOIN ops_api.sessions USING (department)
        GROUP BY department, name, opens_at, closes_at, open_sundays
        ORDER BY department
        """,
        {},
    )
    return [DepartmentInfo(**row) for row in rows]


@server.tool()
def get_appointments(
    department: Department, start: Day, end: Day, grain: Grain = Grain.WEEK
) -> list[AppointmentCounts]:
    """Count booked appointments by outcome. Emergency takes no bookings, so it has no rows.

    Weeks start on Monday, so the first and last week may be partial.
    """
    require_period(start, end)
    rows = query(
        get_settings().ops_database_url,
        """
        SELECT date_trunc(%(grain)s, day)::date AS period_start,
               count(*) AS booked,
               count(*) FILTER (WHERE status = 'completed') AS completed,
               count(*) FILTER (WHERE status = 'no_show') AS no_show,
               count(*) FILTER (WHERE status = 'cancelled') AS cancelled
        FROM ops_api.bookings
        WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s
        GROUP BY 1 ORDER BY 1
        """,
        {"grain": grain, "department": department, "start": start, "end": end},
    )
    return [AppointmentCounts(**row) for row in rows]


@server.tool()
def get_wait_times(
    department: Department, start: Day, end: Day, grain: Grain = Grain.WEEK
) -> list[WaitTimes]:
    """Average and 90th percentile wait, from arrival to the start of the consultation.

    Weeks start on Monday, so the first and last week may be partial.
    """
    require_period(start, end)
    rows = query(
        get_settings().ops_database_url,
        """
        SELECT date_trunc(%(grain)s, day)::date AS period_start,
               count(*) AS visits,
               avg(wait_min) AS avg_wait_min,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY wait_min) AS p90_wait_min
        FROM ops_api.visit_waits
        WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s
        GROUP BY 1 ORDER BY 1
        """,
        {"grain": grain, "department": department, "start": start, "end": end},
    )
    return [WaitTimes(**row) for row in rows]


@server.tool()
def get_waits_by_hour(department: Department, start: Day, end: Day) -> list[HourlyWait]:
    """Visits and average wait for each hour of arrival, over the whole period."""
    require_period(start, end)
    rows = query(
        get_settings().ops_database_url,
        """
        SELECT arrival_hour, count(*) AS visits, avg(wait_min) AS avg_wait_min
        FROM ops_api.visit_waits
        WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s
        GROUP BY 1 ORDER BY 1
        """,
        {"department": department, "start": start, "end": end},
    )
    return [HourlyWait(**row) for row in rows]


@server.tool()
def get_staffing(
    department: Department, start: Day, end: Day, grain: Grain = Grain.WEEK
) -> list[Staffing]:
    """Average clinicians per session. Emergency runs three sessions a day, others one."""
    require_period(start, end)
    rows = query(
        get_settings().ops_database_url,
        """
        SELECT date_trunc(%(grain)s, day)::date AS period_start,
               count(*) AS sessions,
               avg(clinicians)::double precision AS avg_clinicians
        FROM ops_api.sessions
        WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s
        GROUP BY 1 ORDER BY 1
        """,
        {"grain": grain, "department": department, "start": start, "end": end},
    )
    return [Staffing(**row) for row in rows]


@server.resource("schema://ops", mime_type="text/markdown")
def schema() -> str:
    """The views this server reads."""
    return (
        "- departments: department, name, opening hours\n"
        "- visit_waits: department, day, arrival_hour, wait_min (one row per visit)\n"
        "- bookings: department, day, status (one row per appointment)\n"
        "- sessions: department, day, starts_at, clinicians, hours (one row per session)\n"
    )


@server.resource("dictionary://kpis", mime_type="text/markdown")
def kpi_dictionary() -> str:
    """What each KPI means and its unit."""
    return "".join(
        f"- {kpi} ({definition.unit}): {definition.meaning}\n"
        for kpi, definition in KPI_DEFINITIONS.items()
    )


if __name__ == "__main__":
    server.run()
