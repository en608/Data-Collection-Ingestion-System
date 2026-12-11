from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # The demo value is only for explicitly injected automated-test fixtures.
    app_mode: Literal["demo", "live"] = "live"
    data_dir: Path = ROOT / "data"
    database_url: str = ""
    postgres_host: str = ""
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "fieldnotes"
    postgres_user: str = "fieldnotes"
    postgres_password: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    tavily_api_key: str = ""
    knowledge_space_id: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    knowledge_space_name: str = "我的资料库"
    ragflow_api_base: str = ""
    ragflow_dataset_id: str = ""
    ragflow_api_key: str = ""
    ragflow_api_version: Literal["v1.0.0-rc3"] = "v1.0.0-rc3"
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    worker_poll_seconds: float = 1.0
    worker_lease_seconds: int = 180
    indexing_poll_seconds: int = 8
    indexing_timeout_seconds: int = 1800
    max_results: int = Field(default=20, ge=1, le=20)
    max_candidates: int = Field(default=50, ge=1, le=100)
    crawl_concurrency: int = Field(default=3, ge=1, le=8)
    material_retention_days: int = 7
    service_token: str = ""

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        if self.postgres_host:
            from sqlalchemy import URL
            return URL.create('postgresql+psycopg', username=self.postgres_user,
                              password=self.postgres_password, host=self.postgres_host,
                              port=self.postgres_port, database=self.postgres_db).render_as_string(hide_password=False)
        return f"sqlite:///{self.data_dir.resolve() / 'research.db'}"

    @property
    def namespace(self) -> str:
        # Mode separation prevents demo material from leaking into live retrieval.
        return "demo" if self.app_mode == "demo" else f"ragflow:{self.knowledge_space_id}"

    def missing(self, purpose: str = "all") -> list[str]:
        if self.app_mode == "demo":
            return []
        groups = {
            "search": ["tavily_api_key"],
            "knowledge": ["ragflow_api_base", "ragflow_dataset_id", "ragflow_api_key"],
            "llm": ["llm_api_base", "llm_api_key", "llm_model"],
        }
        names = sum(groups.values(), []) if purpose == "all" else groups[purpose]
        return [name.upper() for name in names if not getattr(self, name).strip()]


@lru_cache
def get_settings() -> Settings:
    # Runtime entry points always use real services. Old APP_MODE=demo values in
    # an environment or .env must not silently enable generated sample data.
    return Settings(app_mode="live")
