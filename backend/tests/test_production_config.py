"""Unit tests for fail-fast production startup validation."""
import pytest
from pydantic import SecretStr

from app.core.config import Settings


def _prod(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "app_env": "production",
        "database_url": SecretStr("postgresql://u:p@db.example.com/neondb?sslmode=require"),
        "jwt_secret": SecretStr("p" * 48),
        "frontend_origin": "https://twiggy-genie.vercel.app",
        "llm_provider": "gemini",
        "llm_model": "gemini-3.5-flash-lite",
        "gemini_api_key": SecretStr("test-gemini-key"),
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type, call-arg]


def test_dev_allows_demo_provider() -> None:
    s = Settings(_env_file=None, app_env="development", llm_provider="demo")  # type: ignore[call-arg]
    s.validate_production()


def test_valid_production_gemini_and_anthropic_configs() -> None:
    _prod().validate_production()
    _prod(
        llm_provider="anthropic",
        llm_model="claude-sonnet-5-6",
        gemini_api_key=None,
        llm_api_key=SecretStr("test-anthropic-key"),
    ).validate_production()


def test_production_rejects_demo_provider() -> None:
    with pytest.raises(ValueError, match="demo is not allowed"):
        _prod(llm_provider="demo").validate_production()


def test_production_requires_model_and_matching_api_key() -> None:
    with pytest.raises(ValueError, match="LLM_MODEL"):
        _prod(llm_model="").validate_production()
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        _prod(gemini_api_key=None).validate_production()
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        _prod(llm_provider="anthropic", gemini_api_key=None, llm_api_key=None).validate_production()


def test_production_rejects_localhost_origin_short_secret_and_missing_db() -> None:
    with pytest.raises(ValueError, match="FRONTEND_ORIGIN"):
        _prod(frontend_origin="http://localhost:5173").validate_production()
    with pytest.raises(ValueError, match="JWT_SECRET"):
        _prod(jwt_secret=SecretStr("short")).validate_production()
    with pytest.raises(ValueError, match="DATABASE_URL"):
        _prod(database_url=None).validate_production()
