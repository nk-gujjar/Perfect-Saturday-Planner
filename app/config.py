"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for Perfect Saturday Planner."""

    app_name: str = "Perfect Saturday Planner"
    app_env: str = "development"
    log_level: str = "INFO"

    llm_api_key: Optional[str] = None
    cohere_api_key: Optional[str] = None
    llm_model: str = "command-a-03-2025"

    external_api_timeout: float = 4.0
    nominatim_user_agent: str = "PerfectSaturdayPlanner/1.0"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def effective_cohere_api_key(self) -> Optional[str]:
        """Return the active Cohere API key from COHERE_API_KEY or LLM_API_KEY."""
        key = self.cohere_api_key or self.llm_api_key
        return key.strip() if key and key.strip() else None

    @property
    def effective_cohere_model(self) -> str:
        """Return a valid Cohere model name, replacing leftover non-Cohere defaults."""
        model = (self.llm_model or "").strip()
        if not model or model.startswith(("gpt-", "o1", "o3", "gemini-")):
            return "command-a-03-2025"
        return model


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
