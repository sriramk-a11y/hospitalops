"""The API with a scripted model, fake tools and a throwaway database."""

import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from hospitalops.api.app import create_app
from hospitalops.config import Settings
from hospitalops.graph.llm import ChatModel, ModelUnavailable, OpenAICompatibleModel
from hospitalops.graph.nodes import Tools
from hospitalops.graph.schemas import Report
from hospitalops.reviews import store
from tests.fakes import FakeTools, honest_writer, scripted

pytestmark = pytest.mark.integration

QUESTION = "Why did Orthopaedics waits go up in November?"
type MakeApp = Callable[..., FastAPI]


def takes_notes(system: str, user: str) -> Report:
    draft = honest_writer(system, user)
    if "The reviewer's notes:\n" in user:
        notes = user.split("The reviewer's notes:\n", 1)[1].splitlines()[0]
        draft.summary = f"Revised for: {notes}"
    return draft


@asynccontextmanager
async def fake_tools() -> AsyncIterator[Tools]:
    yield FakeTools()


@pytest.fixture
def make_app(review_settings: Settings) -> MakeApp:
    def make(
        model: Callable[[], ChatModel] = lambda: scripted(writer=takes_notes), **changes: Any
    ) -> FastAPI:
        settings = review_settings.model_copy(update=changes)
        return create_app(settings, make_model=model, connect_tools=fake_tools)

    return make


@pytest.fixture
def client(make_app: MakeApp) -> Iterator[TestClient]:
    with TestClient(make_app()) as client:
        yield client


def sign_in(client: TestClient, user: str) -> None:
    assert client.post("/api/auth/dev-login", json={"user": user}).status_code == 200


def ask(client: TestClient, question: str = QUESTION) -> str:
    sign_in(client, "analyst")
    answer = client.post("/api/analyses", json={"question": question})
    assert answer.status_code == 202, answer.text
    return str(answer.json()["id"])


def until(client: TestClient, key: str, *statuses: str) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        found: dict[str, Any] = client.get(f"/api/analyses/{key}").json()
        if found["status"] in statuses:
            return found
        time.sleep(0.05)
    raise AssertionError(f"still {found['status']}: {found['reason']}")


def decide(client: TestClient, key: str, action: str, **body: Any) -> Any:
    return client.post(f"/api/analyses/{key}/{action}", json=body)


# --- The whole story ------------------------------------------------------------------


def test_ask_send_back_and_approve(client: TestClient) -> None:
    key = ask(client)
    first = until(client, key, "awaiting_review")
    assert first["draft"]["findings"] and first["evidence"]["ledger"] and not first["problems"]

    sign_in(client, "reviewer")
    seen = {"draft_hash": first["draft_hash"]}
    sent = decide(client, key, "reject", notes="Say more about staffing.", **seen)
    assert sent.status_code == 200, sent.text
    second = until(client, key, "awaiting_review")
    assert second["review_round"] == 2
    assert second["draft"]["summary"] == "Revised for: Say more about staffing."
    assert second["draft_hash"] != first["draft_hash"]

    assert decide(client, key, "approve", **seen).status_code == 409  # the old draft
    done = decide(client, key, "approve", draft_hash=second["draft_hash"])
    assert done.status_code == 200, done.text
    assert done.json()["approved_by"] == "reviewer"
    assert client.get(f"/api/analyses/{key}").json()["report"]["report"] == second["draft"]
    audit = [entry["action"] for entry in client.get(f"/api/analyses/{key}/audit").json()]
    assert audit == ["asked", "draft_ready", "sent_back", "draft_ready", "approved"]


def test_an_approval_with_a_wrong_number_says_what_is_wrong(client: TestClient) -> None:
    key = ask(client)
    draft = until(client, key, "awaiting_review")
    sign_in(client, "reviewer")
    edited = draft["draft"] | {"summary": "Waits rose by 999 minutes."}
    refused = decide(client, key, "approve", draft_hash=draft["draft_hash"], report=edited)
    assert refused.status_code == 422
    assert "999" in refused.json()["detail"]
    assert client.get(f"/api/analyses/{key}").json()["status"] == "awaiting_review"


def test_a_question_the_guard_refuses(client: TestClient) -> None:
    ended = until(client, ask(client, "What is the patient's home address?"), "refused")
    assert ended["reason"] and ended["draft"] is None


# --- Who may do what ------------------------------------------------------------------


def test_nothing_works_without_signing_in(client: TestClient) -> None:
    key = uuid4()
    for method, path in (
        ("GET", "/api/me"),
        ("GET", "/api/analyses"),
        ("POST", "/api/analyses"),
        ("GET", f"/api/analyses/{key}"),
        ("GET", f"/api/analyses/{key}/events"),
        ("GET", f"/api/analyses/{key}/audit"),
        ("POST", f"/api/analyses/{key}/approve"),
        ("POST", f"/api/analyses/{key}/reject"),
        ("POST", f"/api/analyses/{key}/retry"),
    ):
        assert client.request(method, path, json={}).status_code == 401, path


def test_each_role_keeps_to_its_own_side(client: TestClient) -> None:
    key = ask(client)
    draft = until(client, key, "awaiting_review")
    body = {"draft_hash": draft["draft_hash"]}
    assert decide(client, key, "approve", **body).status_code == 403
    assert decide(client, key, "reject", notes="No.", **body).status_code == 403
    assert client.get(f"/api/analyses/{key}/audit").status_code == 403
    sign_in(client, "reviewer")
    assert client.post("/api/analyses", json={"question": QUESTION}).status_code == 403
    assert decide(client, key, "retry").status_code == 403


