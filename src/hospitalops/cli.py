"""Command line. Run `uv run hospitalops ask "question"` inside the Codespace.

hospitalops ask "Why did Orthopaedics waits go up in November?"
hospitalops resume <thread_id>
"""

import argparse
import asyncio
import sys
import time
import uuid
from pathlib import Path

from hospitalops.config import get_settings
from hospitalops.graph.build import RunResult, run_with_postgres
from hospitalops.graph.checks import describe
from hospitalops.graph.llm import ChatModel, OpenAICompatibleModel, ScriptedModel
from hospitalops.graph.state import AnalysisState
from hospitalops.graph.tools import McpTools
from hospitalops.telemetry import setup_tracing


def render(state: AnalysisState) -> str:
    """The draft as plain text, with each claim's evidence in brackets."""
    if state.draft is None:
        return f"No report. Status: {state.status}. {state.reason or ''}".strip()
    draft = state.draft
    lines = ["SUMMARY", draft.summary]
    for title, claims in (
        ("FINDINGS", draft.findings),
        ("POSSIBLE FACTORS (hypotheses, not proven causes)", draft.hypotheses),
        ("POLICY", draft.policy_points),
        ("RECOMMENDATIONS", draft.recommendations),
    ):
        lines += ["", title] + [f"- {c.text} [{', '.join(c.evidence)}]" for c in claims]
    lines += ["", "LIMITATIONS"] + [f"- {text}" for text in draft.limitations]
    if state.problems:
        lines += ["", "THE VERIFIER FOUND PROBLEMS"] + [
            f"- {describe(p, draft)}" for p in state.problems
        ]
    return "\n".join(lines)


async def execute(question: str | None, thread_id: str, scripted: Path | None) -> RunResult:
    settings = get_settings()
    model: ChatModel = (
        ScriptedModel.from_file(scripted) if scripted else OpenAICompatibleModel(settings)
    )
    async with McpTools.connect(McpTools.stdio_servers()) as tools:
        return await run_with_postgres(settings, model, tools, thread_id, question)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hospitalops")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask", help="Answer a question with a draft report")
    ask.add_argument("question")
    ask.add_argument("--thread", help="Thread id to use; a new one by default")
    resume = commands.add_parser("resume", help="Finish a run that stopped part way")
    resume.add_argument("thread")
    for command in (ask, resume):
        command.add_argument("--scripted-model", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    provider = setup_tracing(get_settings())
    thread_id = args.thread or str(uuid.uuid4())
    question = args.question if args.command == "ask" else None
    began = time.monotonic()
    try:
        result = asyncio.run(execute(question, thread_id, args.scripted_model))
    finally:
        if provider:
            provider.shutdown()
    state = result.state
    print(render(state))
    print(
        f"\nthread {result.thread_id} | status {state.status} | "
        f"{state.usage.model_calls} model calls, {state.usage.tokens} tokens, "
        f"{state.usage.tool_calls} tool calls | {time.monotonic() - began:.1f} s"
    )
    if result.timed_out:
        print(f"The run hit its time limit. Resume it with: hospitalops resume {thread_id}")
    if result.unavailable:
        print(f"Stopped: {result.unavailable}")
        print(f"Resume it later with: hospitalops resume {thread_id}")
    return 0 if state.status == "awaiting_review" else 1


if __name__ == "__main__":
    sys.exit(main())
