"""The workflow against the real MCP servers and Postgres checkpoints, with a scripted model.

Run `make up && make seed` first.
"""

import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from pathlib import Path

import psycopg
import pytest

from hospitalops.config import Settings, get_settings
from hospitalops.graph.build import run_with_postgres
from hospitalops.graph.planning import check_plan
from hospitalops.graph.review import Action, Decision, report_hash
from hospitalops.graph.schemas import AnalysisPlan
from hospitalops.graph.tools import CALL_LOG, CRASH_AT_CALL, McpTools
from mcp_servers.analytics import server as analytics
from mcp_servers.hospital_data import server as hospital_data
from mcp_servers.knowledge import server as knowledge
from tests.fakes import ORTHO_PLAN, FakeTools, scripted

pytestmark = [pytest.mark.integration]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_a_run_against_the_real_servers() -> None:
    settings = Settings(otel_exporter_otlp_endpoint="")
    servers = {"analytics": analytics, "hospital_data": hospital_data, "knowledge": knowledge}
    async with McpTools.connect(servers) as tools:
        result = await run_with_postgres(
            settings, scripted(), tools, str(uuid.uuid4()), "Why did Orthopaedics waits rise?"
        )
    state = result.state
    assert state.status == "awaiting_review", state.reason
    assert state.problems == []
    waits = state.ledger[0].output
    assert waits["a"]["value"] < 16 and waits["b"]["value"] > 30  # the planted November spike
    assert state.passages and all(p.chunk_id.startswith("POL-") for p in state.passages)


@pytest.mark.anyio
async def test_a_paused_run_is_reviewed_over_new_connections() -> None:
    # Every call opens its own connection and builds its own graph, so all that carries
    # over between them is the checkpoint in Postgres.
    settings, model, tools = Settings(otel_exporter_otlp_endpoint=""), scripted(), FakeTools()
    thread = str(uuid.uuid4())
    result = await run_with_postgres(settings, model, tools, thread, "Why did waits rise?")
    for action, status in ((Action.REJECT, "awaiting_review"), (Action.APPROVE, "approved")):
        assert result.state.draft is not None
        seen = report_hash(result.state.draft)
        decision = Decision(action=action, draft_hash=seen, notes="Shorter, please.")
        result = await run_with_postgres(settings, model, tools, thread, None, decision)
        assert result.state.status == status
    assert result.state.review_round == 2
    assert len(tools.calls) == 4  # the evidence was fetched once, before the first pause


def test_the_checkpoint_role_is_walled_off() -> None:
    settings = get_settings()
    with (
        psycopg.connect(settings.graph_database_url) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("SELECT count(*) FROM ops.visits")
    with (
        psycopg.connect(settings.ops_database_url) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("SELECT count(*) FROM graph.checkpoints")


def cli(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own CLI with fixed arguments
        [sys.executable, "-m", "hospitalops.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
        check=False,
    )


def test_a_killed_run_resumes_without_repeating_finished_calls(tmp_path: Path) -> None:
    requests = [
        dict(request, departments=["ORTHO", "CARDIO"]) for request in ORTHO_PLAN["data_requests"]
    ]
    waits = check_plan(AnalysisPlan.model_validate(ORTHO_PLAN), 25).calls[0]
    script = tmp_path / "model.json"
    script.write_text(
        json.dumps(
            {
                "planner": ORTHO_PLAN | {"data_requests": requests},
                "writer": {
                    "summary": "Scripted.",
                    "findings": [{"text": "Waits were compared.", "evidence": [waits.call_id]}],
                    "hypotheses": [],
                    "policy_points": [],
                    "limitations": ["Scripted test report."],
                    "recommendations": [],
                },
                "judge": {
                    "verdicts": [
                        {"claim": claim, "support": "supported", "reason": "Scripted."}
                        for claim in ("summary", "findings-1")
                    ]
                },
            }
        )
    )
    log = tmp_path / "calls.jsonl"
    env = os.environ | {CALL_LOG: str(log), "OTEL_EXPORTER_OTLP_ENDPOINT": ""}
    thread = str(uuid.uuid4())
    question = ["ask", "Why did Orthopaedics waits rise?", "--thread", thread]

    first = cli(*question, "--scripted-model", str(script), env=env | {CRASH_AT_CALL: "4"})
    assert first.returncode == -9, first.stderr  # killed with SIGKILL, no clean-up ran
    second = cli("resume", thread, "--scripted-model", str(script), env=env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "status awaiting_review" in second.stdout

    events = [json.loads(line) for line in log.read_text().splitlines()]
    first_pid, second_pid = events[0]["pid"], events[-1]["pid"]
    assert first_pid != second_pid
    done_first = {e["call_id"] for e in events if e["pid"] == first_pid and e["event"] == "done"}
    started_second = {e["call_id"] for e in events if e["pid"] == second_pid}
    assert len(done_first) >= 3
    assert not done_first & started_second  # nothing finished before the kill ran again
    done = Counter(e["call_id"] for e in events if e["event"] == "done")
    assert len(done) == 7 and set(done.values()) == {1}  # 6 data calls and 1 search, once each
