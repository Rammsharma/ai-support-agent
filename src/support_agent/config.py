"""Runtime configuration, loaded from environment variables or a local .env file."""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"), env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    # --- LLM -----------------------------------------------------------------
    llm_provider: Literal["openai", "gemini", "groq"] = "openai"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    gemini_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY")
    )
    gemini_model: str = "gemini-flash-lite-latest"  # alias survives Google retiring pinned versions
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    llm_temperature: float = 0.0
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    llm_triage: bool = True  # False = keyword triage only (no extra LLM call)

    # --- Storage -------------------------------------------------------------
    storage_backend: Literal["memory", "mongodb", "dynamodb"] = "memory"
    mongodb_uri: str | None = None
    mongodb_db: str = "support_agent"
    dynamodb_table: str = "ai-support-agent"
    aws_region: str = "ap-south-1"
    dynamodb_endpoint_url: str | None = None  # e.g. http://localhost:8000 for DynamoDB Local
    conversation_ttl_days: int = 7

    # --- Business rules / guardrails ----------------------------------------
    company_name: str = "Acme Store"
    auto_refund_limit: float = 100.0
    refund_window_days: int = 30
    max_tool_iterations: int = 6
    max_history_messages: int = 30

    # --- API -----------------------------------------------------------------
    api_key: str | None = None  # if set, every /v1 request must send X-API-Key
    rate_limit_per_hour: int = 0  # chat messages per client IP per hour; 0 = unlimited
    demo_mode: bool = False  # serves the demo UI helpers: customer switcher and data reset
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
