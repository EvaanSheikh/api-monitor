# Phase F.1.3: Targeted Decompression Security Remediation

**Project:** PulseWatch — API Monitoring SaaS  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Branch / HEAD:** `main` / `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`  
**Audit Input:** [PHASE_F1_2_DECOMPRESSION_SECURITY_REVIEW.md](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F1_2_DECOMPRESSION_SECURITY_REVIEW.md)  
**Modified Files:** `backend/app/execution/engine.py`, `backend/app/execution/transport.py`, `backend/tests/test_execution_streaming.py`  
**Created File:** `docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md`  
**Outcome:** **Complete — All four targeted Phase F.1.2 findings resolved and verified**

---

## 1. Executive Summary

Phase F.1.3 implements and verifies the four targeted security remediations identified in the Phase F.1.2 audit (`F1.2-01`, `F1.2-02`, `F1.2-03`, and Bandit `B101` / `F1.2-04`) across [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) and [transport.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/transport.py), with comprehensive regression, adversarial, subprocess `-O`, and Hypothesis property-based coverage added to [test_execution_streaming.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_execution_streaming.py).

All verification gates passed after the final edit without touching PostgreSQL ports (`5432`/`5433`/`5434`), Redis, Docker, `.env`, installed dependencies, or existing user modifications:
- **DB-independent pytest (application `.venv`):** `47 passed in 7.38s` in `test_execution_streaming.py`; `31 passed in 9.04s` across `test_destination_security.py` + `test_worker_reliability.py`; `78 passed in 14.69s` combined (`EXIT=0`).
- **Hypothesis streaming suite (`security-tools-venv`):** `51 passed in 14.31s` (`EXIT=0`), executing all `47` deterministic tests plus all `4` Hypothesis `@given` property tests (`225` generated examples + pinned `@example` inputs).
- **Ruff (`ruff check --no-cache backend`):** `All checks passed!` (`EXIT=0`).
- **Bandit (`bandit -r backend/app/execution`):** `No issues identified.` across `436` LoC (`EXIT=0`, resolving `B101`).
- **Semgrep (`--metrics=off`, `p/python` + `p/security-audit`):** `0` findings on `backend/app/execution` (`4` tracked files, `200` rules, `EXIT=0`) and `0` findings on `backend/tests/test_execution_streaming.py` (`--no-git-ignore`, `200` rules, `EXIT=0`).

---

## 2. Original F1.2 Findings & Resolution Status

| Finding ID | Severity | Original Defect Summary | Resolution Status |
|---|---|---|---|
| **F1.2-01** | **HIGH** | Unbounded `Content-Encoding` nesting depth + recursive `_push_decoded_chunk` / `_finalize_decoders` allowed a `5,001 B` `1,000`-layer `deflate` response to trigger an unhandled `RecursionError` in `run_http_check`. | **Resolved** |
| **F1.2-02** | **HIGH** | Non-final decoder stages lacked a cumulative intermediate byte budget, letting a `370 B` 3-layer `gzip, gzip, gzip` payload expand into `50 MB` (`2.5M` empty gzip members) and block the event loop for `13.267 s` (`timeout_seconds=5` ineffective). | **Resolved** |
| **F1.2-03** | **MEDIUM** | `_BoundedZlibDecoder` disabled raw-`deflate` fallback after `decompress(chunk_1)` succeeded with `b""` on 1-byte chunks (`b"\x03"`, `b"\x78"`), breaking chunked RFC 1951 `deflate` streams. | **Resolved** |
| **B101 (`F1.2-04`)** | **LOW** | `transport.py:62` relied on `assert isinstance(request.stream, httpx.AsyncByteStream)`, which Python strips under `-O`. | **Resolved** |

---

## 3. Root Cause of Each Defect

