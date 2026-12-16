import asyncio
import socket
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from app.execution import engine as execution_engine
from app.execution.destination import DestinationValidationError, validate_destination
from app.execution.engine import run_http_check
from app.execution.transport import PinnedAsyncTransport, PinnedNetworkBackend


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/resource",
        "https://user:secret@example.com/path",
        "http://127.0.0.1",
        "http://[::1]",
        "http://[fc00::1]",
        "http://[fd12:3456::1]",
        "http://[fe80::1]",
        "http://[::ffff:127.0.0.1]",
        "http://[::ffff:169.254.169.254]",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1",
    ],
)
def test_disallowed_destinations_are_rejected(url: str) -> None:
    with pytest.raises(DestinationValidationError):
        validate_destination(url)


def test_trailing_dot_localhost_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        assert host == "localhost"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(DestinationValidationError, match="non-public"):
        validate_destination("http://localhost./health")


@pytest.mark.parametrize(
    "numeric_url",
    [
        "http://2130706433/admin",
        "http://0x7f000001/admin",
        "http://0177.0.0.1/admin",
        "http://127.1/admin",
    ],
)
def test_alternative_numeric_ipv4_rejected_even_when_dns_resolves_to_loopback(
    monkeypatch: pytest.MonkeyPatch,
    numeric_url: str,
) -> None:
    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(DestinationValidationError, match="non-public"):
        validate_destination(numeric_url)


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


@pytest.mark.parametrize(
    "redirect_target",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://[::ffff:127.0.0.1]/admin",
    ],
)
def test_redirect_to_private_or_loopback_destination_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
    redirect_target: str,
) -> None:
    """Redirect chains attempting to hop to loopback/link-local/mapped destinations must fail."""
    attempted_hosts: list[str] = []

    class RedirectTransport(httpx.AsyncBaseTransport):
        def __init__(self, hostname: str, address: str) -> None:
            attempted_hosts.append(f"{hostname}->{address}")

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                302,
                headers={"location": redirect_target},
                request=request,
            )

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(execution_engine, "PinnedAsyncTransport", RedirectTransport)
    observation = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/start",
            method="GET",
            timeout_seconds=2,
            expected_status_code=200,
        )
    )
    assert observation.status == "FAILED"
    assert observation.failure_code == "VALIDATION_ERROR"
    assert attempted_hosts == ["93.184.216.34->93.184.216.34"]


def test_redirect_to_hostname_with_private_dns_result_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect to a different hostname resolving to a private IP must be blocked."""
    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        if host == "public.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        if host == "rebind.internal":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.25", port))]
        raise AssertionError(f"Unexpected DNS lookup: {host}")

    class RedirectTransport(httpx.AsyncBaseTransport):
        def __init__(self, hostname: str, address: str) -> None:
            self.hostname = hostname

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                302,
                headers={"location": "https://rebind.internal/secret"},
                request=request,
            )

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(execution_engine, "PinnedAsyncTransport", RedirectTransport)

    observation = asyncio.run(
        run_http_check(
            url="https://public.example/start",
            method="GET",
            timeout_seconds=2,
            expected_status_code=200,
        )
    )
    assert observation.status == "FAILED"
    assert observation.failure_code == "VALIDATION_ERROR"


def test_pinned_network_backend_connects_to_validated_ip_and_rejects_unpinned() -> None:
    """PinnedNetworkBackend must connect strictly to the prevalidated IP address."""
    captured_tcp_targets: list[tuple[str, int]] = []

    class FakeInnerBackend:
        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            captured_tcp_targets.append((host, port))
            return SimpleNamespace()

    backend = PinnedNetworkBackend({"api.example.com": "93.184.216.34"})
    backend._backend = FakeInnerBackend()

    asyncio.run(backend.connect_tcp("api.example.com", 443))
    assert captured_tcp_targets == [("93.184.216.34", 443)]

    with pytest.raises(httpcore.ConnectError, match="without destination validation"):
        asyncio.run(backend.connect_tcp("other.example.com", 443))


def test_pinned_transport_preserves_host_sni_and_prevents_dns_rebinding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if DNS changes after validate_destination() returns (DNS rebinding),
    PinnedAsyncTransport connects to the pinned validated IP while preserving Host/SNI."""
    dns_answers = ["93.184.216.34"]

    def rebinding_getaddrinfo(host: str, port: int, type: int = 0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (dns_answers[0], port))]

    monkeypatch.setattr(socket, "getaddrinfo", rebinding_getaddrinfo)
    validated = validate_destination("https://rebinding.example/health")
    assert validated.address == "93.184.216.34"

    # Simulate attacker flipping DNS to loopback between validation and connection
    dns_answers[0] = "127.0.0.1"

    observed_requests: list[tuple[str, bytes]] = []
    observed_tcp_hosts: list[str] = []

    transport = PinnedAsyncTransport(validated.hostname, validated.address)
    backend = transport._pool._network_backend

    async def fake_connect_tcp(host, port, timeout=None, local_address=None, socket_options=None):
        observed_tcp_hosts.append(host)
        return SimpleNamespace()

    backend._backend.connect_tcp = fake_connect_tcp  # type: ignore[method-assign]

    async def fake_handle_async_request(core_req: httpcore.Request) -> httpcore.Response:
        # Execute the pinned backend TCP step and inspect preserved hostname used for Host/SNI
        await backend.connect_tcp(core_req.url.host.decode("ascii"), core_req.url.port or 443)
        observed_requests.append((core_req.url.host.decode("ascii"), core_req.url.scheme))
        return httpcore.Response(200, headers=[], content=b"ok")

    transport._pool.handle_async_request = fake_handle_async_request  # type: ignore[method-assign]

    async def run_check_once():
        async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
            return await client.get("https://rebinding.example/health")

    response = asyncio.run(run_check_once())
    assert response.status_code == 200
    assert observed_tcp_hosts == ["93.184.216.34"]
    assert observed_requests == [("rebinding.example", b"https")]
