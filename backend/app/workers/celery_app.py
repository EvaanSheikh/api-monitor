
from celery import Celery

from app.core.config import get_settings

celery_app = Celery(
    "api_monitor",
    broker=get_settings().redis_url,
    include=[
        "app.scheduler.tasks",
        "app.workers.tasks",
    ],
)

celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_serializer="json",
    accept_content=["json"],
    result_backend=None,
    beat_schedule={
        "scheduler-tick": {
            "task": "api_monitor.scheduler_tick",
            "schedule": 10.0,
        },
        "recover-stale-executions": {
            "task": "api_monitor.recover_stale_executions",
            "schedule": 60.0,
        },
        "recover-stale-outbox-events": {
            "task": "api_monitor.recover_stale_outbox_events",
            "schedule": 60.0,
        },
        "train-anomaly-models": {
            "task": "api_monitor.train_anomaly_models",
            "schedule": 300.0,
        },
    },
)
