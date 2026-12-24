"""Run the 10 golden questions on the real model and check each answer with code.

    make golden                       # all ten
    uv run python -m evals.golden G01 G04

Each run costs Groq requests (about 3 a question), so this is run by hand, not in CI.
The full results go to evals/runs/ (not committed); a summary goes to
evals/runs/golden-summary.md, which is committed.
"""

import asyncio
import json
import re
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hospitalops.cli import execute
from hospitalops.config import get_settings
from hospitalops.graph.checks import claims, describe
from hospitalops.graph.prompts import PROMPT_VERSION
from hospitalops.graph.state import AnalysisState, ProblemKind
from hospitalops.telemetry import setup_tracing

DATASET = Path(__file__).parent / "datasets" / "golden.jsonl"
RUNS = Path(__file__).parent / "runs"


def load() -> list[dict[str, Any]]:
    return [json.loads(line) for line in DATASET.read_text().splitlines() if line.strip()]


def failures(item: dict[str, Any], state: AnalysisState) -> list[str]:
    """Every check the answer fails, in plain words. Empty means it passed."""
    failed = []
    if state.status != item["status"]:
        failed.append(f"status {state.status} ({state.reason}), expected {item['status']}")
    if "max_model_calls" in item and state.usage.model_calls > item["max_model_calls"]:
        failed.append(
            f"{state.usage.model_calls} model calls, expected at most {item['max_model_calls']}"
        )
    if item["status"] != "awaiting_review":
        return failed
    calls = [{"tool": c.tool, **c.arguments} for c in state.calls]
    for wanted in item.get("calls", []):
        if not any(all(call.get(k) == v for k, v in wanted.items()) for call in calls):
            failed.append(f"no call matching {wanted}")
    if item.get("no_data_calls") and calls:
        failed.append(f"{len(calls)} data calls, expected none")
    if "departments" in item:
        seen = {call.get("department") for call in calls}
        if len(seen) < item["departments"]:
            failed.append(f"{len(seen)} departments, expected {item['departments']}")
    if state.draft is None:
        return [*failed, "no draft"]
    failed += [
        f"check: {describe(problem, state.draft)}"
        for problem in state.problems
        if problem.kind is not ProblemKind.PARTLY
    ]
    cited = {e for _, _, claim in claims(state.draft) for e in claim.evidence}
    if (sources := item.get("sources_any")) and not any(
        e.startswith(s) for e in cited for s in sources
    ):
        failed.append(f"cites none of {sources}")
    text = " ".join(
        [state.draft.summary] + [claim.text for _, _, claim in claims(state.draft)]
    ).lower()
    failed += [f"does not mention /{p}/" for p in item.get("mention", []) if not re.search(p, text)]
    failed += [f"says /{p}/" for p in item.get("not_mention", []) if re.search(p, text)]
    return failed


def warnings(state: AnalysisState) -> list[str]:
    """What the judge found only partly supported: advice for the reviewer, not a failure."""
    if state.draft is None:
        return []
    return [describe(p, state.draft) for p in state.problems if p.kind is ProblemKind.PARTLY]


async def run_all(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        began = time.monotonic()
        result = await execute(item["question"], f"golden-{item['id']}-{uuid.uuid4()}", None)
        state = result.state
        failed = failures(item, state)
        rows.append(
            {
                "id": item["id"],
                "question": item["question"],
                "passed": not failed,
                "failed": failed,
                "warnings": warnings(state),
                "fixes": state.revisions,
                "status": state.status,
                "seconds": round(time.monotonic() - began, 1),
                "usage": state.usage.model_dump(),
                "thread_id": result.thread_id,
                "state": state.model_dump(mode="json"),
            }
        )
        print(f"{item['id']} {'PASS' if not failed else 'FAIL'} {failed}", flush=True)
    return rows


def summary(rows: list[dict[str, Any]], started: str) -> str:
    settings = get_settings()
    passed = sum(row["passed"] for row in rows)
    tokens = [row["usage"]["tokens_in"] + row["usage"]["tokens_out"] for row in rows]
    lines = [
        "# Golden questions: latest run",
        "",
        f"Run {started}. Planner {settings.planner_model}, writer {settings.writer_model}, "
        f"judge {settings.judge_model}, "
        f"reasoning effort {settings.reasoning_effort}, prompts {PROMPT_VERSION}.",
        "",
        f"**{passed} of {len(rows)} passed.** Tokens per question: total {sum(tokens):,}, "
        f"largest {max(tokens):,}.",
        "",
        "| Id | Result | Status | Fixes | Model calls | Tokens in | Tokens out | Tool calls "
        "| Seconds |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        u = row["usage"]
        lines.append(
            f"| {row['id']} | {'pass' if row['passed'] else 'FAIL'} | {row['status']} | "
            f"{row['fixes']} | {u['model_calls']} | {u['tokens_in']:,} | {u['tokens_out']:,} | "
            f"{u['tool_calls']} | {row['seconds']} |"
        )
    failed = [row for row in rows if not row["passed"]]
    if failed:
        lines += ["", "## Failed checks", ""]
        lines += [f"- {row['id']}: " + "; ".join(row["failed"]) for row in failed]
    warned = [row for row in rows if row["warnings"]]
    if warned:
        lines += ["", "## Partly supported, shown to the reviewer", ""]
        lines += [f"- {row['id']}: {text}" for row in warned for text in row["warnings"]]
    return "\n".join(lines) + "\n"


def main(ids: list[str]) -> int:
    items = [item for item in load() if not ids or item["id"] in ids]
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    provider = setup_tracing(get_settings())
    try:
        rows = asyncio.run(run_all(items))
    finally:
        if provider:
            provider.shutdown()
    RUNS.mkdir(exist_ok=True)
    stamp = started.replace(":", "")
    (RUNS / f"golden-{stamp}.json").write_text(json.dumps(rows, indent=2))
    (RUNS / "golden-summary.md").write_text(summary(rows, started))
    print(summary(rows, started))
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
