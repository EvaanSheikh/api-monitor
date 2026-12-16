# Phase F.1.2: Advanced Decompression Security and Memory-Bound Verification

**Project:** PulseWatch — API Monitoring SaaS  
**Audit Scope:** Outbound HTTP response streaming and decompression security (`backend/app/execution/engine.py`, `backend/tests/test_execution_streaming.py`, and adjacent execution/caller boundaries)  
**Execution Mode:** Strictly Read-Only Audit & Empirical Verification (repository source, tests, configs, `.env`, virtualenvs, PostgreSQL, Redis, and Git index untouched; only this review document added)  
**Baseline:** Branch `main`, `HEAD` `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`, `51` `git status --short` entries (`0` staged)  
**Verdict / Decision Gate:** **B. REMEDIATION REQUIRED**

---

## 1. Executive Summary & Decision Gate

Phase F.1 and F.1.1 replaced eager `client.request(...)` buffering in [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) with `client.stream(...)` + `response.aiter_raw()` feeding custom incremental `_BoundedZlibDecoder` instances (`zlib.decompressobj(...).decompress(..., max_length=step_limit())`).

For **single-layer responses (`identity`, `gzip`, `x-gzip`, `deflate`)**, per-step memory allocation, final decoded byte bounds (`MAX_RESPONSE_BYTES = 1_048_576`), raw compressed wire bounds (`MAX_RAW_RESPONSE_BYTES = 1_114_112`), malformed/truncated stream detection, redirect-body enforcement, and `async with client.stream(...)` cleanup hold up under both existing tests (`28/28` streaming tests, `59/59` combined non-DB tests pass) and adversarial probes.

However, **Decision Gate B (`REMEDIATION REQUIRED`)** is triggered because independent adversarial probing and Hypothesis property-based testing empirically reproduced **three concrete defects** (two **High**-severity DoS/availability defects in stacked `Content-Encoding` handling and one **Medium** correctness defect in chunked raw-`deflate` fallback), plus one **Low** Bandit finding (`B101`):

1. **HIGH (`F1.2-01`) — Unbounded `Content-Encoding` Layer Count Causes Unhandled `RecursionError`:** `_build_content_decoders` imposes no maximum layer depth, and `_push_decoded_chunk` / `_finalize_decoders` recurse per stage. A `5,001`-byte raw-deflate payload with `1,000` stacked `deflate` layers crashes `run_http_check` with an unhandled `RecursionError` that bypasses `except httpx.HTTPError`, escaping into Celery's `WORKER_ERROR` fallback.
2. **HIGH (`F1.2-02`) — Unbounded Multi-Stage Intermediate CPU/Decompression Amplification:** Non-final decoder stages use `step_limit() = STREAM_CHUNK_BYTES` (`16,384`) with **no cumulative intermediate decoded byte budget**. A `370`-byte wire payload (`Content-Encoding: gzip, gzip, gzip`) expanded into `123,500 B` at stage 1 and `50 MB` (`2,500,000` empty gzip members) at stage 2 before producing `0` final bytes — **blocking Python's event loop synchronously for `13.267 seconds`** even with `timeout_seconds=5` and returning `SUCCEEDED (response_size_bytes=0)`.
3. **MEDIUM (`F1.2-03`) — Chunked Raw-`deflate` Fallback Fails When First Chunk Is 1 Byte (`0x03`, `0x78`, etc.):** Hypothesis falsified raw-deflate equivalence (`payload=b'', cuts=[1], kind='deflate-raw'`) and direct repro confirmed splitting valid RFC 1951 raw deflate starting with `0x78` at byte `1` causes `zlib.decompressobj(zlib.MAX_WBITS)` to consume byte `0` silently (`b''` returned, `self._first_attempt = False`), disabling raw-deflate fallback before byte `1` triggers `incorrect header check`.
4. **LOW (`F1.2-04`) — `assert` Statement Under `python -O` (`B101`):** `backend/app/execution/transport.py:62` uses `assert isinstance(request.stream, httpx.AsyncByteStream)`.

