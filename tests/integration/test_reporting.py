"""The reporting server, and the report download. Run `make up && make seed` first."""

import csv
import io
from typing import Any
from uuid import UUID, uuid4

import pytest

from hospitalops.config import Settings
from hospitalops.graph.review import report_hash
from hospitalops.graph.schemas import Claim, Report
from hospitalops.graph.state import AnalysisState, Passage, ToolResult
from hospitalops.graph.tools import DATA_TOOLS, POLICY_TOOLS, REPORT_TOOLS, McpTools, ToolFailed
from hospitalops.reviews import store
from hospitalops.reviews.decisions import approve

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

DRAFT = Report(
    summary="Waits rose.\n# Not a heading <script>alert(x)</script>",
    findings=[Claim(text="=HYPERLINK(x) waits rose by 19.1 minutes.", evidence=["T-1"])],
    hypotheses=[],
    policy_points=[Claim(text="The standard applies.", evidence=["POL-001#1"])],
    limitations=["Synthetic data."],
    recommendations=[],
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def approved(url: str) -> UUID:
    output = {"change": 19.14}
    result = ToolResult(call_id="T-1", tool="compare_periods", arguments={}, output=output)
    passage = Passage(
        chunk_id="POL-001#1", source_id="POL-001", title="Waiting", section="Standard", content="x"
    )
    with store.connect(url) as conn:
        key = store.create(conn, "Why did waits rise?", "analyst").id
        conn.execute("UPDATE app.analyses SET status = 'running' WHERE id = %s", (key,))
        state = AnalysisState(
            question="Why?",
            status="awaiting_review",
            draft=DRAFT,
            ledger=[result],
            passages=[passage],
        )
        store.save_run(conn, key, state)
    approve(url, key, "reviewer", report_hash(DRAFT))
    return key


async def render(settings: Settings, key: UUID, file_format: str) -> Any:
    servers = McpTools.stdio_servers(
        REPORT_TOOLS, REPORTS_DATABASE_URL=settings.reports_database_url
    )
    async with McpTools.connect(servers) as tools:
        arguments = {"analysis_id": str(key), "file_format": file_format}
        try:
            return await tools.call("render_report", arguments, call_id="r", allowed=REPORT_TOOLS)
        except ToolFailed as error:
            return error  # leaving the connection would wrap it in a group


async def test_markdown_has_the_text_the_reviewer_and_the_evidence(
    review_settings: Settings,
) -> None:
    text = (await render(review_settings, approved(review_settings.app_database_url), "markdown"))[
        "content"
    ]
    assert "Why did waits rise?" in text and "Approved by reviewer" in text
    assert "waits rose by 19.1 minutes. (T-1)" in text
    assert "T-1" in text.split("## Evidence", 1)[1] and "POL-001#1" in text
    # Text from the report cannot add a heading or HTML of its own.
    assert "\n# Not a heading" not in text and "<script>" not in text


async def test_csv_has_one_row_for_each_point_and_no_formulas(review_settings: Settings) -> None:
    answer = await render(review_settings, approved(review_settings.app_database_url), "csv")
    rows = list(csv.DictReader(io.StringIO(answer["content"])))
    sections = [row["section"] for row in rows]
    assert sections == ["summary", "findings", "policy_points", "limitations"]
    # A cell that starts with = would run as a formula in a spreadsheet.
    assert rows[1]["text"].startswith("'=") and rows[1]["evidence"] == "T-1"


async def test_a_draft_that_is_not_approved_cannot_be_rendered(review_settings: Settings) -> None:
    answer = await render(review_settings, uuid4(), "markdown")
    assert isinstance(answer, ToolFailed) and "no approved report" in str(answer)


def test_an_analysis_run_cannot_reach_the_reporting_tool() -> None:
    assert not REPORT_TOOLS & (DATA_TOOLS | POLICY_TOOLS)
    assert "reporting" not in McpTools.stdio_servers()


def test_the_servers_do_not_get_our_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GROQ_API_KEY", "SESSION_SECRET"):
        monkeypatch.setenv(name, "secret")
    for server in (McpTools.stdio_servers() | McpTools.stdio_servers(REPORT_TOOLS)).values():
        assert server.env is not None and "secret" not in server.env.values()
