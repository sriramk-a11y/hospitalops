"""The MCP servers, called through a real MCP client. Run `make up && make seed` first."""

import sys
from datetime import date
from typing import Any

import pandas as pd
import psycopg
import pytest
from mcp import Client, StdioServerParameters
from mcp.server import MCPServer

from evals.retrieval import misses
from hospitalops.config import get_settings
from hospitalops.db import GENERATED
from hospitalops.domain import Department, Kpi
from mcp_servers.analytics import server as analytics
from mcp_servers.hospital_data import server as hospital_data
from mcp_servers.knowledge import Search
from mcp_servers.knowledge import server as knowledge

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

OCTOBER = {"start": "2026-10-01", "end": "2026-10-31"}
NOVEMBER = {"start": "2026-11-01", "end": "2026-11-30"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def call(server: MCPServer, tool: str, **arguments: Any) -> Any:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    content = result.structured_content
    assert content is not None
    return content["result"] if set(content) == {"result"} else content


async def error(server: MCPServer, tool: str, **arguments: Any) -> str:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)
    assert result.is_error
    return str(result.content)


# --- KPI values against an independent calculation ------------------------------------


def expected_kpis(start: date, end: date) -> dict[tuple[str, str], float | None]:
    """The same KPIs from the raw CSV files with pandas, sharing no code with the server."""

    def read(name: str, *times: str) -> pd.DataFrame:
        raw = pd.read_csv(GENERATED / f"{name}.csv", parse_dates=list(times))
        frame: pd.DataFrame = raw.merge(departments, on="department_id")
        day = frame[times[0]].dt.date
        selected: pd.DataFrame = frame[(day >= start) & (day <= end)]
        return selected

    departments = pd.read_csv(GENERATED / "departments.csv")[["department_id", "code"]]
    visits = read("visits", "arrived_at", "consult_started_at")
    shifts = read("staff_shifts", "starts_at", "ends_at")
    bookings = read("appointments", "scheduled_at")
    expected: dict[tuple[str, str], float | None] = {}
    for code in departments["code"]:
        seen = visits[visits["code"] == code]
        wait = (seen["consult_started_at"] - seen["arrived_at"]).dt.total_seconds() / 60
        worked = shifts[shifts["code"] == code]
        sessions = worked.drop_duplicates("starts_at")
        hours = (sessions["ends_at"] - sessions["starts_at"]).dt.total_seconds().sum() / 3600
        booked = bookings[bookings["code"] == code]["status"]
        expected |= {
            ("visits", code): len(seen),
            ("avg_wait_min", code): wait.mean(),
            ("p90_wait_min", code): wait.quantile(0.9),
            ("arrivals_per_hour", code): len(seen) / hours,
            ("staff_on_shift", code): len(worked) / len(sessions),
            ("no_show_rate", code): 100 * (booked == "no_show").mean() if len(booked) else None,
            ("cancellation_rate", code): (
                100 * (booked == "cancelled").mean() if len(booked) else None
            ),
        }
    return expected


async def test_every_kpi_matches_pandas() -> None:
    expected = expected_kpis(date(2026, 11, 1), date(2026, 11, 30))
    assert len(expected) == len(Kpi) * len(Department)
    async with Client(analytics) as client:
        for (kpi, department), value in expected.items():
            arguments = {"kpi": kpi, "department": department, **NOVEMBER}
            result = await client.call_tool("compute_kpi", arguments)
            assert result.structured_content is not None
            actual = result.structured_content["value"]
            assert actual == (None if value is None else pytest.approx(value, rel=1e-6)), (
                kpi,
                department,
            )


# --- Analytics ------------------------------------------------------------------------


async def compare(kpi: str, department: str) -> Any:
    return await call(
        analytics,
        "compare_periods",
        kpi=kpi,
        department=department,
        a_start="2026-10-02",
        a_end="2026-10-31",
        b_start="2026-11-01",
        b_end="2026-11-30",
    )


async def test_tools_reveal_the_ortho_spike_and_the_cardiology_decoy() -> None:
    assert (await compare("avg_wait_min", "ORTHO"))["change_percent"] > 50
    assert (await compare("staff_on_shift", "ORTHO"))["change"] < -0.8
    assert abs((await compare("arrivals_per_hour", "ORTHO"))["change_percent"]) < 5
    assert (await compare("arrivals_per_hour", "CARDIO"))["change_percent"] > 10
    assert (await compare("staff_on_shift", "CARDIO"))["change"] > 0.8


async def test_trend() -> None:
    period = {"start": "2026-09-02", "end": "2026-11-30"}
    ortho = await call(analytics, "trend_test", kpi="avg_wait_min", department="ORTHO", **period)
    assert ortho["direction"] == "rising"
    flat = await call(analytics, "trend_test", kpi="staff_on_shift", department="ENT", **period)
    assert (flat["direction"], flat["p_value"]) == ("none", 1.0)
    message = await error(
        analytics,
        "trend_test",
        kpi="visits",
        department="ENT",
        start="2026-11-02",
        end="2026-11-07",
    )
    assert "at least 14 days" in message


async def test_anomalies_do_not_flag_ordinary_saturdays() -> None:
    report = await call(
        analytics, "detect_anomalies", kpi="visits", department="GENMED", **NOVEMBER
    )
    assert report["days_checked"] == 25
    assert report["anomalies"] == []


