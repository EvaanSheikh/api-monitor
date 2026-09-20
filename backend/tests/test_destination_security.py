import asyncio
import socket

import pytest

from app.execution.destination import DestinationValidationError, validate_destination
from app.execution.engine import run_http_check


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/resource",
        "http://127.0.0.1",
        "http://[::1]",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1",
    ],
)
def test_disallowed_destinations_are_rejected(url: str) -> None:
    with pytest.raises(DestinationValidationError):
        validate_destination(url)


def test_dns_result_with_any_private_address_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(DestinationValidationError):
        validate_destination("https://monitor.example")


def test_invalid_destination_becomes_safe_execution_failure() -> None:
    observation = asyncio.run(
        run_http_check(
            url="http://127.0.0.1", method="GET", timeout_seconds=1, expected_status_code=200
        )
    )
    assert observation.status == "FAILED"
    assert observation.failure_code == "VALIDATION_ERROR"
