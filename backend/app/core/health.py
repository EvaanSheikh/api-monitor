from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.monitor import Execution, ExecutionAttempt, Monitor, OutboxEvent
from app.workers.celery_app import celery_app

_WORKER_CACHE_TTL_SECONDS = 5.0
_worker_cache_lock = threading.Lock()
_worker_cache_expires_at: float = 0.0
_worker_cache_value: tuple[str, int] = ("unavailable", 0)


def reset_health_cache() -> None:
    """Clear cached Celery worker probe state (intended for deterministic testing)."""
    global _worker_cache_expires_at, _worker_cache_value
    with _worker_cache_lock:
        _worker_cache_expires_at = 0.0
        _worker_cache_value = ("unavailable", 0)


def _probe_redis(redis_url: str, timeout_seconds: float = 0.75) -> str:
    """Check Redis broker connectivity without exposing credentials or host strings."""
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=timeout_seconds,
            socket_timeout=timeout_seconds,
        )
        try:
            return "connected" if client.ping() else "unavailable"
        finally:
            client.close()
    except Exception:  # noqa: BLE001
        return "unavailable"


def _probe_celery_workers(timeout_seconds: float = 0.75) -> tuple[str, int]:
    """Ping active Celery workers via broker; never raise on broker outage."""
    try:
        responses = celery_app.control.ping(timeout=timeout_seconds) or []
        worker_count = len(responses)
        return ("online" if worker_count > 0 else "offline", worker_count)
    except Exception:  # noqa: BLE001
        return ("unavailable", 0)


def _probe_celery_workers_cached(timeout_seconds: float = 0.75) -> tuple[str, int]:
    """Return short-TTL cached Celery worker probe to avoid broadcast floods on public health."""
    global _worker_cache_expires_at, _worker_cache_value
    now = time.monotonic()
    with _worker_cache_lock:
        if now < _worker_cache_expires_at:
            return _worker_cache_value
    result = _probe_celery_workers(timeout_seconds=timeout_seconds)
    with _worker_cache_lock:
        _worker_cache_value = result
        _worker_cache_expires_at = time.monotonic() + _WORKER_CACHE_TTL_SECONDS
    return result


def collect_public_health(db: Session | None) -> dict[str, Any]:
    """Lightweight public readiness & dependency check without internal telemetry disclosure."""
    settings = get_settings()
    db_status = "unavailable"
    if db is not None:
        try:
            db.execute(select(1))
            db_status = "connected"
        except Exception:  # noqa: BLE001
            db_status = "unavailable"

    redis_status = _probe_redis(settings.redis_url)
    if redis_status == "connected":
        worker_status, _ = _probe_celery_workers_cached()
    else:
        worker_status = "unavailable"

    if db_status != "connected":
        overall_status = "unhealthy"
        pipeline_status = "unavailable"
    elif redis_status != "connected" or worker_status != "online":
        overall_status = "degraded"
        pipeline_status = "degraded"
    else:
        overall_status = "healthy"
        pipeline_status = "operational"

    return {
        "status": overall_status,
        "api": "alive",
        "ready": db_status == "connected" and redis_status == "connected",
        "dependencies": {
            "postgresql": db_status,
            "redis": redis_status,
            "celery_workers": worker_status,
        },
        "pipeline_status": pipeline_status,
    }