1. **`F1.2-01` (Recursive Encoding Depth Exhaustion):** `_build_content_decoders` parsed arbitrarily long `Content-Encoding` headers into `decoders` with no upper bound, and `_push_decoded_chunk` / `_finalize_decoders` recursed once per stage (`stage_idx + 1`), exceeding CPython's recursion limit (`1000`) and raising `RecursionError` outside `except httpx.HTTPError` in `run_http_check`.
2. **`F1.2-02` (Intermediate Stage Amplification):** `_push_decoded_chunk` charged `decoded_total` only at `stage_idx == len(decoders)`, while non-final stages (`stage_idx < len(decoders) - 1`) used `step_limit() = STREAM_CHUNK_BYTES` (`16_384`) per step with zero cumulative cap. Outer stages producing compressible 20-byte empty gzip members could amplify tiny wire payloads by `>100,000x` with `decoded_total == 0`.
3. **`F1.2-03` (1-Byte Deflate Header Premature Decision):** In `zlib 1.3.1.zlib-ng`, `zlib.decompressobj(zlib.MAX_WBITS).decompress(single_byte)` returns `b""` without raising `zlib.error` for any 1-byte prefix (including `0x03`, `0x78`), causing `_first_attempt = False` to lock wrapped-zlib mode before the 2-byte RFC 1950 `(CMF, FLG)` checksum was checked on byte 2.
4. **`B101` (Strippable Assertion):** `assert isinstance(...)` in `PinnedAsyncTransport.handle_async_request` disappears cleanly when Python runs with `-O`.

---

## 4. Exact Source Files & Functions Modified

| File | Changed Constants / Classes / Functions | Exact Location |
|---|---|---|
| [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) | Constants `MAX_ENCODING_LAYERS`, `MAX_ENCODING_TOKENS`, `MAX_INTERMEDIATE_DECOMPRESSED_BYTES`, `_ZLIB_HEADER_BYTES` | `L18-L26` |
| [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) | `_BoundedZlibDecoder.__init__`, `_resolve_deflate_header`, `iter_decoded`, `finalize` | `L46-L144` |
| [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) | `_build_content_decoders` | `L146-L178` |
| [engine.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) | `_DecodeBudget`, `_step_limit_for_stage`, `_drain_decoder_pipeline`, `_finalize_decoder_pipeline`, `_read_bounded_response_size` | `L181-L278` |
| [transport.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/transport.py) | `PinnedAsyncTransport.handle_async_request` | `L61-L65` |
| [test_execution_streaming.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_execution_streaming.py) | Added `19` deterministic tests (`L775-L1314`) + `4` Hypothesis `@given` property tests (`L1316-L1453`) | `L775-L1453` |

---

## 5. Design Decisions & Selected Limits

- **`MAX_ENCODING_LAYERS = 4`** (`engine.py:18`): Caps active non-`identity` decoders (`gzip`, `x-gzip`, `deflate`) at `4`, preserving arbitrary realistic mixed compression chains while rejecting excessive header nesting pre-body.
- **`MAX_ENCODING_TOKENS = 32`** (`engine.py:19`): Caps total non-empty `Content-Encoding` header tokens (including `identity`) so pathological `identity, identity, ...` lists are also rejected in `O(1)` before body reads.
- **`MAX_INTERMEDIATE_DECOMPRESSED_BYTES = MAX_RAW_RESPONSE_BYTES * (MAX_ENCODING_LAYERS - 1)` = `3_342_336` bytes (~3.19 MiB)** (`engine.py:25`):
  - **Derivation across the four sizing constants:**
    - `MAX_RESPONSE_BYTES = 1_048_576` (1 MiB final body limit).
    - `STREAM_CHUNK_BYTES = 16_384` (16 KiB per-call allocation limit).
    - `MAX_RAW_RESPONSE_BYTES = MAX_RESPONSE_BYTES + 65_536` (`1_114_112` bytes, i.e., `MAX_RESPONSE_BYTES + 4 * STREAM_CHUNK_BYTES`, matching `httpcore` HTTP/1.1 `READ_NUM_BYTES = 65_536` framing allowance for one compressed container carrying up to 1 MiB decoded output).
    - `MAX_ENCODING_LAYERS = 4` implies **at most `MAX_ENCODING_LAYERS - 1 = 3` non-final intermediate stages** (`stage 0 -> 1`, `1 -> 2`, `2 -> 3`).
  - Rather than using an arbitrary `2 * MAX_RESPONSE_BYTES` constant (which could reject a legitimate `4`-layer incompressible `1 MiB` payload under stored framing — `compresslevel=0` produces `1,048,988 B <= MAX_RAW_RESPONSE_BYTES` on the wire and `3,146,346 B` / `~3.001 MiB` across the `3` intermediate stages, whereas `compresslevel=1` expands random data to `1,358,811 B > MAX_RAW_RESPONSE_BYTES` and is rejected at the raw limit), sizing the cumulative intermediate budget at `(MAX_ENCODING_LAYERS - 1) * MAX_RAW_RESPONSE_BYTES` (`3_342_336` B) guarantees zero false rejections for valid stored `<= 1 MiB` responses up to depth `4` while truncating the `50 MB` F1.2 attack at `< 7%` (`<= ~0.5 s` worst case) and preventing unbounded multi-second event-loop starvation. *(Clarified in Phase F.1.6 per F1.4-02.)*

