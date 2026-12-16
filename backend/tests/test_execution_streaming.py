from __future__ import annotations

import asyncio
import gzip
import os
import subprocess
import sys
import time
import tracemalloc
import zlib
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from app.execution import engine as execution_engine
from app.execution.engine import (
    MAX_ENCODING_LAYERS,
    MAX_INTERMEDIATE_DECOMPRESSED_BYTES,
    MAX_RAW_RESPONSE_BYTES,
    MAX_RESPONSE_BYTES,
    STREAM_CHUNK_BYTES,
    _BoundedZlibDecoder,
    _DecodeBudget,
    _drain_decoder_pipeline,
    _finalize_decoder_pipeline,
    run_http_check,
)
from app.execution.transport import PinnedAsyncTransport

try:
    from hypothesis import assume, example, given, settings
    from hypothesis import strategies as st

    _HAS_HYPOTHESIS = True
except ModuleNotFoundError:  # App runtime venv does not bundle Hypothesis
    _HAS_HYPOTHESIS = False


class TrackingByteStream(httpx.AsyncByteStream):
    """Async stream that tracks yielded chunks, total yielded raw bytes, and closure."""

    def __init__(self, chunks: Iterable[bytes | Exception]) -> None:
        self._chunks = list(chunks)
        self.yielded_chunk_count = 0
        self.yielded_raw_bytes = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for item in self._chunks:
            if isinstance(item, Exception):
                raise item
            self.yielded_chunk_count += 1
            self.yielded_raw_bytes += len(item)
            yield item

    async def aclose(self) -> None:
        self.closed = True


def _install_streaming_transport(
    monkeypatch: pytest.MonkeyPatch,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    stream: TrackingByteStream,
) -> list[str]:
    attempted_targets: list[str] = []
    header_list = list((headers or {}).items())

    class MockStreamingTransport(httpx.AsyncBaseTransport):
        def __init__(self, hostname: str, address: str) -> None:
            attempted_targets.append(f"{hostname}->{address}")

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code=status_code,
                headers=header_list,
                stream=stream,
                request=request,
            )

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(execution_engine, "PinnedAsyncTransport", MockStreamingTransport)
    return attempted_targets


def _gzip_chunks(payload: bytes, *, chunk_size: int = 16_384) -> list[bytes]:
    compressor = gzip.zlib.compressobj(level=9, wbits=16 + gzip.zlib.MAX_WBITS)
    compressed_chunks: list[bytes] = []
    for i in range(0, len(payload), chunk_size):
        piece = compressor.compress(payload[i : i + chunk_size])
        flushed = compressor.flush(gzip.zlib.Z_SYNC_FLUSH)
        combined = piece + flushed
        if combined:
            compressed_chunks.append(combined)
    tail = compressor.flush()
    if tail:
        compressed_chunks.append(tail)
    return compressed_chunks


def test_small_response_completes_normally_and_closes_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = TrackingByteStream([b"hello ", b"pulsewatch"])
    targets = _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Length": "16"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/health",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert targets == ["93.184.216.34->93.184.216.34"]
    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 200
    assert obs.response_size_bytes == 16
    assert obs.failure_code is None
    assert stream.yielded_chunk_count == 2
    assert stream.closed is True


