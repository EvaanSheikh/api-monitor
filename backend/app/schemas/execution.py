from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitor_id: UUID
    scheduled_at: datetime
    completed_at: datetime | None
    status: str
    status_code: int | None
    response_time_ms: int | None
    response_size_bytes: int | None
    failure_code: str | None


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitor_id: UUID
    status: str
    is_active: bool
    opened_at: datetime
    resolved_at: datetime | None
    failure_code: str | None


class MonitorAnalyticsResponse(BaseModel):
    monitor_id: UUID
    total_executions: int
    successful_executions: int
    uptime_percentage: float
    average_response_time_ms: float | None
