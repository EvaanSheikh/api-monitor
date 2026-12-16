from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "API Monitor"
    app_env: str = "development"

    database_url: str = (
        "postgresql+psycopg://api_monitor:api_monitor@localhost:5432/api_monitor"
    )
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "development-only-change-me"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    allowed_hosts: str = "*"
    trust_proxy_headers: bool = False
    trusted_proxy_ips: str = ""
    cookie_samesite: str = "lax"

    # Authentication abuse protection & concurrency bounds.
    auth_rate_window_seconds: int = 60
    auth_login_rate_limit: int = 20
    auth_account_rate_limit: int = 10
    auth_register_rate_limit: int = 5
    auth_max_concurrent_hashes: int = 8

    # Incident notification settings (system SMTP transport).
    notification_email: str = ""

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
