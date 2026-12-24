"""Kill the API while a draft waits for review, start it again without a key, and approve."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import pytest

from hospitalops.config import Settings
from hospitalops.graph.planning import check_plan
from hospitalops.graph.schemas import AnalysisPlan
from hospitalops.graph.tools import CRASH_AT_CALL
from tests.fakes import ORTHO_PLAN

pytestmark = pytest.mark.integration

type Running = tuple[subprocess.Popen[bytes], httpx2.Client]


@pytest.fixture
def script(tmp_path: Path) -> Path:
    waits = check_plan(AnalysisPlan.model_validate(ORTHO_PLAN), 25).calls[0]
    writer = {
        "summary": "Scripted.",
        "findings": [{"text": "Waits were compared.", "evidence": [waits.call_id]}],
        "hypotheses": [],
        "policy_points": [],
        "limitations": ["Scripted test report."],
        "recommendations": [],
    }
    path = tmp_path / "model.json"
    answers = {"planner": ORTHO_PLAN, "writer": writer, "judge": {"verdicts": []}}
    path.write_text(json.dumps(answers))
    return path


@contextmanager
def api(settings: Settings, **extra: str) -> Iterator[Running]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if key != "GROQ_API_KEY"}
    env |= {
        # Reviews go to the throwaway database. The hospital data is the seeded one.
        "APP_DATABASE_URL": settings.app_database_url,
        "GRAPH_DATABASE_URL": settings.graph_database_url,
        "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        **extra,
    }
    command = ["-m", "uvicorn", "--factory", "hospitalops.api.app:create_app", "--port", str(port)]
    process = subprocess.Popen([sys.executable, *command], env=env)  # noqa: S603
    try:
        with httpx2.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
            for _ in range(200):
                try:
                    client.get("/api/me")
                    break
                except httpx2.TransportError:
                    time.sleep(0.1)
            yield process, client
    finally:
        process.kill()
        process.wait()


def sign_in(client: httpx2.Client, user: str) -> None:
    assert client.post("/api/auth/dev-login", json={"user": user}).status_code == 200


def until(client: httpx2.Client, key: str, status: str) -> dict[str, Any]:
    for _ in range(600):
        found: dict[str, Any] = client.get(f"/api/analyses/{key}").json()
        if found["status"] == status:
            return found
        time.sleep(0.1)
    raise AssertionError(f"still {found['status']}: {found['reason']}")


def ask(client: httpx2.Client) -> str:
    sign_in(client, "analyst")
    question = {"question": "Why did Orthopaedics waits rise?"}
    return str(client.post("/api/analyses", json=question).json()["id"])


def test_a_draft_can_be_approved_after_the_api_was_killed(
    review_settings: Settings, script: Path
) -> None:
    with api(review_settings, SCRIPTED_MODEL=str(script)) as (process, client):
        key = ask(client)
        draft = until(client, key, "awaiting_review")
        process.send_signal(signal.SIGKILL)
        process.wait()
    with api(review_settings) as (_, client):  # no scripted model and no key
        sign_in(client, "reviewer")
        body = {"draft_hash": draft["draft_hash"]}
        done = client.post(f"/api/analyses/{key}/approve", json=body)
        assert done.status_code == 200, done.text


def test_a_run_that_was_cut_off_finishes_after_a_restart(
    review_settings: Settings, script: Path
) -> None:
    model = {"SCRIPTED_MODEL": str(script)}
    with api(review_settings, **model, **{CRASH_AT_CALL: "2"}) as (process, client):
        key = ask(client)
        assert process.wait(timeout=40) == -signal.SIGKILL
    with api(review_settings, **model) as (_, client):
        sign_in(client, "reviewer")
        until(client, key, "awaiting_review")
        audit = [entry["action"] for entry in client.get(f"/api/analyses/{key}/audit").json()]
    assert audit == ["asked", "resumed_after_restart", "draft_ready"]
