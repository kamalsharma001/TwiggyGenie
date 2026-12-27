import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
    app_env: str = "development"
    database_url: SecretStr | None = None
    frontend_origin: str = "http://localhost:5173"
    data_mode: Literal["official"] = "official"
    cities_file: Path | None = None   # defaults to config/cities.official.json
    delivery_fee_paise: int = 3000
    packaging_fee_paise: int = 1000
    tax_percent: int = 5
    travel_speed_kmh: float = 25
    confirmation_ttl_seconds: int = 300
    simulator_interval_seconds: int = 10
    enable_in_process_simulator: bool = False
    simulator_poll_seconds: int = 5
    sse_max_seconds: int = 60
    llm_provider: str = "demo"
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_base_url: str = ""          # empty: the provider's own default
    llm_max_tokens: int = 4096
    gemini_api_key: SecretStr | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com"
    llm_requests_per_minute: int = 0      # Gemini only; 0 = no pacing
    llm_max_retry_wait: float = 5         # longest single rate-limit wait inside a request
    llm_timeout: float = 30
    llm_max_retries: int = 2
    agent_max_rounds: int = 6
    agent_max_tool_calls: int = 8
    agent_max_message_chars: int = 1000
    mcp_url: str = "http://127.0.0.1:8000/mcp"
    mcp_timeout: float = 20
    local_tool_executor: bool = True
    chat_per_minute: int = 30
    login_per_minute: int = 10
    signup_per_minute: int = 10
    eval_per_minute: int = 300
    allergen_strict_mode: bool = True
    jwt_secret: SecretStr | None = None
    access_token_minutes: int = 30
    eval_token_minutes: int = 120
    eval_mode: bool = False

    def validate_production(self) -> None:
        """Fail fast on unsafe or incomplete configuration when APP_ENV=production."""
        if self.app_env.strip().lower() != "production":
            return
        problems: list[str] = []
        provider = self.llm_provider.strip().lower()
        if provider == "demo":
            problems.append("LLM_PROVIDER=demo is not allowed in production")
        elif provider not in ("gemini", "anthropic", "openai_compatible"):
            problems.append(f"Unsupported LLM_PROVIDER: {self.llm_provider!r}")
        else:
            if not self.llm_model.strip():
                problems.append("LLM_MODEL must be set for the configured production LLM_PROVIDER")
            if provider == "gemini" and not (self.gemini_api_key and self.gemini_api_key.get_secret_value().strip()):
                problems.append("GEMINI_API_KEY must be set when LLM_PROVIDER=gemini")
            if provider in ("anthropic", "openai_compatible") and not (
                self.llm_api_key and self.llm_api_key.get_secret_value().strip()
            ):
                problems.append(f"LLM_API_KEY must be set when LLM_PROVIDER={provider}")
        if self.database_url is None or not self.database_url.get_secret_value().strip():
            problems.append("DATABASE_URL must be set in production")
        secret_val = self.jwt_secret.get_secret_value() if self.jwt_secret else ""
        if len(secret_val.encode()) < 32:
            problems.append("JWT_SECRET must be at least 32 bytes in production")
        origin = self.frontend_origin.strip().lower()
        if not origin.startswith("https://") or "localhost" in origin or "127.0.0.1" in origin:
            problems.append("FRONTEND_ORIGIN must be a non-localhost https:// origin in production")
        if problems:
            raise ValueError("Invalid production configuration: " + "; ".join(problems))

    @property
    def cities(self) -> list[str]:
        return [c["name"] for c in self.places]

    @property
    def places(self) -> list[dict[str, Any]]:
        path = self.cities_file or ROOT / "config" / "cities.official.json"
        return list(json.loads(path.read_text(encoding="utf-8")))

@lru_cache
def get_settings() -> Settings:
    return Settings()