---

## 6. How the Iterative Pipeline & Intermediate Budget Work

- Recursive `_push_decoded_chunk` and `_finalize_decoders` were removed and replaced by iterative depth-first execution via `_drain_decoder_pipeline` (`engine.py:196-237`) and `_finalize_decoder_pipeline` (`engine.py:239-254`), sharing one `_DecodeBudget(decoded_total=0, intermediate_total=0)` instance across the entire response lifetime (`_read_bounded_response_size`, `engine.py:269-278`).
- Because `_DecodeBudget` is instantiated once per response:
  - It **never resets between raw network chunks** or **across encoding stages**.
  - For any non-final stage (`next_stage_idx < len(decoders)`), every emitted chunk `out_chunk` is added **once** to `budget.intermediate_total`, and `_step_limit_for_stage` passes `min(STREAM_CHUNK_BYTES, max(1, MAX_INTERMEDIATE_DECOMPRESSED_BYTES - budget.intermediate_total + 1))` to `zlib.decompressobj.decompress(..., max_length=...)`.
  - For the final stage (`next_stage_idx == len(decoders)`), output increments `budget.decoded_total` and enforces `MAX_RESPONSE_BYTES` identically to Phase F.1.1 (`MAX_RESPONSE_BYTES + 1`).
  - Raising `_ResponseTooLargeError` immediately unwinds `_drain_decoder_pipeline` and exits `async for raw_chunk in response.aiter_raw():`, ensuring zero subsequent chunks are read and `async with client.stream(...)` closes the underlying stream cleanly.

---

## 7. How Raw-`deflate` Header Probing Works

Exhaustive testing of all `65,536` 2-byte pairs `(b0, b1)` on Python `3.14.6` (`zlib 1.3.1.zlib-ng`) established that `decompress(1 byte)` never raises `zlib.error`, whereas `decompress(2 bytes)` rejects `100%` of non-RFC-1950 `(CMF, FLG)` headers (and `FDICT=1` headers requiring a dictionary).

In `_BoundedZlibDecoder._resolve_deflate_header` (`engine.py:57-88`):
1. While `self._allow_raw_fallback` is `True`, incoming chunks append to `self._probe_buf` up to `_ZLIB_HEADER_BYTES = 2` bytes (`1` byte buffered returns early without deciding).
2. As soon as `len(self._probe_buf) >= 2`, all buffered bytes move into `pending` (`_probe_buf.clear()`, `_allow_raw_fallback = False`).
3. Exactly `pending[:2]` (`header_probe`) is tested against `zlib.decompressobj(zlib.MAX_WBITS)` using bounded `max_length = max(1, min(STREAM_CHUNK_BYTES, step_limit()))`.
   - If `header_probe` fails RFC 1950 validation (`zlib.error`), the decoder switches cleanly to `-zlib.MAX_WBITS` (`zlib.decompressobj(-zlib.MAX_WBITS)`) and returns the full unconsumed `pending` so no initial bytes are lost or double-counted.
   - If `header_probe` succeeds, `_allow_raw_fallback` remains `False` so any corrupt wrapped-deflate body bytes in `pending[2:]` or later chunks fail deterministically with `_MalformedEncodingError` (`HTTP_ERROR`) rather than being reinterpreted as raw deflate.
4. `finalize()` (`engine.py:135-143`) rejects non-empty `_probe_buf` (e.g., 1-byte truncated stream) deterministically as `_MalformedEncodingError("Truncated compressed response stream")`.

---

## 8. How Encoding Depth Validation Works

In `_build_content_decoders` (`engine.py:146-178`):
- Executed inside `_read_bounded_response_size` at `engine.py:259` **before** iterating `response.aiter_raw()` (and before `has_prebuffered_content`).
- Normalizes tokens (`split_commas=True`), enforces `token_count <= MAX_ENCODING_TOKENS (32)`, skips `identity`, rejects unknown/malformed tokens (e.g., `br`, `zstd`, `gzip deflate`, `gzip; level=9`) with `_UnsupportedEncodingError`, and raises `_UnsupportedEncodingError("too-many-content-encodings")` immediately when `len(decoders) > MAX_ENCODING_LAYERS (4)`.
- Preserves HTTP header application order by reversing `decoders` (`engine.py:177`) to decode outermost-to-innermost, preserves `response.status_code` via `_failure("UNSUPPORTED_CONTENT_ENCODING", ...)` (`engine.py:316-322`), and guarantees `stream.aclose()` on exit.

