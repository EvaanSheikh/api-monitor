from __future__ import annotations

import asyncio
import time
import zlib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.execution.destination import DestinationValidationError, validate_destination
from app.execution.transport import PinnedAsyncTransport

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 1_048_576
STREAM_CHUNK_BYTES = 16_384
MAX_RAW_RESPONSE_BYTES = MAX_RESPONSE_BYTES + 65_536
MAX_ENCODING_LAYERS = 4
MAX_ENCODING_TOKENS = 32
# Cumulative intermediate output budget across all non-final decoding stages combined.
# Up to (MAX_ENCODING_LAYERS - 1) non-final stages exist; amortizing one
# MAX_RAW_RESPONSE_BYTES envelope (MAX_RESPONSE_BYTES + 4 * STREAM_CHUNK_BYTES) per
# non-final stage preserves valid incompressible 4-layer payloads within MAX_RESPONSE_BYTES
# while capping stacked empty-member/sync-flush CPU and memory amplification.
MAX_INTERMEDIATE_DECOMPRESSED_BYTES = MAX_RAW_RESPONSE_BYTES * (MAX_ENCODING_LAYERS - 1)
_ZLIB_HEADER_BYTES = 2
_SUPPORTED_GZIP_ENCODINGS = frozenset({"gzip", "x-gzip"})


class _ResponseTooLargeError(Exception):
    def __init__(self, size_bytes: int) -> None:
        super().__init__("Response exceeded configured size limit")
        self.size_bytes = size_bytes


class _UnsupportedEncodingError(Exception):
    def __init__(self, encoding: str) -> None:
        super().__init__(f"Unsupported content encoding: {encoding}")
        self.encoding = encoding


class _MalformedEncodingError(Exception):
    """Raised when compressed response data is corrupted or truncated."""


class _ExecutionTimeoutError(Exception):
    """Raised when cumulative wall-clock deadline is exceeded during streaming."""


class _BoundedZlibDecoder:
    """Incremental zlib/gzip decoder enforcing strict per-step decoded byte limits."""

    def __init__(self, *, wbits: int, allow_raw_fallback: bool, is_gzip: bool) -> None:
        self._wbits = wbits
        self._allow_raw_fallback = allow_raw_fallback
        self._is_gzip = is_gzip
        self._decompressor = zlib.decompressobj(wbits)
        self._probe_buf = bytearray()
        self._saw_data = False

    def _resolve_deflate_header(
        self,
        data: bytes,
        *,
        step_limit: Callable[[], int],
    ) -> tuple[bytes, bytes | None, bool]:
        """Buffer initial bytes until wrapped-vs-raw deflate probing is deterministic."""
        self._probe_buf.extend(data)
        if len(self._probe_buf) < _ZLIB_HEADER_BYTES:
            return b"", None, False

        pending = bytes(self._probe_buf)
        self._probe_buf.clear()
        self._allow_raw_fallback = False

        header_probe = pending[:_ZLIB_HEADER_BYTES]
        tail = pending[_ZLIB_HEADER_BYTES:]
        limit = max(1, min(STREAM_CHUNK_BYTES, step_limit()))
        try:
            out = self._decompressor.decompress(header_probe, max_length=limit)
        except zlib.error:
            self._wbits = -zlib.MAX_WBITS
            self._decompressor = zlib.decompressobj(self._wbits)
            return pending, None, False

        if self._decompressor.eof:
            if self._decompressor.unused_data or tail:
                raise _MalformedEncodingError("Unexpected trailing bytes after compressed stream")
            return b"", (out or None), True

        return self._decompressor.unconsumed_tail + tail, (out or None), False

    def iter_decoded(
        self,
        data: bytes,
        *,
        step_limit: Callable[[], int],
    ) -> Iterator[bytes]:
        if not data:
            return
        self._saw_data = True
        if self._allow_raw_fallback:
            pending, immediate_out, finished = self._resolve_deflate_header(
                data, step_limit=step_limit
            )
            if immediate_out:
                yield immediate_out
            if finished:
                return
        else:
            pending = data

        for start in range(0, len(pending), STREAM_CHUNK_BYTES):
            # Bound pending input per decompress step so trailing unused_data /
            # unconsumed_tail slices remain O(STREAM_CHUNK_BYTES) rather than O(N^2).
            window = pending[start : start + STREAM_CHUNK_BYTES]
            while window:
                if self._decompressor.eof:
                    if self._is_gzip:
                        self._decompressor = zlib.decompressobj(self._wbits)
                    else:
                        raise _MalformedEncodingError(
                            "Unexpected trailing bytes after compressed stream"
                        )

                limit = max(1, min(STREAM_CHUNK_BYTES, step_limit()))
                try:
                    out = self._decompressor.decompress(window, max_length=limit)
                except zlib.error as exc:
                    raise _MalformedEncodingError(str(exc)) from exc

                if out:
                    yield out

                if self._decompressor.eof:
                    trailing = self._decompressor.unused_data
                    if self._is_gzip and trailing:
                        window = trailing
                        self._decompressor = zlib.decompressobj(self._wbits)
                        continue
                    if trailing:
                        raise _MalformedEncodingError(
                            "Unexpected trailing bytes after compressed stream"
                        )
                    break

                if self._decompressor.unconsumed_tail:
                    window = self._decompressor.unconsumed_tail
                else:
                    break

    def finalize(self) -> bytes:
        if not self._saw_data:
            return b""
        if self._probe_buf or not self._decompressor.eof:
            raise _MalformedEncodingError("Truncated compressed response stream")
        try:
            return self._decompressor.flush()
        except zlib.error as exc:
            raise _MalformedEncodingError(str(exc)) from exc


