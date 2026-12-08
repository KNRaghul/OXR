"""All configuration, read from environment / .env."""
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    somark_base_url: str = "https://free-oxr.somark.ai/api/v1"
    somark_api_key: str = "dummy"

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"

    output_dir: Path = Path("./output")
    max_file_mb: float = 10  # Free OXR API limit (docs: 10 MB / 20 pages per request)
    http_timeout_s: float = 120
    max_retries: int = 3
    retry_backoff_s: float = 2  # sleep = retry_backoff_s * 2**attempt
    math_tolerance: Decimal = Decimal("0.02")

    @property
    def somark_ready(self) -> bool:
        return bool(self.somark_base_url)

    @property
    def llm_ready(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)


@lru_cache
def get_settings() -> Settings:
    return Settings()
