from __future__ import annotations

import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

from app.core.config import get_settings
from app.models.monitor import Incident, Monitor

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IncidentNotificationPayload:
    """Immutable, typed DTO containing all fields required for incident email delivery."""

    incident_id: uuid.UUID
    monitor_id: uuid.UUID
    monitor_name: str
    monitor_url: str
    failure_code: str | None
    opened_at: datetime | None
    resolved_at: datetime | None = None
    workspace_id: uuid.UUID | None = None
    recipient_email: str | None = None


def smtp_transport_configured() -> bool:
    """Return True when system SMTP transport settings are populated."""
    settings = get_settings()
    return bool(
        settings.smtp_host
        and settings.smtp_username
        and settings.smtp_password
        and settings.smtp_from
    )


def notifications_configured(recipient_email: str | None = None) -> bool:
    """Verify SMTP transport availability (and optional workspace recipient)."""
    if recipient_email is not None:
        return bool(recipient_email.strip() and smtp_transport_configured())
    return smtp_transport_configured()


def send_incident_email(
    *,
    event_type: str,
    payload: IncidentNotificationPayload | None = None,
    incident: Incident | None = None,
    monitor: Monitor | None = None,
) -> bool:
    """
    Send an incident lifecycle email.

    Returns:
        True when the email was accepted by the SMTP server.
        False when notifications are not configured.

    Raises:
        smtplib.SMTPException or OSError when delivery fails.
    """
    settings = get_settings()

    if not notifications_configured():
        logger.warning(
            "Incident notification skipped because SMTP is not configured."
        )
        return False

    if payload is None:
        if incident is None or monitor is None:
            raise ValueError(
                "Either payload or both incident and monitor must be provided to send_incident_email"
            )
        payload = IncidentNotificationPayload(
            incident_id=incident.id,
            monitor_id=monitor.id,
            monitor_name=monitor.name,
            monitor_url=monitor.url,
            failure_code=incident.failure_code,
            opened_at=getattr(incident, "opened_at", None),
            resolved_at=getattr(incident, "resolved_at", None),
            workspace_id=getattr(monitor, "workspace_id", None),
            recipient_email=None,
        )

    recipient = (payload.recipient_email or "").strip()
    if not recipient or any(ch in recipient for ch in ("\r", "\n", "\x00")):
        logger.warning(
            "Incident notification skipped because workspace %s has no valid recipient.",
            payload.workspace_id,
        )
        return False

    if (
        not settings.smtp_use_tls
        and settings.app_env.lower() not in {"development", "dev", "test", "testing"}
    ):
        raise RuntimeError("SMTP TLS is required for incident delivery outside development")

    if event_type == "INCIDENT_OPENED":
        subject = f"[PulseWatch] Incident opened: {payload.monitor_name}"

        body = f"""PulseWatch Incident Alert

Monitor: {payload.monitor_name}
URL: {payload.monitor_url}

Status: OPEN
Failure: {payload.failure_code or "UNKNOWN"}
Opened at: {payload.opened_at}

The monitored endpoint has exceeded its configured failure threshold.
"""

    elif event_type == "INCIDENT_RESOLVED":
        subject = f"[PulseWatch] Incident resolved: {payload.monitor_name}"

        body = f"""PulseWatch Recovery Alert

Monitor: {payload.monitor_name}
URL: {payload.monitor_url}

Status: RESOLVED
Failure: {payload.failure_code or "UNKNOWN"}
Opened at: {payload.opened_at}
Resolved at: {payload.resolved_at}

The monitored endpoint has recovered.
"""

    else:
        logger.warning(
            "Unsupported notification event type: %s",
            event_type,
        )
        return False

    message = EmailMessage()
    message["Subject"] = subject.replace("\r", " ").replace("\n", " ")
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message.set_content(body)

    context = ssl.create_default_context()

    with smtplib.SMTP(
        settings.smtp_host,
        settings.smtp_port,
        timeout=15,
    ) as smtp:
        smtp.ehlo()

        if settings.smtp_use_tls:
            smtp.starttls(context=context)
            smtp.ehlo()

        smtp.login(
            settings.smtp_username,
            settings.smtp_password,
        )

        smtp.send_message(message)

    logger.info(
        "Incident notification sent: event=%s incident=%s monitor=%s workspace=%s",
        event_type,
        payload.incident_id,
        payload.monitor_id,
        payload.workspace_id,
    )

    return True