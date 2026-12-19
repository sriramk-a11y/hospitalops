"""MCP server for KPIs and simple statistics. Run: python -m mcp_servers.analytics

Every number in a report should come from here, so a model never does arithmetic.
"""

from datetime import date
from statistics import median
from typing import LiteralString

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel
from scipy import stats

from hospitalops.config import get_settings
from hospitalops.domain import KPI_DEFINITIONS, MIN_RECORDS, Department, Kpi
from mcp_servers.common import Day, query, require_period

server = MCPServer(
    "analytics",
    instructions="KPIs and statistics computed from synthetic data. Read-only.",
    log_level="WARNING",
)

# For each KPI: the value, the number of records behind it, and where they come from.
# These strings are constants. Arguments from a caller only ever go in as parameters.
VISITS: LiteralString = "ops_api.visit_waits"
BOOKINGS: LiteralString = "ops_api.bookings"
SESSIONS: LiteralString = "ops_api.sessions"
DAILY_ACTIVITY: LiteralString = """(
    SELECT department, day, visits, hours
    FROM (SELECT department, day, count(*) AS visits FROM ops_api.visit_waits GROUP BY 1, 2) v
    JOIN (SELECT department, day, sum(hours) AS hours FROM ops_api.sessions GROUP BY 1, 2) s
    USING (department, day)
) activity"""
KPI_SQL: dict[Kpi, tuple[LiteralString, LiteralString, LiteralString]] = {
    Kpi.VISITS: ("count(*)", "count(*)", VISITS),
    Kpi.AVG_WAIT_MIN: ("avg(wait_min)", "count(*)", VISITS),
    Kpi.P90_WAIT_MIN: (
        "percentile_cont(0.9) WITHIN GROUP (ORDER BY wait_min)",
        "count(*)",
        VISITS,
    ),
    Kpi.ARRIVALS_PER_HOUR: ("sum(visits) / sum(hours)", "sum(visits)", DAILY_ACTIVITY),
    Kpi.STAFF_ON_SHIFT: ("avg(clinicians)", "count(*)", SESSIONS),
    Kpi.NO_SHOW_RATE: (
        "100.0 * count(*) FILTER (WHERE status = 'no_show') / nullif(count(*), 0)",
        "count(*)",
        BOOKINGS,
    ),
    Kpi.CANCELLATION_RATE: (
        "100.0 * count(*) FILTER (WHERE status = 'cancelled') / nullif(count(*), 0)",
        "count(*)",
        BOOKINGS,
    ),
}


class KpiValue(BaseModel):
    kpi: Kpi
    department: Department
    start: date
    end: date
    value: float | None
    unit: str
    records: int
    days_with_data: int
    note: str | None = None


class Comparison(BaseModel):
    a: KpiValue
    b: KpiValue
    change: float | None
    change_percent: float | None
    note: str | None = None


class Anomaly(BaseModel):
    day: date
    value: float
    typical: float
    score: float


class AnomalyReport(BaseModel):
    kpi: Kpi
    department: Department
    days_checked: int
    anomalies: list[Anomaly]


class Trend(BaseModel):
    kpi: Kpi
    department: Department
    days: int
    change_per_week: float
    p_value: float
    direction: str


def kpi_value(kpi: Kpi, department: Department, start: date, end: date) -> KpiValue:
    require_period(start, end)
    value, records, source = KPI_SQL[kpi]
    row = query(
        get_settings().ops_database_url,
        "SELECT (" + value + ")::double precision AS value, "
        "coalesce(" + records + ", 0)::integer AS records, "
        "count(DISTINCT day)::integer AS days_with_data FROM " + source + " "
        "WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s",
        {"department": department, "start": start, "end": end},
    )[0]
    note = None
    if not row["records"]:
        note = "No data: the department has no such records in this period."
        row["value"] = None
    elif row["records"] < MIN_RECORDS and kpi is not Kpi.STAFF_ON_SHIFT:
        note = f"Fewer than {MIN_RECORDS} records, so treat this value with caution."
    return KpiValue(
        kpi=kpi,
        department=department,
        start=start,
        end=end,
        unit=KPI_DEFINITIONS[kpi].unit,
        note=note,
        **row,
    )