def _build_content_decoders(headers: httpx.Headers) -> list[_BoundedZlibDecoder]:
    """Validate Content-Encoding values and construct reverse-ordered bounded decoders."""
    decoders: list[_BoundedZlibDecoder] = []
    values = headers.get_list("content-encoding", split_commas=True)
    token_count = 0
    for raw_value in values:
        encoding = raw_value.strip().lower()
        if not encoding:
            continue
        token_count += 1
        if token_count > MAX_ENCODING_TOKENS:
            raise _UnsupportedEncodingError("too-many-content-encodings")
        if encoding == "identity":
            continue
        if encoding in _SUPPORTED_GZIP_ENCODINGS:
            decoder = _BoundedZlibDecoder(
                wbits=zlib.MAX_WBITS | 16,
                allow_raw_fallback=False,
                is_gzip=True,
            )
        elif encoding == "deflate":
            decoder = _BoundedZlibDecoder(
                wbits=zlib.MAX_WBITS,
                allow_raw_fallback=True,
                is_gzip=False,
            )
        else:
            raise _UnsupportedEncodingError(encoding)
        decoders.append(decoder)
        if len(decoders) > MAX_ENCODING_LAYERS:
            raise _UnsupportedEncodingError("too-many-content-encodings")
    decoders.reverse()
    return decoders


@dataclass
class _DecodeBudget:
    decoded_total: int = 0
    intermediate_total: int = 0


def _step_limit_for_stage(*, is_final: bool, budget: _DecodeBudget) -> int:
    if is_final:
        return min(STREAM_CHUNK_BYTES, max(1, MAX_RESPONSE_BYTES - budget.decoded_total + 1))
    return min(
        STREAM_CHUNK_BYTES,
        max(1, MAX_INTERMEDIATE_DECOMPRESSED_BYTES - budget.intermediate_total + 1),
    )


def _drain_decoder_pipeline(
    decoders: Sequence[_BoundedZlibDecoder],
    start_stage_idx: int,
    initial_chunk: bytes,
    budget: _DecodeBudget,
) -> None:
    """Iteratively propagate chunks through bounded decoder stages without recursion."""
    if start_stage_idx == len(decoders):
        budget.decoded_total += len(initial_chunk)
        if budget.decoded_total > MAX_RESPONSE_BYTES:
            raise _ResponseTooLargeError(budget.decoded_total)
        return

    def open_stage(stage_idx: int, chunk: bytes) -> tuple[int, Iterator[bytes]]:
        is_final = stage_idx == len(decoders) - 1
        iterator = decoders[stage_idx].iter_decoded(
            chunk,
            step_limit=lambda is_final=is_final: _step_limit_for_stage(
                is_final=is_final, budget=budget
            ),
        )
        return stage_idx, iterator

    stack: list[tuple[int, Iterator[bytes]]] = [open_stage(start_stage_idx, initial_chunk)]
    while stack:
        stage_idx, iterator = stack[-1]
        out_chunk = next(iterator, None)
        if out_chunk is None:
            stack.pop()
            continue

        next_stage_idx = stage_idx + 1
        if next_stage_idx == len(decoders):
            budget.decoded_total += len(out_chunk)
            if budget.decoded_total > MAX_RESPONSE_BYTES:
                raise _ResponseTooLargeError(budget.decoded_total)
        else:
            budget.intermediate_total += len(out_chunk)
            if budget.intermediate_total > MAX_INTERMEDIATE_DECOMPRESSED_BYTES:
                raise _ResponseTooLargeError(max(budget.decoded_total, budget.intermediate_total))
            stack.append(open_stage(next_stage_idx, out_chunk))


