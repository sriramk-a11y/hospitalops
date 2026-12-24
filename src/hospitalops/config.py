"""Settings, read from the environment or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The defaults match docker-compose.yml, so a clean clone needs no .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    # The owner of the database: used for migrations and loading, never by an MCP server.
    database_url: str = "postgresql://hospitalops:devpassword@localhost:5432/hospitalops"
    # One read-only role for each kind of data.
    ops_database_url: str = "postgresql://ro_ops:devpassword@localhost:5432/hospitalops"
    kb_database_url: str = "postgresql://ro_kb:devpassword@localhost:5432/hospitalops"
    # The workflow's checkpoints. This role can write only to the graph schema.
    graph_database_url: str = "postgresql://rw_graph:devpassword@localhost:5432/hospitalops"
    # The API's analyses, approvals and audit log. This role can only add to the audit log.
    app_database_url: str = "postgresql://rw_app:devpassword@localhost:5432/hospitalops"
    # The reporting server. This role reads approved reports and nothing else.
    reports_database_url: str = "postgresql://ro_reports:devpassword@localhost:5432/hospitalops"
    # The compliance engine. This role can add policies, records and results, never change them.
    compliance_database_url: str = (
        "postgresql://rw_compliance:devpassword@localhost:5432/hospitalops"
    )
    embed_model: str = "BAAI/bge-small-en-v1.5"

    # Models. The key comes from a Codespaces secret, never from a file in the repo.
    llm_base_url: str = "https://api.groq.com/openai/v1"
    groq_api_key: SecretStr | None = None
    planner_model: str = "openai/gpt-oss-20b"
    writer_model: str = "openai/gpt-oss-120b"
    # A different model family from the writer, so it is less likely to share its blind spots.
    judge_model: str = "qwen/qwen3.8-27b"
    # Groq allows this model only 1,000 output tokens a minute on the free plan. That limit
    # is not on the rate limits page; it came back in a 429 error on 2026-12-24.
    judge_max_output_tokens: int = 900
    judge_requests_per_minute: int = 1
    judge_reasoning_effort: str = "none"  # reasoning would use up the output limit
    reasoning_effort: str = "low"
    # Groq free plan limits for each model (checked 2026-12-24).
    requests_per_minute: int = 10
    tokens_per_minute: int = 8000

    # The API. The secret signs the session cookie; in dev a random one is made at startup.
    session_secret: SecretStr | None = None
    # A JSON file with fixed model answers, for tests and trying the screen without Groq.
    scripted_model: Path | None = None

    # Budgets for one run.
    max_tool_calls_per_run: int = 25
    max_tokens_per_run: int = 30000
    max_model_calls_per_run: int = 8
    max_run_seconds: float = 300
    max_revisions: int = 2  # fixes the Verifier may ask the writer for

    # Tracing. An empty endpoint turns tracing off.
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"


@lru_cache
def get_settings() -> Settings:
    return Settings()
