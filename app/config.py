"""Service settings, read from environment variables.

A local `.env` file is read for convenience during development; real environment variables win.
Nothing secret has a default: DATABASE_URL must be provided.
"""
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    tenants_file: Path = Path("seed/tenants.json")
    worker_threads: int = Field(default=2, ge=1)
    # How long a superseded clean table survives, so readers already using it can finish.
    build_cleanup_grace_seconds: int = Field(default=300, ge=0)
    db_pool_max_size: int = Field(default=20, ge=2)
    log_level: str = "INFO"
