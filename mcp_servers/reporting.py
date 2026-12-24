"""MCP server that turns an approved report into a file.

Its database role can read approved reports and nothing else, so a draft can't leak out
through here. Workflow runs never get this tool: only the API's download uses it.
"""

import csv
import io
import json
import re
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from psycopg.rows import DictRow
from pydantic import BaseModel, Field

from hospitalops.config import get_settings
from hospitalops.graph.schemas import Claim, Report
from mcp_servers.common import query

server = MCPServer("reporting")

SECTIONS = {
    "findings": "Findings",
    "hypotheses": "Possible factors (not proven causes)",
    "policy_points": "What the policies say",
    "recommendations": "Recommendations",
}


class FileFormat(StrEnum):
    MARKDOWN = "markdown"
    CSV = "csv"


class ReportFile(BaseModel):
    filename: str
    media_type: str
    content: str


def plain(text: str) -> str:
    """One line of text that Markdown shows as it is, with no HTML, links or headings."""
    escaped = re.sub(r"([\\`*\[\]])", r"\\\1", " ".join(text.split()))
    return escaped.replace("<", "&lt;")


def evidence_lines(evidence: dict[str, Any], cited: set[str]) -> list[str]:
    lines = []
    for result in evidence["ledger"]:
        if result["call_id"] in cited:
            arguments = ", ".join(f"{k}={v}" for k, v in result["arguments"].items())
            output = json.dumps(result["output"], ensure_ascii=False)
            lines.append(
                f"- {result['call_id']}: {result['tool']} ({plain(arguments)}) gave {plain(output)}"
            )
    for passage in evidence["passages"]:
        if passage["chunk_id"] in cited:
            where = plain(f"{passage['title']}, {passage['section']}")
            lines.append(f"- {passage['chunk_id']}: {where}")
    return lines


def as_markdown(row: DictRow, report: Report) -> str:
    approved = row["approved_at"].strftime("%Y-%m-%d %H:%M %Z")
    lines = [
        f"# {plain(row['question'])}",
        "",
        f"Approved by {plain(row['approved_by'])} on {approved}. The data is synthetic.",
        "",
        plain(report.summary),
    ]
    cited: set[str] = set()
    for name, title in SECTIONS.items():
        claims: list[Claim] = getattr(report, name)
        if claims:
            lines += ["", f"## {title}", ""]
        for claim in claims:
            cited |= set(claim.evidence)
            source = f" ({', '.join(map(plain, claim.evidence))})" if claim.evidence else ""
            lines.append(f"- {plain(claim.text)}{source}")
    if report.limitations:
        lines += ["", "## Limitations", ""] + [f"- {plain(text)}" for text in report.limitations]
    lines += ["", "## Evidence", "", *evidence_lines(row["evidence"], cited)]
    lines += ["", f"Report hash: {row['report_hash']}"]
    return "\n".join(lines) + "\n"


def cell(text: str) -> str:
    """A spreadsheet runs a cell that starts with one of these as a formula, so quote it."""
    return f"'{text}" if text.lstrip().startswith(("=", "+", "-", "@")) else text


def as_csv(report: Report) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["section", "text", "evidence"])
    writer.writerow(["summary", cell(report.summary), ""])
    for name in SECTIONS:
        for claim in getattr(report, name):
            writer.writerow([name, cell(claim.text), cell(" ".join(claim.evidence))])
    for text in report.limitations:
        writer.writerow(["limitations", cell(text), ""])
    return out.getvalue()


@server.tool()
def render_report(
    analysis_id: UUID,
    file_format: Annotated[FileFormat, Field(description="markdown or csv")] = FileFormat.MARKDOWN,
) -> ReportFile:
    """Return the approved report of one analysis as a Markdown or CSV file."""
    rows = query(
        get_settings().reports_database_url,
        "SELECT question, report, report_hash, evidence, approved_by, approved_at "
        "FROM app.reports WHERE analysis_id = %(id)s",
        {"id": analysis_id},
    )
    if not rows:
        raise ToolError(f"there is no approved report for {analysis_id}")
    report = Report.model_validate(rows[0]["report"])
    name = f"report-{str(analysis_id)[:8]}"
    if file_format is FileFormat.CSV:
        return ReportFile(filename=f"{name}.csv", media_type="text/csv", content=as_csv(report))
    text = as_markdown(rows[0], report)
    return ReportFile(filename=f"{name}.md", media_type="text/markdown", content=text)


if __name__ == "__main__":
    server.run()
