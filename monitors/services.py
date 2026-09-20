import time
import requests

from .models import Monitor, CheckResult


def run_check(monitor_id):
    monitor = Monitor.objects.get(id=monitor_id)

    try:
        start_time = time.time()

        response = requests.get(
            monitor.url,
            timeout=10
        )

        response_time = (
            time.time() - start_time
        ) * 1000

        CheckResult.objects.create(
            monitor=monitor,
            status_code=response.status_code,
            response_time=response_time,
            is_up=response.status_code < 400
        )

        return True

    except Exception:
        CheckResult.objects.create(
            monitor=monitor,
            status_code=0,
            response_time=0,
            is_up=False
        )

        return False