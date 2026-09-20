from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.execution.destination import DestinationValidationError, validate_destination
from app.execution.transport import PinnedAsyncTransport

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 1_048_576


@dataclass(frozen=True)
class ExecutionObservation:
    status: str
    status_code: int | None
    response_time_ms: int | None
    response_size_bytes: int
    failure_code: str | None


async def run_http_check(
    *, url: str, method: str, timeout_seconds: int, expected_status_code: int
) -> ExecutionObservation:
    """Execute an HTTP check through the authoritative destination boundary."""
    start = time.perf_counter()
    current_url = url
    try:
        for _ in range(MAX_REDIRECTS + 1):
            destination = validate_destination(current_url)
            timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5.0))
            transport = PinnedAsyncTransport(destination.hostname, destination.address)
            async with httpx.AsyncClient(
                transport=transport, follow_redirects=False, timeout=timeout, trust_env=False
            ) as client:
                response = await client.request(method, current_url)
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        await response.aclose()
                        return _failure("RESPONSE_TOO_LARGE", start, size)

                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return _failure("HTTP_ERROR", start, size, response.status_code)
                    current_url = urljoin(current_url, location)
                    continue
                elapsed_ms = round((time.perf_counter() - start) * 1000)
                if response.status_code != expected_status_code:
                    return ExecutionObservation(
                        "FAILED", response.status_code, elapsed_ms, size, "ASSERTION_FAILURE"
                    )
                return ExecutionObservation("SUCCEEDED", response.status_code, elapsed_ms, size, None)
        return _failure("TOO_MANY_REDIRECTS", start, 0)
    except DestinationValidationError:
        return _failure("VALIDATION_ERROR", start, 0)
    except httpx.ConnectTimeout:
        return _failure("TIMEOUT", start, 0)
    except httpx.TimeoutException:
        return _failure("TIMEOUT", start, 0)
    except httpx.ConnectError:
        return _failure("CONNECTION_ERROR", start, 0)
    except httpx.HTTPError:
        return _failure("HTTP_ERROR", start, 0)


def _failure(
    failure_code: str, start: float, response_size_bytes: int, status_code: int | None = None
) -> ExecutionObservation:
    return ExecutionObservation(
        status="FAILED",
        status_code=status_code,
        response_time_ms=round((time.perf_counter() - start) * 1000),
        response_size_bytes=response_size_bytes,
        failure_code=failure_code,
    )