def _finalize_decoder_pipeline(
    decoders: Sequence[_BoundedZlibDecoder],
    budget: _DecodeBudget,
) -> None:
    for stage_idx, decoder in enumerate(decoders):
        flushed = decoder.finalize()
        if flushed:
            next_stage_idx = stage_idx + 1
            if next_stage_idx < len(decoders):
                budget.intermediate_total += len(flushed)
                if budget.intermediate_total > MAX_INTERMEDIATE_DECOMPRESSED_BYTES:
                    raise _ResponseTooLargeError(
                        max(budget.decoded_total, budget.intermediate_total)
                    )
            _drain_decoder_pipeline(decoders, next_stage_idx, flushed, budget)


async def _read_bounded_response_size(
    response: httpx.Response,
    *,
    method: str,
    deadline: float | None = None,
) -> int:
    """Consume raw response bytes incrementally and enforce strict size/decoding/time bounds."""
    has_prebuffered_content = hasattr(response, "_content")
    decoders = [] if method.upper() == "HEAD" else _build_content_decoders(response.headers)

    if has_prebuffered_content:
        # Mock httpx.Response(content=...) or empty redirect objects already populate _content.
        content = response._content
        if len(content) > MAX_RESPONSE_BYTES:
            raise _ResponseTooLargeError(MAX_RESPONSE_BYTES + 1)
        return len(content)

    raw_total = 0
    budget = _DecodeBudget()
    raw_limit = MAX_RAW_RESPONSE_BYTES if decoders else MAX_RESPONSE_BYTES
    raw_iter = response.aiter_raw().__aiter__()
    while True:
        if deadline is not None:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise _ExecutionTimeoutError()
            try:
                raw_chunk = await asyncio.wait_for(raw_iter.__anext__(), timeout=remaining)
            except TimeoutError as exc:
                raise _ExecutionTimeoutError() from exc
            except StopAsyncIteration:
                break
        else:
            try:
                raw_chunk = await raw_iter.__anext__()
            except StopAsyncIteration:
                break

        raw_total += len(raw_chunk)
        if raw_total > raw_limit:
            raise _ResponseTooLargeError(max(budget.decoded_total, raw_total))
        _drain_decoder_pipeline(decoders, 0, raw_chunk, budget)

    if deadline is not None and time.perf_counter() > deadline:
        raise _ExecutionTimeoutError()
    _finalize_decoder_pipeline(decoders, budget)
    return budget.decoded_total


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
    deadline = start + max(0.001, float(timeout_seconds))
    current_url = url
    try:
        for _ in range(MAX_REDIRECTS + 1):
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return _failure("TIMEOUT", start, 0)
            try:
                destination = await asyncio.wait_for(
                    asyncio.to_thread(validate_destination, current_url),
                    timeout=remaining,
                )
            except TimeoutError:
                return _failure("TIMEOUT", start, 0)

            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return _failure("TIMEOUT", start, 0)
            timeout = httpx.Timeout(remaining, connect=min(remaining, 5.0))
            transport = PinnedAsyncTransport(destination.hostname, destination.address)
            async with (
                httpx.AsyncClient(
                    transport=transport, follow_redirects=False, timeout=timeout, trust_env=False
                ) as client,
                client.stream(method, current_url) as response,
            ):
                try:
                    size = await _read_bounded_response_size(
                        response, method=method, deadline=deadline
                    )
                except _ExecutionTimeoutError:
                    return _failure("TIMEOUT", start, 0)
                except _ResponseTooLargeError as exc:
                    return _failure(
                        "RESPONSE_TOO_LARGE",
                        start,
                        exc.size_bytes,
                        response.status_code,
                    )
                except _UnsupportedEncodingError:
                    return _failure(
                        "UNSUPPORTED_CONTENT_ENCODING",
                        start,
                        0,
                        response.status_code,
                    )
                except _MalformedEncodingError:
                    return _failure("HTTP_ERROR", start, 0, response.status_code)

                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return _failure("HTTP_ERROR", start, size, response.status_code)
                    current_url = urljoin(current_url, location)
                    continue
                elapsed_ms = round((time.perf_counter() - start) * 1000)
                if response.status_code != expected_status_code:
                    return ExecutionObservation(
                        "FAILED",
                        response.status_code,
                        elapsed_ms,
                        size,
                        "ASSERTION_FAILURE",
                    )
                return ExecutionObservation(
                    "SUCCEEDED", response.status_code, elapsed_ms, size, None
                )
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