def test_empty_response_is_accepted_and_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = TrackingByteStream([])
    _install_streaming_transport(monkeypatch, status_code=204, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/empty",
            method="GET",
            timeout_seconds=5,
            expected_status_code=204,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 204
    assert obs.response_size_bytes == 0
    assert obs.failure_code is None
    assert stream.closed is True


def test_exact_max_response_bytes_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    chunk = b"x" * (MAX_RESPONSE_BYTES // 4)
    stream = TrackingByteStream([chunk, chunk, chunk, chunk])
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/exact",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_RESPONSE_BYTES
    assert obs.failure_code is None
    assert stream.yielded_chunk_count == 4
    assert stream.closed is True


def test_one_byte_over_limit_is_rejected_and_closes_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    half = b"a" * (MAX_RESPONSE_BYTES // 2)
    stream = TrackingByteStream([half, half, b"z"])
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/over-by-one",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert stream.closed is True


def test_oversized_first_chunk_stops_without_consuming_remaining_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_chunk = b"a" * (MAX_RESPONSE_BYTES + STREAM_CHUNK_BYTES * 2)
    unreached_chunk = b"b" * 1024
    stream = TrackingByteStream([first_chunk, unreached_chunk, unreached_chunk])
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/huge-first",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == len(first_chunk)
    assert stream.yielded_chunk_count == 1
    assert stream.closed is True


def test_oversized_later_chunk_stops_immediately_at_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk_300k = b"m" * 300_000
    chunks = [chunk_300k] * 10  # 3 MB total if fully drained; crosses 1 MB on chunk 4
    stream = TrackingByteStream(chunks)
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/later-oversize",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert stream.yielded_chunk_count == 4
    assert stream.yielded_raw_bytes == 1_200_000
    assert obs.response_size_bytes == 1_200_000
    assert stream.closed is True


def test_missing_content_length_enforces_streaming_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk_250k = b"n" * 250_000
    stream = TrackingByteStream([chunk_250k] * 8)
    _install_streaming_transport(monkeypatch, status_code=200, headers={}, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/no-cl",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert stream.yielded_chunk_count == 5
    assert stream.closed is True


def test_inaccurate_content_length_does_not_bypass_or_falsely_reject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Case 1: Small Content-Length header, actually streams > MAX_RESPONSE_BYTES
    chunk_400k = b"q" * 400_000
    oversized_stream = TrackingByteStream([chunk_400k] * 6)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Length": "128"},
        stream=oversized_stream,
    )
    obs_over = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/fake-small-cl",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_over.status == "FAILED"
    assert obs_over.failure_code == "RESPONSE_TOO_LARGE"
    assert oversized_stream.yielded_chunk_count == 3
    assert oversized_stream.closed is True

    # Case 2: Large Content-Length header, actual body is small
    small_stream = TrackingByteStream([b"actual-small-body"])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Length": str(MAX_RESPONSE_BYTES * 10)},
        stream=small_stream,
    )
    obs_small = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/fake-large-cl",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_small.status == "SUCCEEDED"
    assert obs_small.response_size_bytes == 17
    assert small_stream.closed is True


def test_compressed_response_cannot_bypass_decoded_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build compressible payload (~2.5 MB decoded) across distinct gzipped chunks so
    # raw Content-Length stays tiny while decoded bytes cross MAX_RESPONSE_BYTES mid-stream.
    plain_block = (b"PulseWatch-Telemetry-Payload-0123456789ABCDEF\n" * 6000)  # ~270 KB/block
    gz_chunks = _gzip_chunks(plain_block * 10, chunk_size=len(plain_block))
    total_compressed = sum(len(c) for c in gz_chunks)
    assert total_compressed < 100_000  # Compressed size far below MAX_RESPONSE_BYTES

    stream = TrackingByteStream(gz_chunks)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={
            "Content-Encoding": "gzip",
            "Content-Length": str(total_compressed),
        },
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/gzip-large",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert stream.yielded_chunk_count < len(gz_chunks)
    assert stream.closed is True


@pytest.mark.parametrize("encoding", ["identity", "gzip", "x-gzip", "deflate-zlib", "deflate-raw"])
def test_supported_encodings_within_limit_succeed(
    monkeypatch: pytest.MonkeyPatch,
    encoding: str,
) -> None:
    payload = b"PulseWatch-OK-" * 500  # 7,000 bytes
    if encoding == "identity":
        raw_payload = payload
        header_encoding = "identity"
    elif encoding in {"gzip", "x-gzip"}:
        raw_payload = gzip.compress(payload)
        header_encoding = encoding
    elif encoding == "deflate-zlib":
        raw_payload = zlib.compress(payload)
        header_encoding = "deflate"
    else:
        comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        raw_payload = comp.compress(payload) + comp.flush()
        header_encoding = "deflate"

    stream = TrackingByteStream([raw_payload[:100], raw_payload[100:]])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": header_encoding},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/encoded-ok",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 200
    assert obs.response_size_bytes == len(payload)
    assert obs.failure_code is None
    assert stream.closed is True


def test_adversarial_zip_bomb_bounds_per_step_decompression_allocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A small single gzip bomb must never decompress all 10 MB in one allocation."""
    comp = zlib.compressobj(level=9, wbits=zlib.MAX_WBITS | 16)
    bomb = comp.compress(b"\x00" * 10_000_000) + comp.flush()
    assert len(bomb) < 16_384  # Fits inside a single compressed network chunk

    observed_max_lengths: list[int] = []
    observed_output_sizes: list[int] = []
    real_decompressobj = zlib.decompressobj

    class SpyDecompressor:
        def __init__(self, wbits: int) -> None:
            self._inner = real_decompressobj(wbits)

        def decompress(self, data: bytes, max_length: int = 0) -> bytes:
            observed_max_lengths.append(max_length)
            out = self._inner.decompress(data, max_length=max_length)
            observed_output_sizes.append(len(out))
            return out

        def flush(self) -> bytes:
            return self._inner.flush()

        @property
        def eof(self) -> bool:
            return self._inner.eof

        @property
        def unconsumed_tail(self) -> bytes:
            return self._inner.unconsumed_tail

        @property
        def unused_data(self) -> bytes:
            return self._inner.unused_data

    monkeypatch.setattr(execution_engine.zlib, "decompressobj", SpyDecompressor)

    stream = TrackingByteStream([bomb, b"never-reached-chunk"])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip", "Content-Length": str(len(bomb))},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/zip-bomb",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert sum(observed_output_sizes) == MAX_RESPONSE_BYTES + 1
    assert all(1 <= ml <= STREAM_CHUNK_BYTES for ml in observed_max_lengths)
    assert max(observed_output_sizes) <= STREAM_CHUNK_BYTES
    assert stream.yielded_chunk_count == 1
    assert stream.closed is True


@pytest.mark.parametrize("encoding", ["br", "zstd", "custom-unknown"])
def test_unsupported_content_encoding_fails_before_reading_body(
    monkeypatch: pytest.MonkeyPatch,
    encoding: str,
) -> None:
    stream = TrackingByteStream([b"compressed-bytes-that-must-not-be-read"])
    _install_streaming_transport(
        monkeypatch,
        status_code=201,
        headers={"Content-Encoding": encoding},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/unsupported",
            method="GET",
            timeout_seconds=5,
            expected_status_code=201,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "UNSUPPORTED_CONTENT_ENCODING"
    assert obs.status_code == 201
    assert obs.response_size_bytes == 0
    assert stream.yielded_chunk_count == 0
    assert stream.closed is True


@pytest.mark.parametrize(
    ("header_encoding", "bad_chunks"),
    [
        ("gzip", [b"not-valid-gzip-stream"]),
        ("gzip", [gzip.compress(b"truncated-payload" * 100)[:20]]),
        ("deflate", [b"not-valid-deflate-stream"]),
    ],
)
def test_malformed_or_truncated_compressed_response_fails_and_closes(
    monkeypatch: pytest.MonkeyPatch,
    header_encoding: str,
    bad_chunks: list[bytes],
) -> None:
    stream = TrackingByteStream(bad_chunks)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": header_encoding},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/bad-compressed",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "HTTP_ERROR"
    assert obs.status_code == 200
    assert stream.closed is True


def test_oversized_raw_compressed_wire_stream_stops_at_raw_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Repeat empty gzip members so decoded output stays 0 bytes while raw wire bytes overflow.
    empty_gz = gzip.compress(b"")
    filler_chunk = empty_gz * 15_000  # ~300 KB of 0-byte compressed members per chunk
    stream = TrackingByteStream([filler_chunk] * 8)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/raw-bomb",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes > MAX_RAW_RESPONSE_BYTES
    assert stream.yielded_chunk_count < 8
    assert stream.closed is True


def test_server_ignoring_advertised_accept_encoding_is_enforced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_accept_encoding: list[str] = []

    class InspectingTransport(httpx.AsyncBaseTransport):
        def __init__(self, hostname: str, address: str) -> None:
            pass

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            seen_accept_encoding.append(request.headers.get("accept-encoding", ""))
            return httpx.Response(
                status_code=200,
                headers={"Content-Encoding": "br"},
                stream=TrackingByteStream([b"brotli-payload"]),
                request=request,
            )

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(execution_engine, "PinnedAsyncTransport", InspectingTransport)
    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/ignores-accept-encoding",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert seen_accept_encoding == ["gzip, deflate"]
    assert obs.status == "FAILED"
    assert obs.failure_code == "UNSUPPORTED_CONTENT_ENCODING"
    assert obs.status_code == 200


def test_head_request_with_compressed_header_and_empty_body_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = TrackingByteStream([])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip", "Content-Length": "4096"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/head-gzip",
            method="HEAD",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 200
    assert obs.response_size_bytes == 0
    assert obs.failure_code is None
    assert stream.closed is True


def test_network_interruption_mid_stream_maps_failure_and_closes_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = TrackingByteStream([b"partial-chunk", httpx.ReadError("connection reset")])
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/reset",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "HTTP_ERROR"
    assert obs.status_code is None
    assert obs.response_size_bytes == 0
    assert stream.yielded_chunk_count == 1
    assert stream.closed is True


def test_timeout_mid_stream_maps_timeout_and_closes_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = TrackingByteStream([b"partial-chunk", httpx.ReadTimeout("stream timed out")])
    _install_streaming_transport(monkeypatch, status_code=200, stream=stream)

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/slow-stream",
            method="GET",
            timeout_seconds=1,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "TIMEOUT"
    assert stream.closed is True


def test_real_pinned_transport_streams_incrementally_without_eager_buffering() -> None:
    """Verify PinnedAsyncTransport itself preserves incremental httpcore streaming."""
    yielded_parts = 0
    closed = False

    class RawCoreStream:
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal yielded_parts
            for _ in range(10):
                yielded_parts += 1
                yield b"p" * 200_000

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    transport = PinnedAsyncTransport("93.184.216.34", "93.184.216.34")

    async def fake_pool_handle(core_req: httpcore.Request) -> httpcore.Response:
        return httpcore.Response(200, headers=[], content=RawCoreStream())

    transport._pool.handle_async_request = fake_pool_handle  # type: ignore[method-assign]

    async def read_bounded_once() -> tuple[int, int, bool]:
        async with (
            httpx.AsyncClient(
                transport=transport, follow_redirects=False, trust_env=False
            ) as client,
            client.stream("GET", "https://93.184.216.34/pinned-stream") as response,
        ):
            total = 0
            async for chunk in response.aiter_bytes(chunk_size=STREAM_CHUNK_BYTES):
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    return total, yielded_parts, closed
        return total, yielded_parts, closed

    total, parts_before_return, closed_during = asyncio.run(read_bounded_once())
    assert total > MAX_RESPONSE_BYTES
    assert parts_before_return == 6  # Stopped at 6 * 200 KB = 1.2 MB out of 2.0 MB
    assert closed_during is False
    assert closed is True  # Closed by stream context exit + client.aclose()


def test_run_http_check_real_pinned_transport_streams_gzip_bomb_boundedly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify run_http_check + real PinnedAsyncTransport aborts a compressed bomb early."""
    import socket

    comp = zlib.compressobj(level=9, wbits=zlib.MAX_WBITS | 16)
    bomb = comp.compress(b"Z" * 5_000_000) + comp.flush()
    yielded = 0
    closed = False

    class FakeHttpCoreStream:
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal yielded
            for part in (bomb, b"unreachable-part"):
                yielded += 1
                yield part

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )

    async def fake_pool_handle(self, core_req: httpcore.Request) -> httpcore.Response:
        return httpcore.Response(
            200,
            headers=[(b"content-encoding", b"gzip")],
            content=FakeHttpCoreStream(),
        )

    monkeypatch.setattr(
        httpcore.AsyncConnectionPool,
        "handle_async_request",
        fake_pool_handle,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://public-stream.example/gzip-bomb",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert yielded == 1
    assert closed is True


def test_five_encoding_layers_rejected_before_body_consumption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = TrackingByteStream([b"should-not-be-read"])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": ", ".join(["gzip"] * 5)},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/five-layers",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "UNSUPPORTED_CONTENT_ENCODING"
    assert obs.status_code == 200
    assert obs.response_size_bytes == 0
    assert stream.yielded_chunk_count == 0
    assert stream.closed is True


def test_excessive_encoding_chain_rejected_without_recursion_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"p"
    for _ in range(1000):
        comp = zlib.compressobj(level=0, wbits=-zlib.MAX_WBITS)
        payload = comp.compress(payload) + comp.flush()

    stream = TrackingByteStream([payload])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": ", ".join(["deflate"] * 1000)},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/excessive-layers",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "UNSUPPORTED_CONTENT_ENCODING"
    assert obs.status_code == 200
    assert stream.yielded_chunk_count == 0
    assert stream.closed is True


def test_three_layer_gzip_amplification_aborts_and_preserves_loop_responsiveness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_gz = gzip.compress(b"")
    stage2_payload = empty_gz * 50_000  # 1 MB of empty gzip members -> 0 final bytes
    stage1_unit = gzip.compress(stage2_payload, compresslevel=9)
    stage1_payload = stage1_unit * 50  # 50 MB expanded intermediate across stages
    wire_bomb = gzip.compress(stage1_payload, compresslevel=9)  # ~370 B wire payload

    stream = TrackingByteStream([wire_bomb, b"never-reached"])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip, gzip, gzip"},
        stream=stream,
    )

    async def run_with_heartbeat() -> tuple[execution_engine.ExecutionObservation, list[float]]:
        deltas: list[float] = []
        stop = asyncio.Event()

        async def heartbeat() -> None:
            loop = asyncio.get_running_loop()
            last = loop.time()
            while not stop.is_set():
                await asyncio.sleep(0.02)
                now = loop.time()
                deltas.append(now - last)
                last = now

        hb = asyncio.create_task(heartbeat())
        try:
            obs = await run_http_check(
                url="https://93.184.216.34/three-layer-amp",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
            await asyncio.sleep(0.05)
        finally:
            stop.set()
            await hb
        return obs, deltas

    obs, deltas = asyncio.run(run_with_heartbeat())

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert stream.yielded_chunk_count == 1
    assert stream.closed is True
    assert max(deltas) < 3.0


@pytest.mark.parametrize(
    "raw_plain",
    [
        b"",
        b"hello",
        b"PulseWatch-raw-deflate-" * 1500,
    ],
    ids=["empty", "small", "multi-block"],
)
def test_raw_deflate_handles_one_byte_chunks_and_arbitrary_splits(
    monkeypatch: pytest.MonkeyPatch,
    raw_plain: bytes,
) -> None:
    comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    compressed = comp.compress(raw_plain) + comp.flush()

    for chunked in (
        [compressed],
        [compressed[:1], compressed[1:]],
        [bytes([b]) for b in compressed[:32]] + ([compressed[32:]] if len(compressed) > 32 else []),
    ):
        stream = TrackingByteStream(chunked)
        _install_streaming_transport(
            monkeypatch,
            status_code=200,
            headers={"Content-Encoding": "deflate"},
            stream=stream,
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/raw-deflate-split",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == len(raw_plain)
        assert stream.closed is True


def test_raw_deflate_starting_with_0x78_succeeds_across_one_byte_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # BFINAL=0, BTYPE=00 (0x78) stored empty block followed by BFINAL=1 stored "hello"
    raw_0x78 = b"\x78\x00\x00\xff\xff" + b"\x01\x05\x00\xfa\xffhello"
    for chunked in ([raw_0x78], [raw_0x78[:1], raw_0x78[1:]], [bytes([b]) for b in raw_0x78]):
        stream = TrackingByteStream(chunked)
        _install_streaming_transport(
            monkeypatch,
            status_code=200,
            headers={"Content-Encoding": "deflate"},
            stream=stream,
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/raw-deflate-0x78",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == 5
        assert stream.closed is True


def test_four_encoding_layers_mixed_and_identity_succeed_in_reverse_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"PulseWatch-4-layer-integrity-check-" * 80  # 2,800 bytes
    # Applied in header order: gzip -> deflate(raw) -> x-gzip -> gzip
    c1 = gzip.compress(payload)
    raw_comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    c2 = raw_comp.compress(c1) + raw_comp.flush()
    c3 = gzip.compress(c2)
    c4 = gzip.compress(c3)

    stream = TrackingByteStream([c4[:17], c4[17:95], c4[95:]])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip, identity, deflate, x-gzip, gzip"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/four-layers",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.status_code == 200
    assert obs.response_size_bytes == len(payload)
    assert obs.failure_code is None
    assert stream.closed is True


@pytest.mark.parametrize(
    ("header_value", "body_chunks", "expected_failure"),
    [
        ("gzip, deflate, br", [b"unread"], "UNSUPPORTED_CONTENT_ENCODING"),
        ("gzip deflate", [b"unread"], "UNSUPPORTED_CONTENT_ENCODING"),
        ("gzip; level=9", [b"unread"], "UNSUPPORTED_CONTENT_ENCODING"),
        (", ".join(["identity"] * 40 + ["gzip"]), [gzip.compress(b"unread")], "UNSUPPORTED_CONTENT_ENCODING"),
        ("gzip, gzip", [gzip.compress(b"not-valid-inner-gzip")], "HTTP_ERROR"),
    ],
)
def test_unsupported_or_malformed_encoding_chains_fail_and_close(
    monkeypatch: pytest.MonkeyPatch,
    header_value: str,
    body_chunks: list[bytes],
    expected_failure: str,
) -> None:
    stream = TrackingByteStream(body_chunks)
    _install_streaming_transport(
        monkeypatch,
        status_code=201,
        headers={"Content-Encoding": header_value},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/bad-chain",
            method="GET",
            timeout_seconds=5,
            expected_status_code=201,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == expected_failure
    assert obs.status_code == 201
    if expected_failure == "UNSUPPORTED_CONTENT_ENCODING":
        assert stream.yielded_chunk_count == 0
    assert stream.closed is True


def test_iterative_decoder_pipeline_handles_beyond_recursion_limit_without_overflow() -> None:
    """Direct iterative pipeline invariant: >recursionlimit stages execute in O(1) stack depth."""

    class _PassThroughDecoder(_BoundedZlibDecoder):
        def __init__(self) -> None:
            super().__init__(wbits=zlib.MAX_WBITS, allow_raw_fallback=False, is_gzip=False)

        def iter_decoded(self, data: bytes, *, step_limit):
            if data:
                yield data

        def finalize(self) -> bytes:
            return b""

    depth = sys.getrecursionlimit() + 500
    decoders = [_PassThroughDecoder() for _ in range(depth)]
    budget = _DecodeBudget()
    _drain_decoder_pipeline(decoders, 0, b"x", budget)
    _finalize_decoder_pipeline(decoders, budget)
    assert budget.decoded_total == 1
    assert budget.intermediate_total == depth - 1


def test_stacked_encoding_within_intermediate_budget_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 2-layer stacked response with ~400 KB decoded (< MAX_RESPONSE_BYTES and intermediate budget)
    plain = b"PulseWatch-Stacked-OK-0123456789\n" * 12_000  # 396,000 bytes
    wire = gzip.compress(zlib.compress(plain, level=1), compresslevel=1)
    assert len(wire) < MAX_RAW_RESPONSE_BYTES

    stream = TrackingByteStream([wire[:500], wire[500:]])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "deflate, gzip"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/stacked-ok",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "SUCCEEDED"
    assert obs.response_size_bytes == len(plain)
    assert stream.closed is True


def test_intermediate_budget_is_cumulative_across_chunks_and_stages_with_spy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build 3-layer payload ("gzip, gzip, gzip"):
    # - Stage 0 (outer) yields ~1.8 MB to stage 1 in 6 outer chunks (never exceeds on chunk 1).
    # - Stage 1 (middle) yields ~3 MB of empty gzip members to stage 2 -> 0 final bytes.
    # Neither stage nor single chunk hits the limit alone, yet cumulative intermediate crosses
    # MAX_INTERMEDIATE_DECOMPRESSED_BYTES mid-stream and stops reading further chunks.
    empty_gz = gzip.compress(b"")
    middle_block = empty_gz * 15_000  # 300 KB empty gzip members -> 0 final bytes
    stage1_unit = gzip.compress(middle_block, compresslevel=9)
    # 6 outer compressed chunks, each stage-1 piece holds 4 members -> 1.2 MB/chunk in stage 1
    per_chunk_plain = stage1_unit * 4
    outer_chunks = _gzip_chunks(per_chunk_plain * 6, chunk_size=len(per_chunk_plain))
    assert len(outer_chunks) >= 4
    outer_chunks.append(gzip.compress(b"unreachable-tail"))

    observed_max_lengths: list[int] = []
    observed_output_sizes: list[int] = []
    real_decompressobj = zlib.decompressobj

    class MultiStageSpyDecompressor:
        def __init__(self, wbits: int) -> None:
            self._inner = real_decompressobj(wbits)

        def decompress(self, data: bytes, max_length: int = 0) -> bytes:
            observed_max_lengths.append(max_length)
            out = self._inner.decompress(data, max_length=max_length)
            assert len(out) <= max_length
            observed_output_sizes.append(len(out))
            return out

        def flush(self) -> bytes:
            return self._inner.flush()

        @property
        def eof(self) -> bool:
            return self._inner.eof

        @property
        def unconsumed_tail(self) -> bytes:
            return self._inner.unconsumed_tail

        @property
        def unused_data(self) -> bytes:
            return self._inner.unused_data

    monkeypatch.setattr(execution_engine.zlib, "decompressobj", MultiStageSpyDecompressor)

    stream = TrackingByteStream(outer_chunks)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "gzip, gzip, gzip"},
        stream=stream,
    )

    obs = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/cumulative-intermediate",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )

    assert obs.status == "FAILED"
    assert obs.failure_code == "RESPONSE_TOO_LARGE"
    assert obs.status_code == 200
    assert obs.response_size_bytes == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1
    assert sum(observed_output_sizes) == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1
    assert all(1 <= ml <= STREAM_CHUNK_BYTES for ml in observed_max_lengths)
    assert max(observed_output_sizes) <= STREAM_CHUNK_BYTES
    assert stream.yielded_chunk_count < len(outer_chunks)
    assert stream.yielded_raw_bytes < sum(len(c) for c in outer_chunks)
    assert stream.closed is True


def test_wrapped_zlib_deflate_header_split_and_malformed_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"PulseWatch-zlib-wrapped-payload-" * 50
    zlib_wire = zlib.compress(payload)

    # 1) Standard wrapped deflate split byte-by-byte across its 2-byte header and body
    header_split = [zlib_wire[:1], zlib_wire[1:2], zlib_wire[2:5], zlib_wire[5:]]
    stream_ok = TrackingByteStream(header_split)
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "deflate"},
        stream=stream_ok,
    )
    obs_ok = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/zlib-split",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_ok.status == "SUCCEEDED"
    assert obs_ok.response_size_bytes == len(payload)
    assert stream_ok.closed is True

    # 2) Empty deflate stream with empty chunks interleaved -> SUCCEEDED 0 bytes
    stream_empty = TrackingByteStream([b"", b""])
    _install_streaming_transport(
        monkeypatch,
        status_code=200,
        headers={"Content-Encoding": "deflate"},
        stream=stream_empty,
    )
    obs_empty = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/deflate-empty",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_empty.status == "SUCCEEDED"
    assert obs_empty.response_size_bytes == 0
    assert stream_empty.closed is True

    # 3) Truncated 1-byte and malformed wrapped-deflate (must NOT fall back to raw deflate!)
    raw_comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    valid_raw_tail = raw_comp.compress(b"sneaky-raw-payload") + raw_comp.flush()
    malformed_cases = [
        [b"\x78"],
        [b"\x03"],
        [zlib_wire[:-4]],
        [b"\x78\x9c\xff\xff\xff\xff"],
        [b"\x78", b"\x9c", b"\xff\xff\xff\xff"],
        [b"\x78\x9c" + valid_raw_tail],
        [b"\x78", b"\x9c", valid_raw_tail],
    ]
    for bad_chunks in malformed_cases:
        stream_bad = TrackingByteStream(bad_chunks)
        _install_streaming_transport(
            monkeypatch,
            status_code=200,
            headers={"Content-Encoding": "deflate"},
            stream=stream_bad,
        )
        obs_bad = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/deflate-malformed",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs_bad.status == "FAILED"
        assert obs_bad.failure_code == "HTTP_ERROR"
        assert stream_bad.closed is True


def test_pinned_transport_rejects_invalid_stream_with_type_error() -> None:
    transport = PinnedAsyncTransport("93.184.216.34", "93.184.216.34")
    bad_request = SimpleNamespace(stream=b"not-an-async-stream")
    with pytest.raises(TypeError, match="AsyncByteStream"):
        asyncio.run(transport.handle_async_request(bad_request))  # type: ignore[arg-type]


def test_pinned_transport_validation_survives_python_o_and_accepts_valid_stream() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    script = """import asyncio
from types import SimpleNamespace
from app.execution.transport import PinnedAsyncTransport
if __debug__:
    raise RuntimeError('Expected -O optimization active')
t = PinnedAsyncTransport('93.184.216.34', '93.184.216.34')
try:
    asyncio.run(t.handle_async_request(SimpleNamespace(stream=b'bad')))
except TypeError as exc:
    if 'AsyncByteStream' not in str(exc):
        raise RuntimeError(f'Unexpected TypeError: {exc}')
else:
    raise RuntimeError('Expected TypeError under python -O')"""
    proc = subprocess.run(
        [sys.executable, "-O", "-c", script],
        cwd=str(backend_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    # Positive contract: a real httpx.Request with httpx.AsyncByteStream proceeds to _pool
    transport = PinnedAsyncTransport("93.184.216.34", "93.184.216.34")

    async def fake_pool_handle(core_req: httpcore.Request) -> httpcore.Response:
        return httpcore.Response(200, headers=[], content=b"valid-stream-ok")

    transport._pool.handle_async_request = fake_pool_handle  # type: ignore[method-assign]
    req = httpx.Request("GET", "https://93.184.216.34/valid")
    resp = asyncio.run(transport.handle_async_request(req))
    assert resp.status_code == 200
    assert asyncio.run(resp.aread()) == b"valid-stream-ok"


def _slice_wire_chunks(wire: bytes, *, chunk_size: int) -> list[bytes]:
    """Slice pre-compressed wire bytes into fixed-size transport chunks without recompressing."""
    return [wire[i : i + chunk_size] for i in range(0, len(wire), chunk_size)]


def _build_gzip_member_of_exact_wire_size(target_bytes: int, fill_seed: bytes = b"window-edge-") -> tuple[bytes, bytes]:
    """Construct an uncompressed gzip member with exact wire size for window-boundary tests."""
    # Single-block DEFLATE stored stream adds 10-byte gzip header + 5-byte stored header + 8-byte trailer.
    payload_len = target_bytes - 23
    assert payload_len >= 0
    raw = (fill_seed * ((payload_len // len(fill_seed)) + 1))[:payload_len]
    wire = gzip.compress(raw, compresslevel=0, mtime=0)
    if len(wire) != target_bytes:
        # Adjust if zlib framing differs slightly.
        payload_len += target_bytes - len(wire)
        raw = (fill_seed * ((payload_len // len(fill_seed)) + 1))[:payload_len]
        wire = gzip.compress(raw, compresslevel=0, mtime=0)
    assert len(wire) == target_bytes
    return wire, raw


def test_single_and_two_concatenated_gzip_members_chunk_equivalence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p1 = b"first-gzip-member-" * 10
    p2 = b"second-gzip-member-" * 15
    single_wire = gzip.compress(p1)
    concat_wire = gzip.compress(p1) + gzip.compress(p2)

    for chunk_size in (len(single_wire), 16, 1):
        stream = TrackingByteStream(_slice_wire_chunks(single_wire, chunk_size=chunk_size))
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/single-gzip",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == len(p1)
        assert stream.closed is True

    for chunk_size in (len(concat_wire), STREAM_CHUNK_BYTES, 1):
        stream = TrackingByteStream(_slice_wire_chunks(concat_wire, chunk_size=chunk_size))
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/two-gzip",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == len(p1) + len(p2)
        assert stream.closed is True


def test_thousands_of_concatenated_empty_gzip_members_chunk_equivalence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_member = gzip.compress(b"", compresslevel=9)
    wire = empty_member * 2_500  # 50,000 bytes, 2,500 members

    for chunk_size in (len(wire), STREAM_CHUNK_BYTES, 1):
        stream = TrackingByteStream(_slice_wire_chunks(wire, chunk_size=chunk_size))
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/many-empty-gzip",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == 0
        assert stream.closed is True


def test_f14_single_large_chunk_concatenated_empty_gzip_bounds_memory_and_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_member = gzip.compress(b"", compresslevel=9)
    wire = empty_member * 55_705  # 1,114,100 bytes <= MAX_RAW_RESPONSE_BYTES
    assert len(wire) <= MAX_RAW_RESPONSE_BYTES

    async def measure_mode(chunks: list[bytes]) -> tuple[execution_engine.ExecutionObservation, float, int]:
        stream = TrackingByteStream(chunks)
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
        )
        tracemalloc.start()
        obs = await run_http_check(
            url="https://93.184.216.34/f14-single-chunk",
            method="GET",
            timeout_seconds=10,
            expected_status_code=200,
        )
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert stream.closed is True

        # Separate uninstrumented wall-clock run to avoid tracemalloc skew.
        stream2 = TrackingByteStream(chunks)
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream2
        )
        t0 = time.perf_counter()
        obs2 = await run_http_check(
            url="https://93.184.216.34/f14-single-chunk-wall",
            method="GET",
            timeout_seconds=10,
            expected_status_code=200,
        )
        wall = time.perf_counter() - t0
        assert obs2.status == obs.status == "SUCCEEDED"
        assert obs2.response_size_bytes == obs.response_size_bytes == 0
        assert stream2.closed is True
        return obs, wall, peak_bytes

    _, single_wall, single_peak = asyncio.run(measure_mode([wire]))
    _, chunked_wall, chunked_peak = asyncio.run(
        measure_mode(_slice_wire_chunks(wire, chunk_size=STREAM_CHUNK_BYTES))
    )

    assert single_peak <= 512 * 1024
    assert chunked_peak <= 512 * 1024
    assert single_wall < 2.0
    assert chunked_wall < 2.0


@pytest.mark.parametrize(
    "member1_wire_size",
    [STREAM_CHUNK_BYTES - 1, STREAM_CHUNK_BYTES, STREAM_CHUNK_BYTES + 1],
)
def test_gzip_member_boundaries_around_processing_window(
    monkeypatch: pytest.MonkeyPatch,
    member1_wire_size: int,
) -> None:
    wire1, raw1 = _build_gzip_member_of_exact_wire_size(member1_wire_size)
    raw2 = b"post-boundary-member-payload"
    wire2 = gzip.compress(raw2)
    full_wire = wire1 + wire2
    expected_total = len(raw1) + len(raw2)

    for chunks in (
        [full_wire],
        _slice_wire_chunks(full_wire, chunk_size=STREAM_CHUNK_BYTES),
        _slice_wire_chunks(full_wire, chunk_size=1),
    ):
        stream = TrackingByteStream(chunks)
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/window-boundary",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "SUCCEEDED"
        assert obs.response_size_bytes == expected_total
        assert stream.closed is True


def test_valid_gzip_followed_by_malformed_or_truncated_trailing_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good_member = gzip.compress(b"valid-prefix-member")
    exact_win_member, _ = _build_gzip_member_of_exact_wire_size(STREAM_CHUNK_BYTES)

    for bad_wire in (
        good_member + b"corrupt-trailing-bytes",
        good_member + b"\x1f",
        exact_win_member + b"\x1f",
    ):
        for chunks in ([bad_wire], _slice_wire_chunks(bad_wire, chunk_size=STREAM_CHUNK_BYTES)):
            stream = TrackingByteStream(chunks)
            _install_streaming_transport(
                monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
            )
            obs = asyncio.run(
                run_http_check(
                    url="https://93.184.216.34/trailing-corrupt-gzip",
                    method="GET",
                    timeout_seconds=5,
                    expected_status_code=200,
                )
            )
            assert obs.status == "FAILED"
            assert obs.failure_code == "HTTP_ERROR"
            assert stream.closed is True


def test_concatenated_gzip_exact_and_over_final_decoded_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    half_exact = MAX_RESPONSE_BYTES // 2
    m1 = gzip.compress(b"A" * half_exact, compresslevel=9)
    m2 = gzip.compress(b"B" * (MAX_RESPONSE_BYTES - half_exact), compresslevel=9)
    exact_wire = m1 + m2

    stream_ok = TrackingByteStream([exact_wire])
    _install_streaming_transport(
        monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream_ok
    )
    obs_ok = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/exact-final-multi-gzip",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_ok.status == "SUCCEEDED"
    assert obs_ok.response_size_bytes == MAX_RESPONSE_BYTES
    assert stream_ok.closed is True

    over_wire = exact_wire + gzip.compress(b"X", compresslevel=9)
    unreachable_tail = gzip.compress(b"unreachable")
    stream_over = TrackingByteStream([m1, m2 + gzip.compress(b"X"), unreachable_tail])
    _install_streaming_transport(
        monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream_over
    )
    obs_over = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/over-final-multi-gzip",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_over.status == "FAILED"
    assert obs_over.failure_code == "RESPONSE_TOO_LARGE"
    assert obs_over.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert stream_over.yielded_chunk_count == 2
    assert stream_over.closed is True

    # Single-chunk over-limit multi-member stops at MAX_RESPONSE_BYTES + 1 too.
    stream_single_over = TrackingByteStream([over_wire])
    _install_streaming_transport(
        monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream_single_over
    )
    obs_single_over = asyncio.run(
        run_http_check(
            url="https://93.184.216.34/over-final-single-chunk-multi-gzip",
            method="GET",
            timeout_seconds=5,
            expected_status_code=200,
        )
    )
    assert obs_single_over.status == "FAILED"
    assert obs_single_over.failure_code == "RESPONSE_TOO_LARGE"
    assert obs_single_over.response_size_bytes == MAX_RESPONSE_BYTES + 1
    assert stream_single_over.closed is True


def test_concatenated_gzip_intermediate_budget_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_gz = gzip.compress(b"", compresslevel=9)
    unit_intermediate = empty_gz * 15_000  # 300,000 B intermediate, 0 B final
    outer_member = gzip.compress(unit_intermediate, compresslevel=9)
    num_members = (MAX_INTERMEDIATE_DECOMPRESSED_BYTES // len(unit_intermediate)) + 1
    over_outer = outer_member * num_members
    assert len(over_outer) <= MAX_RAW_RESPONSE_BYTES

    chunks = [outer_member] * num_members + [gzip.compress(b"unreachable-tail")]
    for stream_chunks in ([over_outer], chunks):
        stream = TrackingByteStream(stream_chunks)
        _install_streaming_transport(
            monkeypatch, status_code=200, headers={"Content-Encoding": "gzip, gzip"}, stream=stream
        )
        obs = asyncio.run(
            run_http_check(
                url="https://93.184.216.34/intermediate-multi-gzip-over",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        assert obs.status == "FAILED"
        assert obs.failure_code == "RESPONSE_TOO_LARGE"
        assert obs.response_size_bytes == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1
        assert stream.closed is True
    assert stream.yielded_chunk_count == num_members


def test_four_layer_incompressible_stored_vs_compressed_framing() -> None:
    raw_incompressible = os.urandom(MAX_RESPONSE_BYTES)

    stored = raw_incompressible
    for _ in range(MAX_ENCODING_LAYERS):
        stored = gzip.compress(stored, compresslevel=0)
    assert len(stored) <= MAX_RAW_RESPONSE_BYTES

    stream_ok = TrackingByteStream([stored])
    resp_ok = httpx.Response(
        200, headers={"Content-Encoding": "gzip, gzip, gzip, gzip"}, stream=stream_ok
    )
    decoded = asyncio.run(execution_engine._read_bounded_response_size(resp_ok, method="GET"))
    assert decoded == MAX_RESPONSE_BYTES
    asyncio.run(resp_ok.aclose())
    assert stream_ok.closed is True

    compressed = raw_incompressible
    for _ in range(MAX_ENCODING_LAYERS):
        compressed = gzip.compress(compressed, compresslevel=1)
    assert len(compressed) > MAX_RAW_RESPONSE_BYTES

    stream_over = TrackingByteStream([compressed])
    resp_over = httpx.Response(
        200, headers={"Content-Encoding": "gzip, gzip, gzip, gzip"}, stream=stream_over
    )
    with pytest.raises(execution_engine._ResponseTooLargeError):
        asyncio.run(execution_engine._read_bounded_response_size(resp_over, method="GET"))
    asyncio.run(resp_over.aclose())
    assert stream_over.closed is True


def test_response_stream_closed_on_async_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_member = gzip.compress(b"", compresslevel=9)
    wire = empty_member * 500
    chunk_started = asyncio.Event()
    allow_finish = asyncio.Event()

    class CancellingStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self.closed = False

        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield wire
            chunk_started.set()
            await allow_finish.wait()
            yield wire

        async def aclose(self) -> None:
            self.closed = True

    stream = CancellingStream()
    _install_streaming_transport(
        monkeypatch, status_code=200, headers={"Content-Encoding": "gzip"}, stream=stream
    )

    async def runner() -> None:
        task = asyncio.create_task(
            run_http_check(
                url="https://93.184.216.34/cancel-mid-stream",
                method="GET",
                timeout_seconds=5,
                expected_status_code=200,
            )
        )
        await chunk_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(runner())
    assert stream.closed is True


def _slice_by_cut_points(data: bytes, cuts: list[int]) -> list[bytes]:
    if not data:
        return []
    points = sorted({p % (len(data) + 1) for p in cuts})
    bounds = [0] + [pt for pt in points if 0 < pt < len(data)] + [len(data)]
    return [data[bounds[i] : bounds[i + 1]] for i in range(len(bounds) - 1)]


if _HAS_HYPOTHESIS:

    def _is_ambiguous_rfc1950_prefix(raw: bytes) -> bool:
        return (
            len(raw) >= 2
            and (raw[0] & 0x0F) == 8
            and (raw[0] >> 4) <= 7
            and ((raw[0] * 256 + raw[1]) % 31) == 0
            and (raw[1] & 0x20) == 0
        )

    @settings(max_examples=75, deadline=None)
    @given(
        payload=st.binary(min_size=0, max_size=40_000),
        cuts=st.lists(st.integers(min_value=0, max_value=100_000), min_size=0, max_size=25),
        kind=st.sampled_from(
            ["identity", "gzip", "x-gzip", "deflate-zlib", "deflate-raw", "gzip-multi"]
        ),
    )
    @example(payload=b"", cuts=[1], kind="deflate-raw")
    @example(payload=b"hello", cuts=[1, 2, 3], kind="deflate-raw")
    def test_hypothesis_streaming_chunk_boundary_equivalence(
        payload: bytes, cuts: list[int], kind: str
    ) -> None:
        if kind == "identity":
            wire = payload
            header = "identity"
        elif kind in {"gzip", "x-gzip"}:
            wire = gzip.compress(payload)
            header = kind
        elif kind == "deflate-zlib":
            wire = zlib.compress(payload)
            header = "deflate"
        elif kind == "deflate-raw":
            comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
            wire = comp.compress(payload) + comp.flush()
            assume(not _is_ambiguous_rfc1950_prefix(wire))
            header = "deflate"
        else:
            mid = len(payload) // 2
            wire = gzip.compress(payload[:mid]) + gzip.compress(payload[mid:])
            header = "gzip"

        stream = TrackingByteStream(_slice_by_cut_points(wire, cuts))
        resp = httpx.Response(200, headers={"Content-Encoding": header}, stream=stream)
        try:
            decoded_size = asyncio.run(
                execution_engine._read_bounded_response_size(resp, method="GET")
            )
        finally:
            asyncio.run(resp.aclose())
        assert decoded_size == len(payload)
        assert stream.closed is True

    @settings(max_examples=60, deadline=None)
    @given(
        payload=st.binary(min_size=0, max_size=12_000),
        layers=st.lists(
            st.sampled_from(["gzip", "x-gzip", "deflate-zlib", "deflate-raw"]),
            min_size=1,
            max_size=8,
        ),
        cuts=st.lists(st.integers(min_value=0, max_value=50_000), min_size=0, max_size=15),
    )
    def test_hypothesis_encoding_depth_boundary_and_layered_accounting(
        payload: bytes, layers: list[str], cuts: list[int]
    ) -> None:
        wire = payload
        tokens: list[str] = []
        for layer in layers:
            if layer in {"gzip", "x-gzip"}:
                wire = gzip.compress(wire)
                tokens.append(layer)
            elif layer == "deflate-zlib":
                wire = zlib.compress(wire)
                tokens.append("deflate")
            else:
                comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
                wire = comp.compress(wire) + comp.flush()
                assume(not _is_ambiguous_rfc1950_prefix(wire))
                tokens.append("deflate")

        stream = TrackingByteStream(_slice_by_cut_points(wire, cuts))
        resp = httpx.Response(
            200, headers={"Content-Encoding": ", ".join(tokens)}, stream=stream
        )
        try:
            if len(layers) > MAX_ENCODING_LAYERS:
                with pytest.raises(execution_engine._UnsupportedEncodingError):
                    asyncio.run(execution_engine._read_bounded_response_size(resp, method="GET"))
                assert stream.yielded_chunk_count == 0
            else:
                decoded = asyncio.run(
                    execution_engine._read_bounded_response_size(resp, method="GET")
                )
                assert decoded == len(payload)
        finally:
            asyncio.run(resp.aclose())
        assert stream.closed is True

    @settings(max_examples=40, deadline=None)
    @given(
        extra_over=st.integers(min_value=1, max_value=65_536),
        cuts=st.lists(st.integers(min_value=0, max_value=10_000), min_size=1, max_size=12),
    )
    def test_hypothesis_cumulative_intermediate_budget_accounting(
        extra_over: int, cuts: list[int]
    ) -> None:
        # Construct an intermediate compressible stream (zeros) wrapped in 2 layers ("deflate, gzip")
        # where intermediate bytes exceed MAX_RESPONSE_BYTES without ever exceeding MAX_RESPONSE_BYTES
        # in the final stage? No, test exact budget invariant using an intermediate empty-deflate
        # stored payload across arbitrary chunks & over-budget margins:
        unit = b"\x00\x00\x00\xff\xff"
        need = MAX_INTERMEDIATE_DECOMPRESSED_BYTES + extra_over
        n_blocks = max(1, (need - 5) // len(unit) + 1)
        empty_deflate = (unit * n_blocks) + b"\x01\x00\x00\xff\xff"
        outer = gzip.compress(empty_deflate, compresslevel=1)
        chunks = _slice_by_cut_points(outer, cuts) + [b"trailing-unreachable-chunk"]
        stream = TrackingByteStream(chunks)
        resp = httpx.Response(200, headers={"Content-Encoding": "deflate, gzip"}, stream=stream)
        try:
            with pytest.raises(execution_engine._ResponseTooLargeError) as exc_info:
                asyncio.run(execution_engine._read_bounded_response_size(resp, method="GET"))
            assert exc_info.value.size_bytes == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1
            assert stream.yielded_chunk_count < len(chunks)
        finally:
            asyncio.run(resp.aclose())
        assert stream.closed is True

    @settings(max_examples=50, deadline=None)
    @given(
        corrupt_wire=st.binary(min_size=1, max_size=4096),
        encoding=st.sampled_from(["gzip", "deflate"]),
        cuts=st.lists(st.integers(min_value=0, max_value=8192), min_size=0, max_size=10),
    )
    def test_hypothesis_arbitrary_corrupt_streams_fail_safely(
        corrupt_wire: bytes, encoding: str, cuts: list[int]
    ) -> None:
        stream = TrackingByteStream(_slice_by_cut_points(corrupt_wire, cuts))
        resp = httpx.Response(200, headers={"Content-Encoding": encoding}, stream=stream)
        allowed = (
            execution_engine._MalformedEncodingError,
            execution_engine._ResponseTooLargeError,
        )
        try:
            try:
                size = asyncio.run(
                    execution_engine._read_bounded_response_size(resp, method="GET")
                )
                assert 0 <= size <= MAX_RESPONSE_BYTES
            except allowed:
                pass
        finally:
            asyncio.run(resp.aclose())
        assert stream.closed is True
