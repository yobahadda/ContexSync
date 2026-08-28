from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://contextsync:contextsync@postgres:5432/contextsync"

    # Any OpenAI-compatible endpoint. No vendor SDK anywhere in this codebase.
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = ""
    extraction_model: str = "anthropic/claude-sonnet-4.5"
    classifier_model: str = "openai/gpt-4o-mini"
    llm_timeout: float = 120.0
    llm_max_tokens: int = 4000

    @property
    def llm_configured(self) -> bool:
        # .env.example ships a placeholder. Treating it as a real key turns a
        # clear "you haven't set this up" into a confusing 401 mid-merge.
        return bool(self.llm_api_key) and "REPLACE_ME" not in self.llm_api_key


settings = Settings()
