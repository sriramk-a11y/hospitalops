"""The endpoints. `create_app` takes the model and the tools as functions, so tests can fake
them.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hospitalops.api.auth import (
    COOKIE,
    DEMO_USERS,
    SESSION_HOURS,
    Analyst,
    CurrentUser,
    Reviewer,
    User,
    UserRole,
    session_secret,
    sign,
)
from hospitalops.api.runner import ConnectTools, Runner
from hospitalops.config import Settings, get_settings
from hospitalops.db import ROOT
from hospitalops.graph.checks import MAX_QUESTION_CHARS
from hospitalops.graph.llm import ChatModel, OpenAICompatibleModel, ScriptedModel
from hospitalops.graph.review import MAX_REVIEW_ROUNDS, StaleDecision
from hospitalops.graph.schemas import Report
from hospitalops.graph.state import Problem, Usage
from hospitalops.graph.tools import REPORT_TOOLS, McpTools, ToolFailed
from hospitalops.reviews import store
from hospitalops.reviews.decisions import ApprovalBlocked, approve, reject
from hospitalops.reviews.store import Analysis, AnalysisSummary, AuditEntry, Evidence, SavedReport
from hospitalops.telemetry import setup_tracing

log = logging.getLogger(__name__)

WEB = ROOT / "web" / "dist"
ACTIVE = ("queued", "running")


def no_nul(text: str) -> str:
    if "\x00" in text:  # Postgres cannot store it
        raise ValueError("the text has a character that cannot be saved")
    return text


type Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1), AfterValidator(no_nul)
]


class SignIn(BaseModel):
    user: Literal["analyst", "reviewer"]


class Question(BaseModel):
    question: Text = Field(max_length=MAX_QUESTION_CHARS)


class Approval(BaseModel):
    draft_hash: str = Field(description="The hash of the draft that the reviewer read.")
    report: Report | None = Field(None, description="The edited text, if it was edited.")


class Rejection(BaseModel):
    draft_hash: str
    notes: Text = Field(max_length=1000)
    final: bool = Field(False, description="End the analysis instead of asking for a new draft.")


class ProblemView(Problem):
    blocks_approval: bool


class AnalysisDetail(AnalysisSummary):
    draft: Report | None
    draft_hash: str | None
    problems: list[ProblemView]
    evidence: Evidence
    usage: Usage | None
    max_review_rounds: int
    report: SavedReport | None


async def readable(key: UUID, user: CurrentUser, request: Request) -> Analysis:
    """The analysis, if this user may see it. Otherwise 404, which does not say it exists."""
    found: Analysis | None = await request.app.state.runner.db(store.get, key)
    if found is None or (user.role is not UserRole.REVIEWER and found.asked_by != user.id):
        raise HTTPException(404, "There is no such analysis.")
    return found


Readable = Annotated[Analysis, Depends(readable)]
router = APIRouter(prefix="/api")


def runner(request: Request) -> Runner:
    found: Runner = request.app.state.runner
    return found


TheRunner = Annotated[Runner, Depends(runner)]


@router.post("/auth/dev-login")
def dev_login(body: SignIn, request: Request, response: Response) -> User:
    if request.app.state.settings.app_env != "dev":
        raise HTTPException(404, "Not found.")
    response.set_cookie(
        COOKIE,
        sign(body.user, request.app.state.secret),
        max_age=SESSION_HOURS * 3600,
        httponly=True,  # page scripts cannot read it
        samesite="strict",  # other sites cannot use it
        secure=request.url.scheme == "https",
    )
    return DEMO_USERS[body.user]


@router.post("/auth/logout", status_code=204)
def logout(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(user: CurrentUser) -> User:
    return user


@router.post("/analyses", status_code=202)
async def ask(body: Question, user: Analyst, runs: TheRunner) -> AnalysisSummary:
    created = await runs.db(store.create, body.question, user.id)
    runs.wake()
    return created


@router.get("/analyses")
async def list_analyses(user: CurrentUser, runs: TheRunner) -> list[AnalysisSummary]:
    only = None if user.role is UserRole.REVIEWER else user.id
    return await runs.db(store.recent, only)


@router.get("/analyses/{key}")
async def show(found: Readable, runs: TheRunner) -> AnalysisDetail:
    report = await runs.db(store.get_report, found.id)
    problems = [
        ProblemView(**problem.model_dump(), blocks_approval=problem.blocking)
        for problem in found.problems
    ]
    return AnalysisDetail(
        **found.model_dump(exclude={"problems", "decision"}),
        problems=problems,
        max_review_rounds=MAX_REVIEW_ROUNDS,
        report=report,
    )


@router.get("/analyses/{key}/events", response_class=EventSourceResponse)
async def events(found: Readable, runs: TheRunner) -> AsyncIterator[ServerSentEvent]:
    """Each step as it starts and finishes, then one "ended" event with the new status."""
    async for step in runs.progress.follow(found.id):
        if step:
            yield ServerSentEvent(event="step", data=step)
            continue
        latest = await runs.db(store.get, found.id)
        if latest is None or latest.status not in ACTIVE:
            break
    latest = await runs.db(store.get, found.id)
    yield ServerSentEvent(event="ended", data={"status": latest.status if latest else "gone"})


@router.post("/analyses/{key}/approve")
async def approve_draft(key: UUID, body: Approval, user: Reviewer, runs: TheRunner) -> SavedReport:
    url = runs.settings.app_database_url
    report = await run_in_threadpool(approve, url, key, user.id, body.draft_hash, body.report)
    runs.wake()
    return report


@router.post("/analyses/{key}/reject")
async def reject_draft(
    key: UUID, body: Rejection, user: Reviewer, runs: TheRunner
) -> AnalysisSummary:
    url = runs.settings.app_database_url
    await run_in_threadpool(
        reject, url, key, user.id, body.draft_hash, body.notes, final=body.final
    )
    runs.wake()
    return await runs.db(store.lock, key)


@router.post("/analyses/{key}/retry", status_code=202)
async def retry_run(user: Analyst, found: Readable, runs: TheRunner) -> AnalysisSummary:
    if not await runs.db(store.retry, found.id, user.id):
        raise HTTPException(409, "Only a stopped analysis can be retried.")
    runs.wake()
    return await runs.db(store.lock, found.id)


@router.get("/analyses/{key}/audit")
async def audit(user: Reviewer, found: Readable, runs: TheRunner) -> list[AuditEntry]:
    return await runs.db(store.history, found.id)


@router.get("/analyses/{key}/report", response_class=Response)
async def download(
    found: Readable, runs: TheRunner, file_format: Literal["markdown", "csv"] = "markdown"
) -> Response:
    """The approved report as a file, made by the reporting server."""
    if found.status != "approved":
        raise HTTPException(404, "This analysis has no approved report.")
    servers = McpTools.stdio_servers(
        REPORT_TOOLS, REPORTS_DATABASE_URL=runs.settings.reports_database_url
    )
    arguments = {"analysis_id": str(found.id), "file_format": file_format}
    async with McpTools.connect(servers) as tools:
        # Caught in here, because leaving the connection wraps an error in a group.
        try:
            file = await tools.call(
                "render_report", arguments, call_id=str(found.id), allowed=REPORT_TOOLS
            )
        except ToolFailed:
            log.exception("the report of analysis %s could not be made", found.id)
            file = None
    if file is None:
        raise HTTPException(502, "The report could not be made. Try again.")
    headers = {"Content-Disposition": f'attachment; filename="{file["filename"]}"'}
    return Response(file["content"], media_type=file["media_type"], headers=headers)


class SecurityHeaders:
    """Tell the browser to run only our own files, and never inside another site's page."""

    HEADERS = (
        (
            b"content-security-policy",
            b"default-src 'self'; img-src 'self' data:; "
            b"frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        ),
        (b"x-content-type-options", b"nosniff"),
        (b"referrer-policy", b"no-referrer"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *self.HEADERS]
            await send(message)

        # The API's own /docs page loads its scripts from a CDN, so it is left out.
        plain = scope["type"] != "http" or scope["path"] == "/docs"
        await self.app(scope, receive, send if plain else with_headers)


def problem_response(status: int) -> Callable[[Request, Exception], JSONResponse]:
    def respond(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status)

    return respond


def default_model(settings: Settings) -> ChatModel:
    if settings.scripted_model:
        return ScriptedModel.from_file(settings.scripted_model)
    return OpenAICompatibleModel(settings)


def create_app(
    settings: Settings | None = None,
    make_model: Callable[[], ChatModel] | None = None,
    connect_tools: ConnectTools | None = None,
) -> FastAPI:
    config = settings or get_settings()
    if config.scripted_model and config.app_env != "dev":
        raise RuntimeError("SCRIPTED_MODEL is only for tests and local development.")
    secret = session_secret(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        provider = setup_tracing(config, "hospitalops-api")
        app.state.runner = Runner(
            config,
            make_model or (lambda: default_model(config)),
            connect_tools or (lambda: McpTools.connect(McpTools.stdio_servers())),
        )
        await app.state.runner.start()
        try:
            yield
        finally:
            await app.state.runner.stop()
            if provider:
                provider.shutdown()

    app = FastAPI(title="HospitalOps", lifespan=lifespan)
    app.state.settings = config
    app.state.secret = secret
    app.add_middleware(SecurityHeaders)
    app.include_router(router)
    if WEB.is_dir():  # built with `make web`; without it, only the API is served
        app.mount("/", StaticFiles(directory=WEB, html=True))
    app.add_exception_handler(store.NotFound, problem_response(404))
    app.add_exception_handler(StaleDecision, problem_response(409))
    app.add_exception_handler(ApprovalBlocked, problem_response(422))
    return app
