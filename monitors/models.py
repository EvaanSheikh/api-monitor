from django.db import models
from django.contrib.auth.models import User


class Monitor(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE
    )

    name = models.CharField(max_length=100)

    url = models.URLField()

    check_interval = models.IntegerField(default=5)

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class CheckResult(models.Model):
    monitor = models.ForeignKey(
        Monitor,
        on_delete=models.CASCADE,
        related_name="checks"
    )

    status_code = models.IntegerField()

    response_time = models.FloatField()

    is_up = models.BooleanField()

    checked_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.monitor.name} - {self.status_code}"