def daily_values(
    kpi: Kpi, department: Department, start: date, end: date
) -> list[tuple[date, float]]:
    require_period(start, end)
    value, _, source = KPI_SQL[kpi]
    rows = query(
        get_settings().ops_database_url,
        "SELECT day, (" + value + ")::double precision AS value FROM " + source + " "
        "WHERE department = %(department)s AND day BETWEEN %(start)s AND %(end)s "
        "GROUP BY day ORDER BY day",
        {"department": department, "start": start, "end": end},
    )
    return [(row["day"], row["value"]) for row in rows]


def without_saturday_effect(series: list[tuple[date, float]]) -> list[float]:
    """Subtract the typical value of Saturdays or of other days, which run differently."""
    typical = {
        saturday: median([v for d, v in series if (d.weekday() == 5) == saturday] or [0.0])
        for saturday in (True, False)
    }
    return [value - typical[day.weekday() == 5] for day, value in series]


@server.tool()
def compute_kpi(kpi: Kpi, department: Department, start: Day, end: Day) -> KpiValue:
    """Compute one KPI for one department and period."""
    return kpi_value(kpi, department, start, end)


@server.tool()
def compare_periods(
    kpi: Kpi, department: Department, a_start: Day, a_end: Day, b_start: Day, b_end: Day
) -> Comparison:
    """Compare a KPI between an earlier period (a) and a later one (b). Change is b minus a."""
    a = kpi_value(kpi, department, a_start, a_end)
    b = kpi_value(kpi, department, b_start, b_end)
    change = None if a.value is None or b.value is None else b.value - a.value
    percent = None if change is None or not a.value else 100 * change / a.value
    notes = []
    if a_start <= b_end and b_start <= a_end:
        notes.append("The periods overlap.")
    if a.days_with_data != b.days_with_data:
        notes.append(
            f"The periods hold {a.days_with_data} and {b.days_with_data} days with data, "
            "so compare averages and rates rather than totals."
        )
    return Comparison(
        a=a, b=b, change=change, change_percent=percent, note=" ".join(notes) or None
    )


@server.tool()
def detect_anomalies(kpi: Kpi, department: Department, start: Day, end: Day) -> AnomalyReport:
    """Find single days that stand out from the rest of the period.

    The score is the distance from the typical day in robust standard deviations (median
    and MAD), and days above 3.5 are returned. Saturdays are compared with Saturdays.
    A lasting shift is not a single-day anomaly: use compare_periods for that.
    """
    series = daily_values(kpi, department, start, end)
    residuals = without_saturday_effect(series)
    spread = 1.4826 * median([abs(r) for r in residuals] or [0.0])
    anomalies = [
        Anomaly(day=day, value=value, typical=value - residual, score=residual / spread)
        for (day, value), residual in zip(series, residuals, strict=True)
        if spread and abs(residual) / spread > 3.5
    ]
    return AnomalyReport(
        kpi=kpi, department=department, days_checked=len(series), anomalies=anomalies
    )


@server.tool()
def trend_test(kpi: Kpi, department: Department, start: Day, end: Day) -> Trend:
    """Test whether a KPI rises or falls steadily over time.

    Uses the Mann-Kendall test and the Theil-Sen slope on daily values. A p-value under
    0.05 counts as a trend. A trend describes the data; it does not explain it.
    """
    series = daily_values(kpi, department, start, end)
    if len(series) < 14:
        raise ToolError(f"a trend needs at least 14 days with data; this period has {len(series)}")
    days = [float((day - start).days) for day, _ in series]
    values = without_saturday_effect(series)
    p_value = float(stats.kendalltau(days, values).pvalue)
    slope = float(stats.theilslopes(values, days).slope)
    if p_value != p_value:  # every value is the same, so there is nothing to rank
        p_value = 1.0
    direction = "none" if p_value >= 0.05 or not slope else "rising" if slope > 0 else "falling"
    return Trend(
        kpi=kpi,
        department=department,
        days=len(series),
        change_per_week=7 * slope,
        p_value=p_value,
        direction=direction,
    )


@server.resource("kpi-definitions://{kpi}", mime_type="text/plain")
def kpi_definition(kpi: Kpi) -> str:
    """The meaning and unit of one KPI."""
    definition = KPI_DEFINITIONS[kpi]
    return f"{kpi} ({definition.unit}): {definition.meaning}"


if __name__ == "__main__":
    server.run()
