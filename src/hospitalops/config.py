"""Settings, read from the environment or a local .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The defaults match docker-compose.yml, so a clean clone needs no .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    database_url: str = "postgresql://hospitalops:devpassword@localhost:5432/hospitalops"


@lru_cache
def get_settings() -> Settings:
    return Settings()
