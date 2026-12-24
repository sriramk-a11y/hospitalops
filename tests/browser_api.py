"""The API for the browser test: real MCP servers and hospital data, scripted model answers.

Playwright starts it (see web/playwright.config.ts). Nothing it does reaches Groq or the
analyses in the development database.
"""

import uvicorn

from hospitalops.api.app import create_app
from hospitalops.graph.schemas import Claim, Report
from tests.fakes import judge_saying, ledger_lines, scripted
from tests.throwaway import throwaway_database


def writer(system: str, user: str) -> Report:
    waits, staff, visits = (line for line in ledger_lines(user) if line["tool"] != "error")
    before, after = (waits["result"][period]["value"] for period in "ab")
    clinicians = [staff["result"][period]["value"] for period in "ab"]
    summary = f"The average Orthopaedics wait rose from {before:.1f} to {after:.1f} minutes."
    if "The reviewer's notes:\n" in user:
        summary += " Fewer clinicians were on shift, which may be a factor."
    return Report(
        summary=summary,
        findings=[
            Claim(
                text=f"The average wait rose from {before:.1f} to {after:.1f} minutes.",
                evidence=[waits["id"]],
            ),
            Claim(
                text=f"Clinicians on shift went from {clinicians[0]:.1f} to {clinicians[1]:.1f}.",
                evidence=[staff["id"]],
            ),
            Claim(text="The number of visits was compared too.", evidence=[visits["id"]]),
        ],
        hypotheses=[],
        policy_points=[],
        limitations=["The data is synthetic."],
        recommendations=[],
    )


if __name__ == "__main__":
    with throwaway_database() as settings:
        app = create_app(
            settings,
            make_model=lambda: scripted(writer=writer, judge=judge_saying("partly", "findings-3")),
        )
        uvicorn.run(app, port=8123, log_level="warning")
