from django.contrib import admin
from .models import Monitor, CheckResult


@admin.register(Monitor)
class MonitorAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "url",
        "check_interval",
        "is_active",
        "created_at",
    )


@admin.register(CheckResult)
class CheckResultAdmin(admin.ModelAdmin):
    list_display = (
        "monitor",
        "status_code",
        "response_time",
        "is_up",
        "checked_at",
    )