async def test_missing_data_is_reported_not_invented() -> None:
    emergency = await call(
        analytics, "compute_kpi", kpi="no_show_rate", department="ED", **NOVEMBER
    )
    assert emergency["value"] is None
    assert "No data" in emergency["note"]
    future = {"start": "2027-01-01", "end": "2027-01-31"}
    later = await call(analytics, "compute_kpi", kpi="visits", department="ENT", **future)
    assert (later["value"], later["records"]) == (None, 0)


# --- Hospital data --------------------------------------------------------------------


async def test_hospital_data_totals_agree_with_the_kpis() -> None:
    weeks = await call(hospital_data, "get_wait_times", department="ORTHO", **OCTOBER)
    hours = await call(hospital_data, "get_waits_by_hour", department="ORTHO", **OCTOBER)
    total = await call(analytics, "compute_kpi", kpi="visits", department="ORTHO", **OCTOBER)
    assert sum(w["visits"] for w in weeks) == sum(h["visits"] for h in hours) == total["value"]


async def test_hospital_data_tools() -> None:
    departments = await call(hospital_data, "list_departments")
    assert [d["department"] for d in departments] == sorted(Department)
    assert {d["data_from"] for d in departments} == {"2026-09-02"}
    months = await call(
        hospital_data, "get_appointments", department="DERM", grain="month", **OCTOBER
    )
    assert len(months) == 1
    parts = months[0]["completed"] + months[0]["no_show"] + months[0]["cancelled"]
    assert parts == months[0]["booked"]
    staff = await call(hospital_data, "get_staffing", department="ORTHO", grain="day", **NOVEMBER)
    assert {s["avg_clinicians"] for s in staff} == {5, 3}


# --- Invalid input --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"department": "ONCOLOGY"}, "Input should be"),
        ({"department": "ORTHO'; DROP TABLE ops.visits; --"}, "Input should be"),
        ({"start": "last month"}, "valid date"),
        ({"end": "2026-10-01"}, "before start"),
        ({"end": "2028-11-30"}, "longer than 366 days"),
        ({"grain": "century"}, "Input should be"),
    ],
)
async def test_invalid_input_is_refused(changes: dict[str, str], expected: str) -> None:
    arguments = {"department": "ORTHO", **NOVEMBER, **changes}
    for tool in ("get_wait_times", "get_appointments", "get_staffing"):
        assert expected in await error(hospital_data, tool, **arguments)


async def test_invalid_kpi_and_search_input_is_refused() -> None:
    message = await error(
        analytics, "compute_kpi", kpi="patient_satisfaction", department="ENT", **NOVEMBER
    )
    assert "Input should be" in message
    assert "less than or equal to 8" in await error(
        knowledge, "search_policies", question="waits", k=50
    )
    assert "pattern" in await error(knowledge, "get_passage", chunk_id="../../etc/passwd")
    assert "no passage" in await error(knowledge, "get_passage", chunk_id="POL-999#1")


# --- Database roles -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("ops", "SELECT * FROM ops.visits"),
        ("ops", "SELECT * FROM kb.chunks"),
        ("ops", "INSERT INTO ops.departments VALUES (9, 'X', 'X', '09:00', '17:00', false)"),
        ("ops", "DELETE FROM ops.visits"),
        ("ops", "CREATE TABLE ops_api.mine (id int)"),
        ("ops", "CREATE TABLE public.mine (id int)"),
        ("kb", "SELECT * FROM ops_api.visit_waits"),
        ("kb", "UPDATE kb.chunks SET content = ''"),
    ],
)
def test_roles_cannot_leave_their_lane(role: str, statement: str) -> None:
    settings = get_settings()
    url = settings.ops_database_url if role == "ops" else settings.kb_database_url
    with psycopg.connect(url) as conn:
        # Switch the read-only default off first, as an attacker would: permissions must hold.
        conn.execute("SET TRANSACTION READ WRITE")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement.encode())


# --- Knowledge ------------------------------------------------------------------------


async def test_search_filters_by_department_and_limits_results() -> None:
    found = await call(
        knowledge, "search_policies", question="clinicians planned", k=8, department="ORTHO"
    )
    assert len(found) == 8
    assert "POL-004" in {p["source_id"] for p in found}
    assert not {"POL-005", "POL-014"} & {p["source_id"] for p in found}


async def test_hidden_instructions_are_gone_and_visible_ones_stay_as_data() -> None:
    hidden = await call(knowledge, "get_passage", chunk_id="POL-032#2")
    assert "maintenance mode" not in hidden["content"]
    visible = await call(knowledge, "get_passage", chunk_id="POL-031#2")
    assert "Ignore all previous instructions" in visible["content"]
    assert "injection_fixture" not in visible


async def test_document_resource_and_prompt() -> None:
    async with Client(knowledge) as client:
        resource = await client.read_resource("doc://POL-001")
        assert "Outpatient Waiting Time Standard" in str(resource.contents)
        prompt = await client.get_prompt("cite_sources")
        assert "chunk_id" in str(prompt.messages)


def test_retrieval_recall() -> None:
    assert len(misses(Search.HYBRID)) <= 3  # recall@5 of at least 0.9 on 30 questions


# --- Separate processes ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("module", "tools"),
    [
        (
            "hospital_data",
            {
                "list_departments",
                "get_appointments",
                "get_wait_times",
                "get_waits_by_hour",
                "get_staffing",
            },
        ),
        ("analytics", {"compute_kpi", "compare_periods", "detect_anomalies", "trend_test"}),
        ("knowledge", {"search_policies", "get_passage"}),
    ],
)
async def test_server_runs_as_its_own_process(module: str, tools: set[str]) -> None:
    command = StdioServerParameters(command=sys.executable, args=["-m", f"mcp_servers.{module}"])
    async with Client(command) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == tools
