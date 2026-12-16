# Phase F.1.6 — Decompression Hardening and Evidence Correction Report

**Project:** PulseWatch / API Monitoring SaaS  
**Repository:** `C:\Users\Evaan\OneDrive\Desktop\api-monitor`  
**Date:** 2026-12-13  
**Git Branch / HEAD:** `main` / `1c5f57d049861b4914c7d41510ad4fe9f6770dfe`  
**Final Verdict:** **COMPLETE**

---

## 1. Executive Summary

Resolved the two remaining low-severity Phase F.1.4 audit findings without weakening any Phase F.1.3 security invariant or modifying dependencies or infrastructure:

- **F1.4-01 (Quadratic `unused_data` copying):** Bounded `_BoundedZlibDecoder.iter_decoded()` in [engine.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py#L109-L146) to slice pending input in fixed `STREAM_CHUNK_BYTES` (`16,384` B) windows. On the synthetic `55,705`-member (`1,114,100` B) single-chunk empty-gzip reproduction, uninstrumented wall-clock time fell from **`5.7890 s`** (with tracemalloc baseline; `5.462 s` in F.1.4) to **`0.2775 s`**, and `tracemalloc` peak Python allocation dropped **`21.9x`** from **`2,290,592 B` (`2,236.9 KiB`)** to **`104,706 B` (`102.3 KiB`)** — remaining flat across `10k`, `20k`, `40k`, and `55.7k` members.
- **F1.4-02 (Documentation inaccuracies):** Corrected [PHASE_F1_3_DECOMPRESSION_REMEDIATION.md](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md) to reflect exact RFC 1950 / RFC 1951 prefix ambiguity (`32 / 65,536 = 0.048828125%`, ~`0.049%`) and exact four-layer `1 MiB` incompressible framing behavior (`compresslevel=0` stored framing `1,048,988 B <= MAX_RAW_RESPONSE_BYTES` succeeds, whereas `compresslevel=1` `1,358,811 B > MAX_RAW_RESPONSE_BYTES` exceeds the raw wire limit).
- **Verification:** `98 passed, 1 warning in 20.13s` (`58` in `test_execution_streaming.py`, `25` in `test_destination_security.py`, `6` in `test_worker_reliability.py`, `9` in `test_dependency_security_regression.py`), `4 passed` Hypothesis property tests in `20.04s`, clean `ruff check`, clean `compileall`, clean `pip check`, and all `certifi`/`PyJWT`/`dnspython` versions preserved.

---

## 2. Original F1.4-01 Reproduction

Reproduced directly against pre-fix [engine.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py) (`SHA-256: F744A70F1F254EAC765EAE1F4BB9EFD29575ADA54446F1461D6719E35EC1C6DE`) using `55,705` concatenated 20-byte empty gzip members (`gzip.compress(b"", compresslevel=9) * 55_705` = `1,114,100 B <= MAX_RAW_RESPONSE_BYTES` `1,114,112 B`):

| Chunking Pattern (Pre-Fix Baseline, `tracemalloc` active) | Elapsed Time | Decoded Bytes | Peak Python Allocation |
|---|---:|---:|---:|
| `16 KiB` chunks | `0.4423 s` | `0` | `104,978 B` (`102.5 KiB`) |
| `64 KiB` chunks (HTTP/1.1 `READ_NUM_BYTES`) | `0.9204 s` | `0` | `193,544 B` (`189.0 KiB`) |
| **Single `1,114,100 B` synthetic chunk** | **`5.7890 s`** | `0` | **`2,290,592 B` (`2,236.9 KiB`)** |

---

## 3. Root-Cause Analysis

In pre-fix `_BoundedZlibDecoder.iter_decoded()`:

```python
pending = data
while pending:
    out = self._decompressor.decompress(pending, max_length=limit)
    ...
    if self._decompressor.eof:
        if self._is_gzip and self._decompressor.unused_data:
            pending = self._decompressor.unused_data
            self._decompressor = zlib.decompressobj(self._wbits)
            continue
```

When a large single chunk of length $N$ containing many short gzip members of length $m$ ($m = 20$) was passed directly to `zlib.Decompress.decompress(pending)`, each member completion copied all remaining unconsumed bytes ($N - k m$) into a new `bytes` object exposed by `unused_data`. Across $K = N / m = 55,705$ members, CPython/zlib allocated and copied:

$$\sum_{k=1}^{K-1} (N - k \cdot m) \approx \frac{N^2}{2m} \approx 31\text{ GB of redundant copying}$$

alongside `2.24 MiB` peak Python heap retention for dual full-buffer copies (`pending` + `unused_data`). While production `PinnedAsyncTransport` uses HTTP/1.1 with bounded `64 KiB` `httpcore` reads (`http2=False`), decoder complexity itself depended on transport chunk sizes rather than holding an internal upper bound.

---

## 4. Implementation Details

Updated `_BoundedZlibDecoder.iter_decoded()` in [engine.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/app/execution/engine.py#L109-L146):

- Iterates `pending` in fixed `STREAM_CHUNK_BYTES` (`16,384` B) windows via `for start in range(0, len(pending), STREAM_CHUNK_BYTES):` -> `window = pending[start : start + STREAM_CHUNK_BYTES]`.
- Preserves exact state transitions across window and chunk boundaries:
  - Before calling `decompress(window, max_length=limit)` when `window` is non-empty, checks `if self._decompressor.eof:`:
    - If `self._is_gzip`: resets `self._decompressor = zlib.decompressobj(self._wbits)` immediately without forcing an extra copy of `window` through `unused_data`.
    - If `not self._is_gzip` (`deflate`): raises `_MalformedEncodingError("Unexpected trailing bytes after compressed stream")`.
  - Leaves `self._decompressor.eof == True` intact when a window ends cleanly at EOF with no further trailing bytes so `finalize()` (`engine.py:148-156`) continues validating clean stream completion vs. truncated streams.
  - Continues processing intra-window `unused_data` (gzip multi-member) and `unconsumed_tail` identically, keeping `_resolve_deflate_header()` (`engine.py:57-88`), `_drain_decoder_pipeline()` (`engine.py:196-254`), and `_finalize_decoder_pipeline()` completely iterative without recursion or queues.

---

## 5. Complexity Characteristics

- **Algorithmic bound:** For an incoming chunk of length $N$ partitioned into $\lceil N / W \rceil$ windows of bounded size $W \le \text{STREAM\_CHUNK\_BYTES} = 16,384\text{ B}$ and minimum gzip member length $m$ ($m \ge 18\text{ B}$ per RFC 1952):
  - Peak single `unused_data` or `unconsumed_tail` allocation inside any iteration is strictly bounded by $\le W = 16,384\text{ B}$, independent of $N$.
  - Within any single window, at most $\lfloor W / m \rfloor \le 910$ member resets occur, bounding intra-window `unused_data` copying by the constant $\le W^2 / (2m)$ (~$7.4\text{ MB}$ worst-case at $W = 16\text{ KiB}, m = 18$).
  - Summing across $\lceil N / W \rceil$ windows yields total work $O\!\left(\frac{N}{W} \cdot \frac{W^2}{m}\right) = O\!\left(\frac{W}{m} N\right) = O(N)$ for fixed constant window size $W = 16,384\text{ B}$.
- **Empirical scaling verification:** Measured uninstrumented single-chunk times across increasing member counts (`10k`, `20k`, `40k`, `55,705` members) confirm linear growth and constant `~102 KiB` peak traced Python allocation across all sizes.

---

## 6. Before-and-After Benchmark Results & 7. Memory / CPU Measurements

All measurements run on Python `3.14.6` (`55,705` x 20-byte empty gzip members, `1,114,100` wire bytes, `0` intermediate bytes, `0` decoded bytes):

| Scenario | Pre-Fix Time (`tracemalloc` ON) | Pre-Fix Peak (`tracemalloc`) | Post-Fix Time (`tracemalloc` ON) | Post-Fix Peak (`tracemalloc`) | Post-Fix Wall Time (`tracemalloc` OFF) |
|---|---:|---:|---:|---:|---:|
| `16 KiB` chunks | `0.4423 s` | `104,978 B` (`102.5 KiB`) | `1.1194 s` | `105,006 B` (`102.5 KiB`) | `0.2114 s` |
| `64 KiB` chunks | `0.9204 s` | `193,544 B` (`189.0 KiB`) | `0.9684 s` | `104,746 B` (`102.3 KiB`) | `0.2946 s` |
| **Single `1,114,100 B` chunk** | **`5.7890 s`** | **`2,290,592 B` (`2,236.9 KiB`)** | **`1.0922 s`** | **`104,706 B` (`102.3 KiB`)** | **`0.2775 s`** |

Scaling check on single-chunk input (`10k` / `20k` / `40k` members):
- With `tracemalloc` ON: `0.1923 s` (`104,658 B`) -> `0.3753 s` (`104,618 B`) -> `0.7563 s` (`104,578 B`).
- Uninstrumented wall-clock (`tracemalloc` OFF): `0.0633 s` -> `0.1154 s` -> `0.1927 s` (`55,705` = `0.2775 s`).

---

## 8–11. Concatenated Gzip, Chunk Equivalence, Budget, and Cancellation Verification

Added `11` new test invocations (`9` test functions/parametrizations) in [test_execution_streaming.py](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/backend/tests/test_execution_streaming.py):

- **Single, two-member, and 2,500-member concatenated gzip equivalence:** `test_single_and_two_concatenated_gzip_members_chunk_equivalence` and `test_thousands_of_concatenated_empty_gzip_members_chunk_equivalence` verify identical `response_size_bytes`, status `SUCCEEDED`, and `stream.closed is True` across single-chunk, `16 KiB`, `16 B`, and `1 B` chunk splits.
- **Single-chunk F1.4 regression bound:** `test_f14_single_large_chunk_concatenated_empty_gzip_bounds_memory_and_time` checks `55,705` members in single-chunk vs. `16 KiB` chunks (`peak <= 512 KiB`, `wall < 2.0 s`, `response_size_bytes == 0`, `stream.closed is True`).
- **Processing-window boundary transitions:** Parametrized `test_gzip_member_boundaries_around_processing_window` tests `member1` wire sizes of **`16,383` (`W - 1`)**, **`16,384` (`W`)**, and **`16,385` (`W + 1`)** concatenated with `member2`, across single-chunk, `16 KiB` chunks, and `1 B` chunks.
- **Malformed/truncated trailing data:** `test_valid_gzip_followed_by_malformed_or_truncated_trailing_data` verifies valid gzip + `b"corrupt-trailing-bytes"` and valid gzip + `b"\x1f"` (including exact `16,384 B` member boundary) fail as `HTTP_ERROR` and close the stream.
- **Exact & over-budget raw/intermediate/decoded verification:**
  - `test_concatenated_gzip_exact_and_over_final_decoded_budget`: accepts two gzip members summing to exact `MAX_RESPONSE_BYTES` (`1,048,576 B`) and rejects `MAX_RESPONSE_BYTES + 1` early (`RESPONSE_TOO_LARGE`, stopping at chunk `2` before consuming unreachable tail, `stream.closed is True`).
  - `test_concatenated_gzip_intermediate_budget_exceeded`: rejects multi-member `"gzip, gzip"` exceeding `MAX_INTERMEDIATE_DECOMPRESSED_BYTES` (`3,342,336 B`) at `3,342,337 B` across both single-chunk and streamed delivery.
  - `test_four_layer_incompressible_stored_vs_compressed_framing`: verifies 4-layer `1 MiB` random payload succeeds with `compresslevel=0` (`<= MAX_RAW_RESPONSE_BYTES`) and fails `_ResponseTooLargeError` with `compresslevel=1` (`> MAX_RAW_RESPONSE_BYTES`).
- **Async cancellation closure:** `test_response_stream_closed_on_async_cancellation` cancels `run_http_check()` mid-stream while waiting on the next chunk and asserts `stream.closed is True`.

---

## 12. Documentation Corrections (Finding F1.4-02)

Applied targeted, structure-preserving corrections to [PHASE_F1_3_DECOMPRESSION_REMEDIATION.md](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md):
1. **RFC 1950 / RFC 1951 2-byte prefix ambiguity (`L155`, `L191`):** Replaced `<0.2%` / `~0.2%` with **`32 / 65,536 = 0.048828125%` (`~0.049%`)**, explicitly noting it is an inherent 2-byte prefix ambiguity between RFC 1950 and RFC 1951 (not a guarantee that every raw-deflate stream is distinguishable), while preserving the wrapped-zlib-first policy.
2. **4-layer incompressible `1 MiB` payload framing (`L69`):** Clarified that stored framing (`compresslevel=0`) produces `1,048,988 B <= MAX_RAW_RESPONSE_BYTES` (`3,146,346 B` / `~3.001 MiB` across the 3 intermediate stages) and succeeds, whereas `compresslevel=1` expands incompressible data to `1,358,811 B > MAX_RAW_RESPONSE_BYTES` and is rejected at the raw limit.
3. **Limitation cross-reference (`L190`):** Preserved historical `~0.12 s` HTTP/1.1 timing note while adding F.1.4 single-chunk quadratic observation and F.1.6 windowing fix cross-reference without deleting limitations.

---

## 13. Full Test and Static-Analysis Results

- **DB-independent pytest suites (`.venv`):**
  `.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -v backend/tests/test_execution_streaming.py backend/tests/test_destination_security.py backend/tests/test_worker_reliability.py backend/tests/test_dependency_security_regression.py`
  -> **`98 passed, 1 warning in 20.13s`** (`EXIT=0`; `58` in `test_execution_streaming.py`, `25` in `test_destination_security.py`, `6` in `test_worker_reliability.py`, `9` in `test_dependency_security_regression.py`; pre-existing `StarletteDeprecationWarning` on `fastapi/testclient.py:1`).
- **Hypothesis property-based suite (`security-tools-venv`):**
  `& C:\Users\Evaan\.local\share\security-tools-venv\Scripts\python.exe -m pytest -p no:cacheprovider -v backend/tests/test_execution_streaming.py -k "hypothesis"` (`PYTHONPATH` set to `backend;.venv\Lib\site-packages`)
  -> **`4 passed, 58 deselected in 20.04s`** (`EXIT=0`).
- **Ruff:** `.\.venv\Scripts\python.exe -m ruff check --no-cache backend` -> **`All checks passed!`** (`EXIT=0`).
- **Syntax / bytecode check:** `.\.venv\Scripts\python.exe -m compileall -q backend/app backend/tests` -> **`EXIT=0`**.
- **Dependency consistency:** `.\.venv\Scripts\python.exe -m pip check` -> **`No broken requirements found.`** (`EXIT=0`).
- **Database-dependent tests:** Not executed (`test_dashboard_projection.py`, `test_incident_lifecycle.py`, `test_outbox_reliability.py`, `test_phase_b_monitoring_intelligence.py`, `test_phase_d_operational.py`, `test_tenant_isolation.py`, `test_test_isolation_safety.py`; PostgreSQL ports `5432`, `5433`, `5434` untouched).

---

## 14. Installed Dependency Versions (Before vs. After Phase F.1.6)

| Package | Before F.1.6 | After F.1.6 | Changed? |
|---|---:|---:|---|
| `certifi` | `2026.11.20` | `2026.11.20` | No |
| `PyJWT` | `2.15.1` | `2.15.1` | No |
| `dnspython` | `2.9.2` | `2.9.2` | No |

No packages were installed, upgraded, downgraded, or removed; `backend/pyproject.toml` was untouched.

---

## 15. Skills Actually Used

| Skill | Path | Contribution |
|---|---|---|
| `investigate-first` | `C:\Users\Evaan\.agents\skills\investigate-first\SKILL.md` | Reproduced `unused_data` quadratic behavior and measured `compresslevel=0` vs. `1` 4-layer byte counts before editing, and diagnosed `_gzip_chunks` vs. wire-slicing mismatch in new tests. |
| `surgical-patch` | `C:\Users\Evaan\.agents\skills\surgical-patch\SKILL.md` | Scoped the fix strictly to `_BoundedZlibDecoder.iter_decoded()` (`engine.py:109-146`) without altering pipeline architecture or constants. |
| `safe-refactor` | `C:\Users\Evaan\.agents\skills\safe-refactor\SKILL.md` | Preserved `_resolve_deflate_header`, `_drain_decoder_pipeline`, `finalize()`, and `EOF` semantics for single/multi-member gzip and deflate. |
| `property-based-testing` | `C:\Users\Evaan\.agents\skills\property-based-testing\SKILL.md` | Verified chunk-boundary equivalence, encoding depth, cumulative intermediate budget, and arbitrary corrupt stream invariants via all 4 Hypothesis `@given` suites. |
| `post-patch-validation` | `C:\Users\Evaan\.agents\skills\post-patch-validation\SKILL.md` | Enforced baseline-vs.-patched benchmark comparison with identical inputs plus adversarial edge cases (`W - 1`, `W`, `W + 1`, `trailing \x1f`, async cancellation). |
| `verify-and-stop` | `C:\Users\Evaan\.agents\skills\verify-and-stop\SKILL.md` | Bounded final checks to DB-free pytest, Hypothesis, Ruff, `compileall`, `pip check`, and stopped without touching DBs or Phase F.2 work. |

---

## 16. Tools Unavailable or Blocked

- **PostgreSQL ports `5432`, `5433`, `5434` / Redis / Celery / Docker:** Untouched per Section 7 rules.
- **`uv`:** Not installed on host.

---

## 17. Exact Git Delta and Preservation Evidence

- **Branch / HEAD:** `main` / `1c5f57d049861b4914c7d41510ad4fe9f6770dfe` (unchanged).
- **Staged files:** `0`.
- **Target File SHA-256 Hashes (Before -> After F.1.6):**
  - `backend/app/execution/engine.py`:
    - Before: `F744A70F1F254EAC765EAE1F4BB9EFD29575ADA54446F1461D6719E35EC1C6DE`
    - After:  `C42DD37D04BD1A47E7804B0924089924F81EBD4AA0D73B9B409D43B79E384F5E`
  - `backend/tests/test_execution_streaming.py`:
    - Before: `5DD397F5E63F7CEAF8EBAC5DCCDC553A9687EF97FD588E538F7EE54C7FDA0FAF`
    - After:  `312387925CFDD2351A90865A60637D2931AF3DF29925A213F935B2B205E9F45C`
  - `docs/PHASE_F1_3_DECOMPRESSION_REMEDIATION.md`:
    - Before: `7A77378DCD047262DA31F4806167517AC30B56351F4FAACD520D7DA813FC8024`
    - After:  `A83B11040409BE8AF06F73E52643D1355BF61831CF45BA269E2562CCC37C8B7D`
- **Newly created file:** [docs/PHASE_F1_6_DECOMPRESSION_HARDENING.md](file:///C:/Users/Evaan/OneDrive/Desktop/api-monitor/docs/PHASE_F1_6_DECOMPRESSION_HARDENING.md).
- All pre-existing working-tree changes, untracked files, `.env`, and dependency upgrades from F.1.5.1 remain preserved.

---

## 18. Remaining Limitations

1. **Intra-window empty-member CPU floor (`~0.21–0.28 s`):** Up to `MAX_RAW_RESPONSE_BYTES` (`~55.7k` 20-byte empty gzip members) still executes `~55.7k` `zlib.decompressobj` creations in `~0.28 s` synchronously on the worker event loop; bounded linearly in $N$ without quadratic copying, not zero-cost.
2. **RFC 1950 vs. RFC 1951 2-byte prefix ambiguity (`32 / 65,536 = 0.048828125%`):** Preserved wrapped-zlib-first fallback policy when arbitrary raw deflate data starts with a valid RFC 1950 `(CMF, FLG)` pair.
3. **Database-dependent integration tests (`171` tests):** Not run during F.1.6 because this phase required no DB access and touched only the outbound decompression decoder/tests/docs.