---

## 9. Runtime Assertion Replacement

In [transport.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/transport.py#L61-L65), `assert isinstance(request.stream, httpx.AsyncByteStream)` was replaced with:

```python
if not isinstance(request.stream, httpx.AsyncByteStream):
    raise TypeError(
        "PinnedAsyncTransport requires an httpx.AsyncByteStream request stream"
    )
```

Verified directly under `python -O` (`__debug__ == False`) via `test_pinned_transport_validation_survives_python_o_and_accepts_valid_stream`.

---

## 10. Regression & Adversarial Tests Added

Added to [test_execution_streaming.py](file:///c:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_execution_streaming.py):

- **Layer Depth (`L775-L1054`):**
  - `test_five_encoding_layers_rejected_before_body_consumption` (`L775`)
  - `test_excessive_encoding_chain_rejected_without_recursion_error` (`L803`, `1,000` nested `deflate` layers)
  - `test_four_encoding_layers_mixed_and_identity_succeed_in_reverse_order` (`L956`, `gzip, identity, deflate, x-gzip, gzip`)
  - `test_unsupported_or_malformed_encoding_chains_fail_and_close` (`L1001`, 5 cases covering trailing `br`, whitespace delimiter, parameters, `40` `identity` token flood, corrupt inner layer)
  - `test_iterative_decoder_pipeline_handles_beyond_recursion_limit_without_overflow` (`L1032`, `sys.getrecursionlimit() + 500` iterative stages)
- **Intermediate Amplification Budget (`L835-L896`, `L1055-L1161`):**
  - `test_three_layer_gzip_amplification_aborts_and_preserves_loop_responsiveness` (`L835`, exact `370 B -> 50 MB` F1.2 bomb + async `0.02 s` heartbeat verifying `RESPONSE_TOO_LARGE` and `max(deltas) < 3.0`)
  - `test_stacked_encoding_within_intermediate_budget_succeeds` (`L1055`, `396 KB` 2-layer payload)
  - `test_intermediate_budget_is_cumulative_across_chunks_and_stages_with_spy` (`L1085`, `MultiStageSpyDecompressor` verifying `1 <= max_length <= STREAM_CHUNK_BYTES`, `len(out) <= max_length`, `sum(out) == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1`, partial raw chunk & raw-byte consumption, closure)
- **Raw-`deflate` Probe & Edge Cases (`L898-L954`, `L1163-L1241`):**
  - `test_raw_deflate_handles_one_byte_chunks_and_arbitrary_splits` (`L898`, empty, small, multi-block)
  - `test_raw_deflate_starting_with_0x78_succeeds_across_one_byte_split` (`L930`)
  - `test_wrapped_zlib_deflate_header_split_and_malformed_inputs` (`L1163`, `[1, 1, ...]` zlib split, empty `[b"", b""]`, 1-byte truncated `[b"\x78"]`/`[b"\x03"]`, valid header + corrupt body / sneaky raw tail `[b"\x78\x9c", valid_raw_tail]`)
- **Transport Validation (`L1243-L1299`):**
  - `test_pinned_transport_rejects_invalid_stream_with_type_error` (`L1243`)
  - `test_pinned_transport_validation_survives_python_o_and_accepts_valid_stream` (`L1250`, subprocess `python -O` negative + real `httpx.Request` positive)

**Verification Runs After Final Edit:**
- `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend/tests/test_execution_streaming.py` -> **47 passed in 7.38s** (`EXIT=0`)
- `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend/tests/test_destination_security.py backend/tests/test_worker_reliability.py` -> **31 passed in 9.04s** (`EXIT=0`)
- `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend/tests/test_execution_streaming.py backend/tests/test_destination_security.py backend/tests/test_worker_reliability.py` -> **78 passed in 14.69s** (`EXIT=0`)

---

## 11. Hypothesis Coverage & Results

Executed in `security-tools-venv` (`hypothesis 6.173.2`, `PYTHONPATH` pointing to `backend` and `.venv\Lib\site-packages`): **51 passed in 14.31s** (`EXIT=0`), covering all `47` deterministic tests + `4` `@given` properties:

1. `test_hypothesis_streaming_chunk_boundary_equivalence` (`L1316`, `75` examples + `@example(b'', [1], 'deflate-raw')` and `@example(b'hello', [1, 2, 3], 'deflate-raw')`): random payloads `0..40_000 B`, arbitrary cuts, `identity`/`gzip`/`x-gzip`/`deflate-zlib`/`deflate-raw`/`gzip-multi` -> **PASSED**. Excludes the inherent `32 / 65,536` (`0.048828125%`, ~`0.049%`) RFC 1950 vs RFC 1951 2-byte magic-header prefix ambiguity via `_is_ambiguous_rfc1950_prefix` *(percentage corrected from `<0.2%` in Phase F.1.6 per F1.4-02)*.
2. `test_hypothesis_encoding_depth_boundary_and_layered_accounting` (`L1359`, `60` examples, `1..8` layers): enforces acceptance + exact length at `<= 4` layers and pre-body rejection (`yielded_chunk_count == 0`) at `> 4` layers -> **PASSED**.
3. `test_hypothesis_cumulative_intermediate_budget_accounting` (`L1400`, `40` examples, arbitrary chunks of `deflate, gzip` exceeding `MAX_INTERMEDIATE_DECOMPRESSED_BYTES`): enforces `exc.size_bytes == MAX_INTERMEDIATE_DECOMPRESSED_BYTES + 1`, partial chunk reads, and stream closure -> **PASSED**.
4. `test_hypothesis_arbitrary_corrupt_streams_fail_safely` (`L1430`, `50` examples, arbitrary `st.binary(1..4096)` under `gzip`/`deflate`): only `_MalformedEncodingError`, `_ResponseTooLargeError`, or valid bounded size `<= MAX_RESPONSE_BYTES`, with `stream.closed is True` -> **PASSED**.

*(Note: `schemathesis 4.35.3` remains deferred because it fuzzes ASGI/OpenAPI server routes rather than outbound client decompression streams.)*

---

## 12. Static Analysis & Dependency Advisory Triage

### Static Analysis (After Final Edit)
- **Ruff (`0.17.7`):** `ruff check --no-cache backend` -> `All checks passed!` (`EXIT=0`).
- **Bandit (`1.9.4`):**
  - `bandit -r backend/app/execution` (`436` LoC) -> **`No issues identified.`** (`0` Low, `0` Medium, `0` High, `EXIT=0`). **`B101` resolved.**
  - `bandit -r backend/app/execution backend/tests/test_execution_streaming.py` (`1,663` LoC) -> `188` Low issues (`186` `B101:assert_used` pytest assertions + `B404`/`B603` on the static `[sys.executable, "-O", "-c", ...]` verification test inside `test_execution_streaming.py`), `0` Medium, `0` High (`EXIT=1`).
- **Semgrep (`1.189.0`, `--metrics=off --config p/python --config p/security-audit`):**
  - `backend/app/execution` (`4` git-tracked files, `200` rules): **0 findings** (`EXIT=0`).
  - `backend/tests/test_execution_streaming.py` (`--no-git-ignore`, `200` rules): **0 findings** (`EXIT=0`).
- **CodeRabbit MCP:** Checked once via `coderabbit_coderabbit:connection_status` -> returned `oauth2: "invalid_grant" "Reconnect CodeRabbit."` (unavailable/blocked; not retried).

### Fresh `pip-audit` Scan & Dependency Triage (No Packages Modified)

Fresh run (`pip-audit -r <frozen-reqs> --no-deps`, `EXIT=1`, `api-monitor-backend 0.1.0` skipped as non-PyPI) reported the exact same `19` known advisories across `3` packages as F1.2 (`httpx 0.28.1`, `httpcore 1.0.9`, `h11`, `anyio`, and `zlib` remain clean):

| Package & Version | Advisory IDs (Fix Version) | Direct vs. Transitive | Project Usage | Architectural Relevance | Recommended Action |
|---|---|---|---|---|---|
| `pyjwt 2.13.0` | `PYSEC-2026-4140`..`4152`, `PYSEC-2026-4183`, `GHSA-pxh4-856f-4h89` (fix `2.14.0` / `2.15.0`) | **Direct** (`PyJWT>=2.10,<3` in `backend/pyproject.toml`; optional extra in `redis`) | Used directly in `backend/app/core/security.py:25,30` (`HS256` `jwt.encode`/`jwt.decode` with explicit `algorithms=[ALGORITHM]`). | Relevant to API authentication (`security.py`), not to the outbound `execution/` probe path. Fixed `HS256` algorithm list limits algorithm-confusion surface, though `PYSEC-2026-*` / `GHSA-pxh4-856f-4h89` should still be inspected against release notes. | Schedule targeted upgrade to `PyJWT>=2.15.0` in a dedicated dependency-hygiene change + auth regression run. |
| `certifi 2026.7.22` | `PYSEC-2026-4320` (reported twice under `--no-deps`; fix `2026.10.18`) | **Transitive** (`httpx 0.28.1` / `httpcore 1.0.9`) | Supplies root CA bundle for TLS verification in `create_ssl_context(verify=True)` (`transport.py:52`). | Relevant to HTTPS monitor probe TLS trust store (`PinnedAsyncTransport`). | Update `certifi>=2026.10.18` in lock/venv during dependency maintenance. |
| `dnspython 2.8.0` | `CVE-2026-114605` (fix `2.9.0`), `CVE-2026-128089` (fix `2.9.2`) | **Transitive** (`email-validator 2.3.0`) | **Not** imported in `backend/app/`; SSRF validation (`destination.py`) uses stdlib `socket.getaddrinfo`, while `email-validator` uses `dnspython` only when email MX deliverability checks are invoked. | Low/indirect relevance to `execution/`; check `email-validator` usage if MX deliverability validation is enabled on signup. | Upgrade `dnspython>=2.9.2` in the same dependency-hygiene PR. |

---

## 13. Remaining Limitations

1. **Single-layer compressed empty-member CPU floor:** Within `1` layer, up to `MAX_RAW_RESPONSE_BYTES` (`1,114,112 B`) of concatenated 20-byte empty gzip members (`~55k` `zlib.decompressobj` instances) executes synchronously when chunked at HTTP/1.1 read sizes (`~0.12 s`–`0.39 s` depending on chunking/hardware), which is bounded but not zero-cost. *(Note: Phase F.1.4 showed a synthetic single-chunk `1,114,100 B` payload had quadratic `unused_data` copying taking `~5.462 s`; Phase F.1.6 remediates this via `STREAM_CHUNK_BYTES` window slicing.)*
2. **RFC 1950 vs. RFC 1951 2-byte prefix ambiguity:** If an HTTP server sends misconfigured raw `Content-Encoding: deflate` whose first two compressed bytes coincidentally satisfy `((b0 & 0x0F) == 8) and ((b0 >> 4) <= 7) and ((b0 * 256 + b1) % 31 == 0) and (b1 & 0x20 == 0)` (`32 / 65,536 = 0.048828125%`, ~`0.049%` for uniform two-byte prefixes; corrected from `~0.2%` per F1.4-02), probing byte `[0:2]` selects wrapped zlib per RFC 9110 and fails rather than risking silent corruption or arbitrary fallback on malformed wrapped streams. Because this is an inherent two-byte prefix ambiguity between RFC 1950 and RFC 1951 rather than an invariant distinguishing every raw-deflate stream, the documented wrapped-zlib-first fallback policy is preserved.
3. **Mock prebuffered `_content` shortcut (`engine.py:258-266`):** `httpx.Response(content=...)` test doubles still measure `len(response._content)` without decoding (header encoding validation at `L259` still runs first); real `httpcore` streaming never sets `_content`.

---

## 14. Git Preservation & Safety Verification

- **Before Phase F.1.3:** Branch `main`, HEAD `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`, `0` staged files, `52` `git status --short` entries (`engine.py` modified, `transport.py` clean, `test_execution_streaming.py` untracked, `docs/PHASE_F1_2_DECOMPRESSION_SECURITY_REVIEW.md` untracked).
- **After Phase F.1.3 report creation:** Branch `main`, HEAD `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`, `0` staged files, `54` `git status --short` entries (+`M backend/app/execution/transport.py` and `?? docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md`), tracked execution diff:
  - `backend/app/execution/engine.py | 309 +++++++++++++++++++++++++++++++++++--`
  - `backend/app/execution/transport.py | 5 +-`
- **Database / Infrastructure Safety:** PostgreSQL ports `5432`, `5433`, `5434` were never accessed; no migrations, Docker/Redis changes, `.env` changes, dependency installs, or `git add`/`commit`/`push`/`reset`/`checkout` commands were executed.
