"""HTTPX transport that connects to a prevalidated IP while preserving TLS SNI."""
from __future__ import annotations

from collections.abc import Iterable

import httpcore
import httpx
from httpx._config import create_ssl_context
from httpx._transports.default import AsyncResponseStream, map_httpcore_exceptions

from app.execution.destination import canonicalize_hostname


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, pinned_hosts: dict[str, str]) -> None:
        self._pinned_hosts = {
            canonicalize_hostname(host): address for host, address in pinned_hosts.items()
        }
        self._backend = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        address = self._pinned_hosts.get(canonicalize_hostname(host))
        if address is None:
            raise httpcore.ConnectError("Connection attempted without destination validation")
        return await self._backend.connect_tcp(
            address, port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("Unix sockets are not allowed for monitor execution")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class PinnedAsyncTransport(httpx.AsyncBaseTransport):
    """A minimal HTTPX transport using a pinned async network backend.

    httpcore uses the original hostname for TLS SNI/certificate verification,
    while `PinnedNetworkBackend` substitutes only the TCP destination address.
    """
    def __init__(self, hostname: str, address: str) -> None:
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=create_ssl_context(verify=True, cert=None, trust_env=False),
            max_connections=1,
            max_keepalive_connections=0,
            http1=True,
            http2=False,
            retries=0,
            network_backend=PinnedNetworkBackend({hostname: address}),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not isinstance(request.stream, httpx.AsyncByteStream):
            raise TypeError(
                "PinnedAsyncTransport requires an httpx.AsyncByteStream request stream"
            )
        canonical_host = canonicalize_hostname(request.url.raw_host.decode("ascii")).encode("ascii")
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=canonical_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        with map_httpcore_exceptions():
            core_response = await self._pool.handle_async_request(core_request)
        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            stream=AsyncResponseStream(core_response.stream),
            extensions=core_response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()
