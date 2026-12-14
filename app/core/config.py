from decimal import Decimal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "PulseGuard API"
    APP_ENV: str = "development"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = "postgresql+asyncpg://pulseguard:pulseguard@localhost:5433/pulseguard"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30

    REDIS_URL: str = "redis://localhost:6379/0"

    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"

    # Security & JWT
    JWT_SECRET_KEY: str = "dev-secret-key-change-me-in-production-32chars"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Sandbox defaults
    SANDBOX_INITIAL_BALANCE: Decimal = Decimal("100000.00")
    SANDBOX_CURRENCY: str = "KZT"

    # Kafka topics & consumer
    KAFKA_TOPIC_PAYMENTS_CREATED: str = "payments.created"
    KAFKA_TOPIC_PAYMENTS_FLAGGED: str = "payments.flagged"
    KAFKA_TOPIC_PAYMENTS_CONFIRMED: str = "payments.confirmed"
    KAFKA_TOPIC_PAYMENTS_DLQ: str = "payments.dlq"
    KAFKA_ANTIFRAUD_GROUP_ID: str = "pulseguard-antifraud"

    # Outbox publisher
    OUTBOX_BATCH_SIZE: int = 50
    OUTBOX_MAX_RETRIES: int = 5
    OUTBOX_POLL_INTERVAL_SECONDS: float = 0.5

    # Antifraud & Challenge
    ANTIFRAUD_RISK_THRESHOLD: int = 50
    ANTIFRAUD_VELOCITY_WINDOW_SECONDS: int = 60
    ANTIFRAUD_VELOCITY_MAX_TX: int = 3
    ANTIFRAUD_LARGE_AMOUNT_THRESHOLD: Decimal = Decimal("50000.00")
    CHALLENGE_TTL_SECONDS: int = 120

    # AI Verdict (LLM + fallback)
    LLM_API_KEY: str | None = None
    LLM_API_URL: str = "https://api.openai.com/v1/chat/completions"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_TIMEOUT_SECONDS: float = 5.0
    LLM_MAX_TOKENS: int = 300


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