---

## 2. Skills Activated & Audit Methodology

Across `684` installed skill directories in `C:\Users\Evaan\.agents\skills\`, the following relevant skills were read and applied strictly within read-only boundaries:

- **`investigate-first`** & **`audit-context-building`**: Verified exact line-by-line control flow across `engine.py`, `transport.py`, `destination.py`, `tasks.py`, `httpx 0.28.1`, `httpcore 1.0.9`, and Python `3.14.6` (`zlib 1.3.1.zlib-ng`) before forming hypotheses.
- **`sharp-edges`**: Guided analysis of Python `zlib.decompressobj` two-byte header buffering semantics (`wbits=MAX_WBITS`), multi-member `unused_data` re-initialization, and `httpcore` chunk limits (`AsyncHTTP11Connection.READ_NUM_BYTES = 65536`).
- **`differential-review`** & **`verify-and-stop`**: Focused strictly on the Phase F.1/F.1.1 diff (`engine.py` + `test_execution_streaming.py`) and caller blast radius (`tasks.py`), stopping without expanding into DB/Phase F.2 edits.
- **`property-based-testing`**: Applied `hypothesis 6.173.2` over arbitrary byte payloads, multi-layer encodings, and adversarial chunk boundaries to find bugs missed by example-based unit tests.
- **`semgrep`** (with mandatory `--metrics=off`), **`find-docs`**, **`context7-cli`**, **`surgical-patch`**, and **`safe-refactor`**: Informed scanner execution and the minimal, non-invasive remediation proposal in Section 10.
- **OWASP Reference Context (`OWASP-API-Security` `2023/en/0xa4-unrestricted-resource-consumption.md`)**: Mapped findings to **OWASP API4:2023** (CWE-400 Uncontrolled Resource Consumption / CWE-770 Allocation of Resources Without Limits or Throttling).

---

## 3. Environment & Runtime Inventory

| Component | Observed Value / Version | Verification Source |
|---|---|---|
| Project Python | `3.14.6` (`zlib 1.3.1.zlib-ng`) | `api-monitor\.venv\Scripts\python.exe` |
| HTTP Client / Core | `httpx 0.28.1`, `httpcore 1.0.9` (`h2` not installed) | `api-monitor\.venv\Scripts\python.exe` |
| `httpcore` HTTP/1.1 Socket Read Cap | `AsyncHTTP11Connection.READ_NUM_BYTES = 65536` (64 KiB) | `inspect.getsource` on `.venv` `httpcore._async.http11` |
| Isolated Security Tools Venv | `C:\Users\Evaan\.local\share\security-tools-venv\Scripts` | Read-only external venv |
| `ruff` | `0.17.7` | Security tools venv |
| `semgrep` | `1.189.0` | Security tools venv |
| `bandit` | `1.9.4` | Security tools venv |
| `pip-audit` | `2.10.1` | Security tools venv |
| `hypothesis` | `6.173.2` | Security tools venv |
| `schemathesis` | `4.35.3` (deferred; see Section 8) | Security tools venv |
| CodeRabbit MCP | `invalid_grant` ("Reconnect CodeRabbit.") | `coderabbit_coderabbit:connection_status` |
| Context7 MCP | No eager/lazy tools exposed in session | Inspected installed `.venv` libraries directly |
| Database / Redis / Processes | Untouched (0 DB tests run; ports `5432`/`5433`/`5434` untouched) | Verified per safety constraints |

---

## 4. Architecture & Execution Data Flow Trace

1. **Caller (`backend/app/workers/tasks.py:131-148`)**:
   - `execute_monitor` calls `asyncio.run(run_http_check(...))` inside `try ... except Exception:` (`L140`).
   - Any non-`httpx.HTTPError` exception escaping `run_http_check` (including `RecursionError`) falls into `except Exception:` and records `status="FAILED", failure_code="WORKER_ERROR", status_code=None, response_size_bytes=0`.
2. **Request / Redirect Loop (`backend/app/execution/engine.py:203-268`)**:
   - Up to `MAX_REDIRECTS + 1` (`6`) hops (`L210`). Each hop calls `validate_destination(current_url)` (`destination.py`) and pins resolution via `PinnedAsyncTransport(destination.hostname, destination.address)` (`transport.py`), with `follow_redirects=False` and `trust_env=False` (`L216`).
   - `async with httpx.AsyncClient(...) as client, client.stream(method, current_url) as response:` ensures `response.aclose()` and transport cleanup run on every exit path, including `return`, `Exception`, and `asyncio.CancelledError` (`BaseException`).
   - `_read_bounded_response_size(response, method=method)` executes **before** checking `response.is_redirect` (`L221` vs `L239`), ensuring redirect responses cannot hide oversized or zip-bombed bodies.
3. **Header & Stream Processing (`engine.py:102-192`)**:
   - `decoders = [] if method.upper() == "HEAD" else _build_content_decoders(response.headers)` (`L173`).
   - `_build_content_decoders` parses `Content-Encoding` (`split_commas=True`), strips/lowercases tokens, skips `""` and `"identity"`, builds `_BoundedZlibDecoder` for `"gzip"`/`"x-gzip"` (`wbits=MAX_WBITS|16`, `is_gzip=True`) and `"deflate"` (`wbits=MAX_WBITS`, `allow_raw_fallback=True`, `is_gzip=False`), rejects all others (`_UnsupportedEncodingError`), and reverses decoder order to undo encodings outer-to-inner (`L102-129`).
   - `raw_limit = MAX_RAW_RESPONSE_BYTES if decoders else MAX_RESPONSE_BYTES` (`1,114,112` vs `1,048,576`, `L184`). Notice `65_536` matches `AsyncHTTP11Connection.READ_NUM_BYTES` (`65,536` bytes per wire read).
   - `async for raw_chunk in response.aiter_raw():` increments `raw_total`, rejects `raw_total > raw_limit` with `_ResponseTooLargeError`, and invokes recursive `_push_decoded_chunk(decoders, 0, raw_chunk, decoded_total)` (`L185-190`).
   - `_BoundedZlibDecoder.iter_decoded` loops while `pending` is non-empty, clamping `max_length = max(1, min(STREAM_CHUNK_BYTES, step_limit()))` (`<= 16,384` bytes), restarts a fresh `zlib.decompressobj` on concatenated gzip members when `self._is_gzip and self._decompressor.eof and self._decompressor.unused_data`, raises `_MalformedEncodingError` on non-gzip trailing bytes (`L80-83`), and ends with `_finalize_decoders(decoders, 0, decoded_total)` checking `.eof` (`L94-95`) and `.flush()` (`L97`).

---

## 5. Deep Security Findings Register

| ID | Severity | Component / Lines | Summary | Exploit / Impact |
|---|---|---|---|---|
| **F1.2-01** | **HIGH** | `engine.py:102-167`, `engine.py:209-267` | Unbounded `Content-Encoding` layer count + recursive `_push_decoded_chunk` / `_finalize_decoders` | Remote server sends `Content-Encoding: deflate, ...` (×1,000) with a `5,001`-byte payload → unhandled `RecursionError` escapes `run_http_check` into `WORKER_ERROR` (CWE-674 / CWE-400). |
| **F1.2-02** | **HIGH** | `engine.py:144-154`, `engine.py:182-191` | Unbounded cumulative intermediate bytes across stacked decoder stages | Remote server sends `370`-byte 3-layer `gzip, gzip, gzip` payload → `50 MB` intermediate empty gzip members → `0 B` final output; consumes `13.267 s` blocking CPU (`timeout_seconds=5` ineffective) and reports `SUCCEEDED` (OWASP API4:2023 / CWE-400). |
| **F1.2-03** | **MEDIUM** | `engine.py:60-70` | Raw-`deflate` fallback lost if 1-byte chunk precedes zlib header check | Legitimate raw-`deflate` response split at byte `1` (e.g., empty `b"\x03\x00"` or stored block `0x78...`) clears `_first_attempt` on `decompress(chunk1)` before header check fails on chunk `2`, falsely returning `HTTP_ERROR`. |
| **F1.2-04** | **LOW** | `transport.py:62` | Bandit `B101`: `assert isinstance(request.stream, httpx.AsyncByteStream)` | Stripped under `python -O`; prefer explicit `TypeError` guard. |
| **F1.2-05** | **INFO** | `.venv` (`pyjwt`, `certifi`, `dnspython`) | 19 `pip-audit` advisories in unrelated/adjacent packages | `0` advisories in `httpx`, `httpcore`, `anyio`, `h11`, or `zlib`; upgrade `certifi`/`dnspython`/`pyjwt` separately. |
| **F1.2-06** | **INFO** | `engine.py:172-180` | `has_prebuffered_content` (`_content`) returns compressed `len(_content)` | Only affects `httpx.Response(content=...)` unit mocks, not `httpcore` streaming (`_build_content_decoders` still runs at `L173`). |
| **F1.2-07** | **INFO** | `engine.py:76-78` | Python slice copy in gzip multi-member loop (`pending = unused_data`) | `O(k²)` bytes copied per single TCP chunk containing `k` tiny empty members; empirically `0.1221 s` for `1,048,320 B` (`3,276` members/64 KiB chunk) due to `READ_NUM_BYTES = 65536` + `MAX_RAW_RESPONSE_BYTES`. |

---

## 6. Tooling & Existing Test Suite Execution Results

Every command below ran unmodified against the current repository using isolated tools (`0` repo modifications, `0` DB connections):

1. **Targeted Pytest Suite (Non-DB Execution + SSRF + Worker Reliability)**
   - Command: `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend/tests/test_execution_streaming.py backend/tests/test_destination_security.py backend/tests/test_worker_reliability.py`
   - Result: **59 passed in 3.87s** (`test_execution_streaming.py`: `28`, `test_destination_security.py`: `25`, `test_worker_reliability.py`: `6`), **Exit Code `0`**.
2. **Ruff Linter**
   - Command: `security-tools-venv\Scripts\ruff.exe check --no-cache backend`
   - Result: `All checks passed!`, **Exit Code `0`**.
3. **Semgrep SAST (`--metrics=off`)**
   - Command 1: `semgrep.exe scan --metrics=off --config p/python --config p/security-audit backend/app/execution`
     - Result: `Ran 200 rules on 4 files: 0 findings.` (note: Semgrep skips git-untracked files by default), **Exit Code `0`**.
   - Command 2: `semgrep.exe scan --metrics=off --no-git-ignore --config p/python --config p/security-audit backend/tests/test_execution_streaming.py`
     - Result: `Ran 200 rules on 1 file: 0 findings.`, **Exit Code `0`**.
   - Note: Neither Semgrep ruleset models `zlib` recursive decompression pipelines (`F1.2-01` / `F1.2-02`) — illustrating why manual audit + adversarial/property testing was essential.
4. **Bandit SAST**
   - Command: `bandit.exe -r backend/app/execution`
   - Result: `361` LoC scanned, `0` skipped, **1 Low-severity / High-confidence issue**: `[B101:assert_used]` at `backend/app/execution/transport.py:62:8` (`0` Medium, `0` High), **Exit Code `1`**.
5. **`pip-audit` Dependency Vulnerability Scan**
   - Command: `pip-audit.exe -r <frozen-venv-reqs.txt> --no-deps`
   - Result: **19 known vulnerabilities in 3 packages**, local package `api-monitor-backend (0.1.0)` skipped (not on PyPI), **Exit Code `1`**:
     - `pyjwt 2.13.0`: 15 advisories (`PYSEC-2026-4140`..`4152`, `PYSEC-2026-4183`, `GHSA-pxh4-856f-4h89`; fix `2.14.0` / `2.15.0`)
     - `certifi 2026.7.22`: `PYSEC-2026-4320` (reported twice in `--no-deps` output; fix `2026.10.18`)
     - `dnspython 2.8.0`: `CVE-2026-114605` (fix `2.9.0`), `CVE-2026-128089` (fix `2.9.2`)
     - **Verified clean (`0` advisories):** `httpx 0.28.1`, `httpcore 1.0.9`, `anyio`, `h11`, stdlib `zlib`.

---

## 7. Adversarial Scenario Matrix (28 Scenarios — Existing vs. Verified Behavior)

| # | Scenario | Existing Test Coverage | Empirical / Code Audit Outcome | Status |
|---|---|---|---|---|
| 1 | Small response within limit closes stream | `test_execution_streaming.py:87` | Passes (`size == len`, `closed=True`) | **PASS** |
| 2 | Empty `0`-byte response + `204` with `Content-Encoding: gzip` | `L116` (plain); Probe `204+gzip` | Both return `SUCCEEDED, size=0` | **PASS** |
| 3 | Exact `MAX_RESPONSE_BYTES` (`1,048,576`) plain & gzip + empty member | `L136` (plain); Boundary probe | Plain `1,048,576` & gzip+empty `1,048,576` → `SUCCEEDED` | **PASS** |
| 4 | Exact `MAX_RESPONSE_BYTES + 1` (`1,048,577`) plain & gzip | `L158` (plain); Boundary probe | Both fail `RESPONSE_TOO_LARGE`, `size=1,048,577` | **PASS** |
| 5 | Single oversized chunk stops immediately without reading chunk 2 | `L181` | Passes (`yielded_chunk_count == 1`, `closed=True`) | **PASS** |
| 6 | Multi-chunk plain overflow stops at threshold | `L206` | Passes | **PASS** |
| 7 | Missing `Content-Length` (chunked transfer) still enforces limit | `L232` | Passes | **PASS** |
| 8 | Lying small/large `Content-Length` neither bypasses nor falsely rejects | `L254` | Passes (header ignored; stream measured directly) | **PASS** |
| 9 | Compressed `gzip` response expanding >1 MiB stops mid-stream | `L300` | Passes (`RESPONSE_TOO_LARGE`, `closed=True`) | **PASS** |
| 10 | Single-layer zip bomb (`10 MB` zeros <16 KiB compressed) bounded per step | `L382` | `SpyDecompressor`: every `decompress` call uses `1 <= max_length <= 16384`, peak `sum == 1,048,577` | **PASS** |
| 11 | Real `PinnedAsyncTransport` incremental `httpcore` streaming + zip bomb | `L653`, `L697` | Stops at first bomb chunk; transport `aclose()` runs | **PASS** |
| 12 | Supported encodings (`identity`, `gzip`, `x-gzip`, `deflate`-zlib, `deflate`-raw) | `L339` | All pass when chunked normally | **PASS** |
| 13 | Unsupported `Content-Encoding` (`br`, `zstd`, `custom-unknown`) rejects pre-body | `L450`, `L546` | `UNSUPPORTED_CONTENT_ENCODING`, `0` chunks read | **PASS** |
| 14 | Server ignores `Accept-Encoding: gzip, deflate` and sends `br` | `L546` | Rejected cleanly | **PASS** |
| 15 | Malformed / truncated single-stream `gzip` / `deflate` | `L487` | `HTTP_ERROR`, `stream.closed=True` | **PASS** |
| 16 | Concatenated multi-member gzip with corrupted trailer or truncated 2nd member | Probe 5 (empirical) | Both rejected cleanly as `_MalformedEncodingError` (`HTTP_ERROR`) | **PASS** |
| 17 | Trailing garbage after valid zlib/deflate stream (`eof=True, unused_data`) | Probe 5 (`L80-83`) | Rejected cleanly as `_MalformedEncodingError` | **PASS** |
| 18 | Single-layer empty gzip member bomb exceeding `MAX_RAW_RESPONSE_BYTES` | `L515` + Probe 3 | Rejected at `raw_total > 1,114,112` (`RESPONSE_TOO_LARGE`); `1,048,320 B` in `0.1221 s` | **PASS** |
| 19 | `HEAD` with `Content-Encoding: gzip` + `Content-Length: 4096` / `br` + empty body | `L583` + Probe 7 | Returns `SUCCEEDED, size=0`; body still capped if illegally sent | **PASS** |
| 20 | Mid-stream `httpx.ReadError` / `httpx.ReadTimeout` cleanup | `L610`, `L633` | Maps to `HTTP_ERROR` / `TIMEOUT`, `stream.closed=True` | **PASS** |
| 21 | Async task cancellation (`asyncio.CancelledError`) mid-stream | Probe 6 (empirical) | `CancelledError` propagates cleanly; `stream.closed=True` | **PASS** |
| 22 | `302` Redirect response carrying compressed >1 MiB zip bomb | Boundary probe 4 | Fails `RESPONSE_TOO_LARGE` (`302`) **before** following `Location` | **PASS** |
| 23 | `zlib 1.3.1.zlib-ng` `.flush()` after `.eof=True` | Direct Python probe | Returns `b""` with `unused=b""`, `unconsumed=b""` | **PASS** |
| 24 | SSRF / DNS pinning across 25 destination security cases | `test_destination_security.py` | `25/25` passed (no changes to SSRF protections) | **PASS** |
| 25 | **Stacked encodings (`1,000` nested `deflate` layers, `5,001 B` wire)** | None | **`RecursionError` escapes `run_http_check` uncaught!** (`F1.2-01`) | **FAIL** |
| 26 | **3-layer intermediate amplification (`370 B` wire `gzip, gzip, gzip` → `50 MB` stage 2 → `0 B` final)** | None | **`13.267 s` blocking CPU (`timeout_seconds=5` ineffective), returns `SUCCEEDED`!** (`F1.2-02`) | **FAIL** |
| 27 | **2-layer intermediate amplification (`21,884 B` `deflate, gzip` → `15 MB`; `7,315 B` `gzip, gzip` → `3 MB`)** | None | **No cumulative intermediate limit enforced!** `0` bytes counted (`F1.2-02`) | **FAIL** |
| 28 | **Raw `deflate` split at byte `1` (`b"\x03\x00"` or `b"\x78..."`)** | None | **False `_MalformedEncodingError: incorrect header check`** (`F1.2-03`) | **FAIL** |

---

## 8. Property-Based Testing (Hypothesis) & API Fuzzing (Schemathesis) Evaluation

### Hypothesis Results (`155` Total Generated Examples)

Executed against `backend/app/execution/engine.py` via `security-tools-venv` (`hypothesis 6.173.2`):

1. **`test_prop_streaming_byte_accounting_equivalence` (arbitrary payloads `0..40 KB`, random chunk cut points `0..25` slices, `identity`/`gzip`/`x-gzip`/`deflate-zlib`/`deflate-raw`/`gzip-multi`)**:
   - **FALSIFIED immediately on minimal shrinking example:** `payload=b'', cuts=[1], kind='deflate-raw'` → raised `_MalformedEncodingError: Error -3 while decompressing data: incorrect header check` (`F1.2-03`).
2. **`test_prop_nonraw_streaming_byte_accounting` (`75` examples across `identity`, `gzip`, `x-gzip`, `deflate-zlib`, `gzip-multi` with arbitrary chunk boundaries)**:
   - **PASSED (75/75)** — exact `decoded_size == len(payload)`.
3. **`test_prop_layered_encodings_exact_accounting` (`50` examples across `1..3` stacked `gzip`/`deflate-zlib` layers with random chunk cuts)**:
   - **PASSED (50/50)** — reverse-ordered decoding matches exact plain byte length for all valid stacked configurations.
4. **`test_prop_oversized_gzip_always_stops_at_exact_limit_plus_one` (`30` examples across `over_bytes=1..500_000`, `chunk_size=1..65_536`)**:
   - **PASSED (30/30)** — raises `_ResponseTooLargeError` with `exc.size_bytes == 1_048_577` deterministically regardless of chunk segmentation.

### Schemathesis Deferral Justification

`schemathesis 4.35.3` is installed in the isolated security tools virtualenv, but running it in Phase F.1.2 is **deferred by scope**: `schemathesis` fuzzes inbound API servers (FastAPI/OpenAPI schemas) with generated HTTP client requests, whereas Phase F.1.2 reviews PulseWatch's **outbound HTTP monitoring probe client** (`engine.py`) consuming untrusted external responses. `schemathesis` adds value when fuzzing FastAPI routes in API-surface phases, not for decompression client security.

---

## 9. Risk & Caller Impact Analysis (`tasks.py` / Monitoring Pipeline)

- **Crash Containment vs. Failure Misclassification (`F1.2-01`)**: `tasks.py:131-148` catches `Exception`, so `RecursionError` does not terminate the Celery worker OS process, **but** it turns an untrusted endpoint's HTTP response into `WORKER_ERROR` (an internal infrastructure failure excluded from `NON_ENDPOINT_FAILURE_CODES` endpoint incident accounting!), allowing a hostile monitored endpoint to prevent proper endpoint incident evaluation and spam internal worker error logs.
- **Worker Starvation (`F1.2-02`)**: Because `_BoundedZlibDecoder` executes synchronously inside `run_http_check` (invoked by `asyncio.run(...)`), multi-layer zero-output decompression blocks the Celery worker thread/process continuously (`13.267 s` from `370 B`, `>50x` or `>1000x` longer with larger allowed wire payloads) with `timeout_seconds` completely bypassed once the small wire payload has been read from the socket. Under Celery concurrency, just a handful of malicious monitors can starve worker slots indefinitely.
- **False Monitor Alerts (`F1.2-03`)**: Real HTTP servers serving raw-`deflate` responses fragmented such that chunk 1 contains 1 byte (`b"\x03"` or `b"\x78"`) intermittently trigger false `HTTP_ERROR` alerts.

---

## 10. Smallest Safe Remediation Proposal (Do Not Apply Yet — Audit Only)

To preserve the existing streaming/pinned-transport architecture while closing **all confirmed Phase F.1.2 findings**, apply the following narrow patch to `backend/app/execution/engine.py` (plus optional `B101` cleanup in `transport.py:62`) in a dedicated remediation step:

### 10.1 Constant & State Bounds (`engine.py`)
- Add:
  - `MAX_ENCODING_LAYERS = 4` (defeats `F1.2-01` cleanly at header parse time; prevents excessive stacking).
  - `MAX_INTERMEDIATE_DECOMPRESSED_BYTES = MAX_RESPONSE_BYTES * 2` (or `MAX_RESPONSE_BYTES`, e.g., `2_097_152`; defeats `F1.2-02` cumulative amplification across all non-final stages).
- Update `_build_content_decoders(headers)`:
  - After appending each real decoder (`gzip`/`x-gzip`/`deflate`), check `if len(decoders) > MAX_ENCODING_LAYERS: raise _UnsupportedEncodingError("too-many-content-encodings")` (or raise `_MalformedEncodingError` → `HTTP_ERROR` / `UNSUPPORTED_CONTENT_ENCODING` before reading body bytes).
- Convert `_push_decoded_chunk` & `_finalize_decoders` (or enforce cumulative budget):
  - Track a shared mutable budget object (e.g. `intermediate_total` across `stage_idx < len(decoders) - 1`):
    - In `_push_decoded_chunk`, before pushing `out_chunk` from any non-final stage (`stage_idx < len(decoders) - 1`), increment `intermediate_total += len(out_chunk)` and enforce `step_limit() = min(STREAM_CHUNK_BYTES, max(1, MAX_INTERMEDIATE_DECOMPRESSED_BYTES - state.intermediate_total + 1))`. If `state.intermediate_total > MAX_INTERMEDIATE_DECOMPRESSED_BYTES`, raise `_ResponseTooLargeError(state.intermediate_total)` immediately!
  - Optionally convert the ≤4-stage pipeline loop into an explicit `deque`/iterative loop alongside the `MAX_ENCODING_LAYERS = 4` bound.

### 10.2 Raw-`deflate` Header Probe Buffering (`engine.py`)
- Inside `_BoundedZlibDecoder`:
  - While `self._allow_raw_fallback` is `True`, accumulate initial bytes into `self._probe_buf: bytearray` until `len(self._probe_buf) >= 2` (if `finalize()` is called with only `1` buffered byte, attempt raw `-zlib.MAX_WBITS` on that `1` byte before checking `eof`).
  - Once `len >= 2`: try `zlib.MAX_WBITS`; on `zlib.error`, reset `zlib.decompressobj(-zlib.MAX_WBITS)` and replay the full `bytes(self._probe_buf)` cleanly; clear `_allow_raw_fallback = False` and `_probe_buf.clear()` only after probing the `>= 2`-byte header.
  - Ensure `finalize()` drains/validates any remaining 1-byte `_probe_buf`.

### 10.3 Bandit `B101` Guard (`transport.py:62`)
- Replace `assert isinstance(request.stream, httpx.AsyncByteStream)` with:
  ```python
  if not isinstance(request.stream, httpx.AsyncByteStream):
      raise TypeError("Expected httpx.AsyncByteStream request stream")
  ```

### 10.4 Required Regression Tests for `backend/tests/test_execution_streaming.py`
1. **Excessive stacked `Content-Encoding` rejection**: `Content-Encoding` with `5` layers (`gzip` × 5) and `1,000` layers (`deflate` × 1,000) fails cleanly via `run_http_check` with expected `ExecutionObservation(status="FAILED", ...)`, `yielded_chunk_count == 0`, `stream.closed is True`, and **never** raises `RecursionError`.
2. **Multi-layer zero-output intermediate amplification bound**: `3`-layer `gzip, gzip, gzip` crafted payload (`~370 B` expanding to `50 MB` empty gzip members) terminates early with `RESPONSE_TOO_LARGE` once cumulative intermediate decoded bytes cross `MAX_INTERMEDIATE_DECOMPRESSED_BYTES`, leaving `stream.closed is True`.
3. **Chunked raw-`deflate` 1-byte boundary fallback**: Both `zlib`-compressed empty raw deflate (`b"\x03\x00"`) split as `[b"\x03", b"\x00"]` and stored-block raw deflate starting with `0x78` split as `[chunk[:1], chunk[1:]]` decode to exact expected byte count with `SUCCEEDED`.
4. **Property-based Hypothesis regression**: Include or mirror `cuts=[1]` raw-deflate + multi-layer invariance tests (bounded `max_examples`) if Hypothesis is adopted in dev dependencies, or deterministic parameterized equivalent tests.

---

## 11. Final Conclusion

- **Decision Gate:** **B. REMEDIATION REQUIRED**
- Single-layer streaming decompression (`engine.py`) is well-engineered and enforces `MAX_RESPONSE_BYTES`, `MAX_RAW_RESPONSE_BYTES`, `STREAM_CHUNK_BYTES`, SSRF pinning, and stream cleanup reliably (`59/59` existing non-DB tests pass, `ruff` clean, `semgrep` 0 findings).
- Multi-layer `Content-Encoding` handling currently permits unauthenticated remote servers to trigger **`RecursionError` crashes (`F1.2-01`)** and **13+ second blocking CPU exhaustion from `370 B` wire payloads (`F1.2-02`)**, while **1-byte chunk splits break RFC 1951 raw-`deflate` fallback (`F1.2-03`)**. Apply the small targeted remediation in Section 10 before marking GAP-01 / Phase F.1 complete.
