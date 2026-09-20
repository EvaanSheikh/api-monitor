from .models import Monitor, CheckResult


def get_monitor_stats(monitor_id):
    monitor = Monitor.objects.get(id=monitor_id)

    checks = CheckResult.objects.filter(
        monitor=monitor
    )

    total_checks = checks.count()

    successful_checks = checks.filter(
        is_up=True
    ).count()

    failed_checks = checks.filter(
        is_up=False
    ).count()

    avg_response_time = 0

    if total_checks > 0:
        avg_response_time = (
            sum(
                check.response_time
                for check in checks
            ) / total_checks
        )

    uptime_percentage = 0

    if total_checks > 0:
        uptime_percentage = (
            successful_checks / total_checks
        ) * 100

    return {
        "monitor": monitor.name,
        "total_checks": total_checks,
        "successful_checks": successful_checks,
        "failed_checks": failed_checks,
        "avg_response_time": round(avg_response_time, 2),
        "uptime_percentage": round(uptime_percentage, 2),
    }