def collect_operational_health(db: Session | None) -> dict[str, Any]:
    """Evaluate process, PostgreSQL, Redis, worker, scheduler, and outbox health.

    Sanitized for public health endpoints: never exposes URLs, credentials, or stack traces.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=300)
    scheduler_overdue_cutoff = now - timedelta(seconds=120)
    outbox_backlog_cutoff = now - timedelta(seconds=120)

    db_status = "unavailable"
    pipeline_metrics: dict[str, Any] = {
        "outbox_pending_count": None,
        "oldest_pending_outbox_age_seconds": None,
        "outbox_failed_count": None,
        "stale_queued_executions": None,
        "stale_running_executions": None,
        "failed_executions_recent": None,
        "overdue_active_monitors": None,
        "last_scheduler_activity_at": None,
        "last_successful_probe_at": None,
    }

    if db is not None:
        try:
            db.execute(select(1))
            db_status = "connected"

            pending_count, oldest_pending_at = db.execute(
                select(
                    func.count(OutboxEvent.id),
                    func.min(OutboxEvent.created_at),
                ).where(OutboxEvent.status == "PENDING")
            ).one()

            failed_outbox_count = int(
                db.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.status == "FAILED"
                    )
                )
                or 0
            )

            stale_queued = int(
                db.scalar(
                    select(func.count(Execution.id)).where(
                        Execution.status.in_(["QUEUED", "PENDING"]),
                        Execution.scheduled_at <= stale_cutoff,
                    )
                )
                or 0
            )

            stale_running = int(
                db.scalar(
                    select(func.count(Execution.id))
                    .join(
                        ExecutionAttempt,
                        ExecutionAttempt.execution_id == Execution.id,
                    )
                    .where(
                        Execution.status == "RUNNING",
                        ExecutionAttempt.status == "RUNNING",
                        ExecutionAttempt.attempt_number == 1,
                        ExecutionAttempt.started_at <= stale_cutoff,
                    )
                )
                or 0
            )

            recent_failed_executions = int(
                db.scalar(
                    select(func.count(Execution.id)).where(
                        Execution.status == "FAILED",
                        Execution.completed_at >= now - timedelta(hours=1),
                    )
                )
                or 0
            )

            overdue_active_monitors = int(
                db.scalar(
                    select(func.count(Monitor.id)).where(
                        Monitor.is_active.is_(True),
                        Monitor.next_check_at.is_not(None),
                        Monitor.next_check_at <= scheduler_overdue_cutoff,
                    )
                )
                or 0
            )

            last_scheduled_at = db.scalar(select(func.max(Execution.scheduled_at)))
            last_success_at = db.scalar(
                select(func.max(Execution.completed_at)).where(
                    Execution.status == "SUCCEEDED"
                )
            )

            oldest_age_seconds: int | None = None
            if oldest_pending_at is not None:
                oldest_age_seconds = max(
                    0, int((now - oldest_pending_at).total_seconds())
                )

            pipeline_metrics = {
                "outbox_pending_count": int(pending_count or 0),
                "oldest_pending_outbox_age_seconds": oldest_age_seconds,
                "outbox_failed_count": failed_outbox_count,
                "stale_queued_executions": stale_queued,
                "stale_running_executions": stale_running,
                "failed_executions_recent": recent_failed_executions,
                "overdue_active_monitors": overdue_active_monitors,
                "last_scheduler_activity_at": (
                    last_scheduled_at.isoformat() if last_scheduled_at else None
                ),
                "last_successful_probe_at": (
                    last_success_at.isoformat() if last_success_at else None
                ),
            }
        except Exception:  # noqa: BLE001
            db_status = "unavailable"

    redis_status = _probe_redis(settings.redis_url)
    if redis_status == "connected":
        worker_status, workers_online = _probe_celery_workers()
    else:
        worker_status, workers_online = ("unavailable", 0)

    if redis_status != "connected":
        beat_status = "unavailable"
    elif (pipeline_metrics["overdue_active_monitors"] or 0) > 0:
        beat_status = "stale"
    elif pipeline_metrics["last_scheduler_activity_at"] is not None:
        beat_status = "active"
    else:
        beat_status = "idle"

    backlog_breached = (
        oldest_pending_at is not None and oldest_pending_at <= outbox_backlog_cutoff
        if db_status == "connected" and oldest_pending_at is not None
        else False
    )

    pipeline_degraded = (
        db_status != "connected"
        or redis_status != "connected"
        or workers_online == 0
        or (pipeline_metrics["stale_queued_executions"] or 0) > 0
        or (pipeline_metrics["stale_running_executions"] or 0) > 0
        or (pipeline_metrics["overdue_active_monitors"] or 0) > 0
        or backlog_breached
    )

    if db_status != "connected":
        overall_status = "unhealthy"
        pipeline_status = "unavailable"
    elif pipeline_degraded:
        overall_status = "degraded"
        pipeline_status = "degraded"
    else:
        overall_status = "healthy"
        pipeline_status = "operational"

    return {
        "status": overall_status,
        "environment": settings.app_env,
        "api": "alive",
        "ready": db_status == "connected" and redis_status == "connected",
        "dependencies": {
            "postgresql": db_status,
            "redis": redis_status,
        },
        "pipeline": {
            "status": pipeline_status,
            "celery_workers": worker_status,
            "workers_online": workers_online,
            "scheduler_beat": beat_status,
            **pipeline_metrics,
        },
    }
