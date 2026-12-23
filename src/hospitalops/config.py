"""Settings, read from the environment or a local .env file."""

from functools import lru_cache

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
    embed_model: str = "BAAI/bge-small-en-v1.5"


@lru_cache
def get_settings() -> Settings:
    return Settings()
