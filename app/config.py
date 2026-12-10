"""Environment settings for the recommendation API."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-20b"
    llm_timeout_seconds: float = 20
    # gpt-oss default reasoning is "medium", which spends hidden output tokens.
    llm_reasoning_effort: str = "low"
    # Ceiling for one completion, including reasoning tokens. Stays far under 8K TPM.
    llm_max_completion_tokens: int = 512
    candidate_cap: int = 20
    budget_low_max: int = 500
    budget_medium_max: int = 1500
    data_path: str = "data/restaurants.parquet"


settings = Settings()