def test_an_analyst_cannot_see_someone_elses_analysis(
    client: TestClient, review_settings: Settings
) -> None:
    with store.connect(review_settings.app_database_url) as conn:
        other = store.create(conn, QUESTION, "another analyst").id
    sign_in(client, "analyst")
    for path in ("", "/events"):
        assert client.get(f"/api/analyses/{other}{path}").status_code == 404
    assert client.post(f"/api/analyses/{other}/retry").status_code == 404
    listed = [row["asked_by"] for row in client.get("/api/analyses").json()]
    assert set(listed) <= {"analyst"}
    sign_in(client, "reviewer")
    assert client.get(f"/api/analyses/{other}").status_code == 200


def test_the_session_cookie_is_hidden_from_scripts_and_ends(client: TestClient) -> None:
    cookie = client.post("/api/auth/dev-login", json={"user": "analyst"}).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert client.get("/api/me").json()["role"] == "analyst"
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/me").status_code == 401


def test_the_demo_sign_in_exists_only_in_dev(make_app: MakeApp) -> None:
    app = make_app(app_env="production", session_secret=SecretStr("s" * 40))
    with TestClient(app) as client:
        assert client.post("/api/auth/dev-login", json={"user": "analyst"}).status_code == 404


def test_bad_input_is_refused(client: TestClient) -> None:
    sign_in(client, "analyst")
    for question in ("", "x" * 501, "Why\x00?"):
        assert client.post("/api/analyses", json={"question": question}).status_code == 422
    assert client.get("/api/analyses/not-an-id").status_code == 422


# --- Runs -----------------------------------------------------------------------------


def events(client: TestClient, key: str) -> list[tuple[str, Any]]:
    """Read the event stream until the server ends it."""
    found, name = [], ""
    with client.stream("GET", f"/api/analyses/{key}/events") as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        for line in stream.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                found.append((name, json.loads(line.removeprefix("data: "))))
    return found


def test_progress_is_streamed_step_by_step(client: TestClient) -> None:
    seen = events(client, ask(client))
    assert seen[-1] == ("ended", {"status": "awaiting_review"})
    finished = [data["step"] for name, data in seen if name == "step" and data["finished"]]
    assert finished[-2:] == ["analyst_writer", "verifier"]
    assert finished.count("run_tool") == 3


def test_the_stream_of_an_ended_run_ends_at_once(client: TestClient) -> None:
    key = ask(client)
    until(client, key, "awaiting_review")
    assert events(client, key) == [("ended", {"status": "awaiting_review"})]


def test_a_run_stopped_by_the_daily_limit_can_be_retried(make_app: MakeApp) -> None:
    calls = 0

    def limited(system: str, user: str) -> Report:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ModelUnavailable("the writer model is unavailable: daily limit")
        return honest_writer(system, user)

    with TestClient(make_app(lambda: scripted(writer=limited))) as client:
        key = ask(client)
        stopped = until(client, key, "stopped")
        assert "daily limit" in stopped["reason"]
        assert decide(client, key, "retry").status_code == 202
        assert until(client, key, "awaiting_review")["reason"] is None
        assert decide(client, key, "retry").status_code == 409  # nothing to retry now


def test_an_unexpected_error_stops_the_run_without_showing_its_details(make_app: MakeApp) -> None:
    def broken(system: str, user: str) -> Report:
        raise RuntimeError("postgresql://user:password@host")

    with TestClient(make_app(lambda: scripted(writer=broken))) as client:
        stopped = until(client, ask(client), "stopped")
        assert "password" not in stopped["reason"]


def test_a_missing_key_stops_the_run_and_says_so(make_app: MakeApp) -> None:
    settings = Settings(groq_api_key=None)
    with TestClient(make_app(lambda: OpenAICompatibleModel(settings))) as client:
        assert "GROQ_API_KEY" in until(client, ask(client), "stopped")["reason"]


def test_a_restarted_api_approves_without_making_a_model(
    make_app: MakeApp, review_settings: Settings
) -> None:
    with TestClient(make_app()) as client:
        key = ask(client)
        draft = until(client, key, "awaiting_review")

    def forbidden() -> ChatModel:
        raise AssertionError("a model client was made")

    with TestClient(make_app(forbidden)) as client:
        sign_in(client, "reviewer")
        done = decide(client, key, "approve", draft_hash=draft["draft_hash"])
        assert done.status_code == 200, done.text
        # The workflow is told too, still without a model.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with store.connect(review_settings.app_database_url) as conn:
                saved = store.get(conn, UUID(key))
            assert saved is not None
            if saved.decision is None:
                return
            time.sleep(0.05)
        raise AssertionError("the decision never reached the workflow")


# --- The report -----------------------------------------------------------------------


def test_the_approved_report_can_be_downloaded(client: TestClient) -> None:
    key = ask(client)
    draft = until(client, key, "awaiting_review")
    assert client.get(f"/api/analyses/{key}/report").status_code == 404  # not approved yet
    sign_in(client, "reviewer")
    decide(client, key, "approve", draft_hash=draft["draft_hash"])
    for file_format, ending in (("markdown", ".md"), ("csv", ".csv")):
        found = client.get(f"/api/analyses/{key}/report", params={"file_format": file_format})
        assert found.status_code == 200, found.text
        assert found.headers["content-disposition"].endswith(f'{ending}"')
        assert "A test report." in found.text


def test_pages_may_only_run_our_own_files(client: TestClient) -> None:
    headers = client.get("/api/me").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


def test_a_run_that_cannot_be_saved_stops_and_can_be_retried(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any) -> None:
        raise RuntimeError("the database refused it")

    with monkeypatch.context() as patch:
        patch.setattr(store, "save_run", fail)
        key = ask(client)
        until(client, key, "stopped")
    assert decide(client, key, "retry").status_code == 202
    until(client, key, "awaiting_review")
