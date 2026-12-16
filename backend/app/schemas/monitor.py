import ipaddress
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.schemas.auth import _normalize_clean_name
from app.schemas.execution import ExecutionResponse

HealthState = Literal[
    "UNKNOWN",
    "OPERATIONAL",
    "DEGRADED",
    "SLOW",
    "FAILING",
    "DOWN",
    "STALE",
    "PAUSED",
]


class MonitorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: HttpUrl
    method: str = Field(default="GET", pattern="^(GET|HEAD)$")
    interval_seconds: int = Field(default=300, ge=60, le=86_400)
    timeout_seconds: int = Field(default=10, ge=1, le=60)
    expected_status_code: int = Field(default=200, ge=100, le=599)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _normalize_clean_name(value, field_label="Monitor name")

    @field_validator("url")
    @classmethod
    def validate_public_url(cls, value: HttpUrl) -> HttpUrl:
        parsed = urlsplit(str(value))
        if parsed.username or parsed.password:
            raise ValueError("Monitor URL must not embed credentials")
        hostname = (parsed.hostname or "").rstrip(".").lower()
        if not hostname or hostname == "localhost" or hostname.endswith(".localhost"):
            raise ValueError("Monitor URL must target a public destination")
        try:
            literal = ipaddress.ip_address(hostname)
        except ValueError:
            return value
        if not literal.is_global:
            raise ValueError("Monitor URL must target a public address")
        return value


class MonitorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    name: str
    url: str
    method: str
    interval_seconds: int
    timeout_seconds: int
    expected_status_code: int
    is_active: bool
    next_check_at: datetime | None
    config_version: int = 1
    lifecycle_version: int = 1

    # Unified externally visible health state contract
    health_state: HealthState = "UNKNOWN"
    health_reason: str = "no_telemetry"

    # Adaptive scheduling decision information
    adaptive_state: str = "UNKNOWN"
    adaptive_reason: str = "no_telemetry"
    adaptive_interval_seconds: int
    latest_execution: ExecutionResponse | None = None