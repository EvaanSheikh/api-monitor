import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { ApiError, fetchAllMonitors, logout } from "../app/lib/api.ts";
import { getHealthPresentation } from "../app/lib/health.ts";
import { filterAndSortMonitors } from "../app/lib/monitors.ts";
import type { MonitorResponse } from "../app/lib/types.ts";

const FRONTEND_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);

function makeMonitor(index: number, overrides: Partial<MonitorResponse> = {}): MonitorResponse {
  const padded = String(index).padStart(3, "0");
  return {
    id: `mon-${padded}`,
    workspace_id: "ws-1",
    name: `Endpoint ${padded}`,
    url: `https://api-${padded}.example.com/health`,
    method: index % 2 === 0 ? "GET" : "HEAD",
    interval_seconds: 60 + index,
    timeout_seconds: 10,
    expected_status_code: 200,
    is_active: true,
    next_check_at: "2026-12-13T10:00:00Z",
    config_version: 1,
    lifecycle_version: 1,
    health_state: index % 5 === 0 ? "DOWN" : "OPERATIONAL",
    health_reason: "healthy_probe",
    adaptive_state: "STABLE",
    adaptive_reason: "stable_success",
    adaptive_interval_seconds: 60 + index,
    latest_execution: null,
    ...overrides,
  };
}

function mockPaginatedMonitorServer(dataset: MonitorResponse[], options: {
  failOnOffset?: number;
  injectDuplicateAtSecondPage?: boolean;
  onRequest?: (offset: number, limit: number) => void;
} = {}) {
  const originalFetch = globalThis.fetch;
  let inFlight = 0;
  let maxConcurrent = 0;
  const requests: Array<{ limit: number; offset: number }> = [];

  globalThis.fetch = (async (input: URL | RequestInfo, init?: RequestInit) => {
    inFlight += 1;
    maxConcurrent = Math.max(maxConcurrent, inFlight);
    try {
      if (init?.signal?.aborted) {
        throw init.signal.reason ?? new DOMException("Aborted", "AbortError");
      }
      const url = new URL(String(input));
      const limit = Number(url.searchParams.get("limit") ?? "50");
      const offset = Number(url.searchParams.get("offset") ?? "0");
      requests.push({ limit, offset });
      options.onRequest?.(offset, limit);

      await new Promise((resolve) => setTimeout(resolve, 2));

      if (init?.signal?.aborted) {
        throw init.signal.reason ?? new DOMException("Aborted", "AbortError");
      }

      if (options.failOnOffset !== undefined && offset === options.failOnOffset) {
        return new Response(JSON.stringify({ detail: "Upstream error" }), {
          status: 500,
          headers: { "content-type": "application/json" },
        });
      }

      let slice = dataset.slice(offset, offset + limit);
      if (options.injectDuplicateAtSecondPage && offset === limit && offset > 0) {
        const dup = dataset[offset - 1];
        if (dup) {
          slice = [dup, ...slice];
        }
      }

      return new Response(JSON.stringify(slice), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    } finally {
      inFlight -= 1;
    }
  }) as typeof fetch;

  return {
    requests,
    getMaxConcurrent: () => maxConcurrent,
    restore: () => {
      globalThis.fetch = originalFetch;
    },
  };
}

for (const count of [0, 1, 50, 51, 100, 125]) {
  test(`fetchAllMonitors retrieves all ${count} monitors sequentially without truncation`, async () => {
    const dataset = Array.from({ length: count }, (_, idx) => makeMonitor(idx));
    const harness = mockPaginatedMonitorServer(dataset);
    try {
      const result = await fetchAllMonitors(null, "ws-1");
      assert.equal(result.length, count);
      assert.deepEqual(
        result.map((m) => m.id),
        dataset.map((m) => m.id),
      );
      assert.equal(harness.getMaxConcurrent(), 1);
      const expectedRequests = Math.floor(count / 50) + 1;
      assert.equal(harness.requests.length, expectedRequests);
    } finally {
      harness.restore();
    }
  });
}

test("fetchAllMonitors propagates second-page failure instead of returning partial monitors", async () => {
  const dataset = Array.from({ length: 75 }, (_, idx) => makeMonitor(idx));
  const harness = mockPaginatedMonitorServer(dataset, { failOnOffset: 50 });
  try {
    await assert.rejects(
      () => fetchAllMonitors(null, "ws-1"),
      (err: unknown) => err instanceof ApiError && err.status === 500,
    );
    assert.equal(harness.requests.length, 2);
  } finally {
    harness.restore();
  }
});

test("fetchAllMonitors deduplicates overlapping monitor IDs across page boundaries", async () => {
  const dataset = Array.from({ length: 65 }, (_, idx) => makeMonitor(idx));
  const harness = mockPaginatedMonitorServer(dataset, {
    injectDuplicateAtSecondPage: true,
  });
  try {
    const result = await fetchAllMonitors(null, "ws-1");
    assert.equal(harness.requests.length, 2);
    assert.equal(result.length, 65);
    assert.equal(new Set(result.map((m) => m.id)).size, 65);
  } finally {
    harness.restore();
  }
});

test("fetchAllMonitors cancels cleanly on abort/refresh and handles deletion mid-pagination", async () => {
  const initialDataset = Array.from({ length: 80 }, (_, idx) => makeMonitor(idx));
  const controller = new AbortController();
  const harness = mockPaginatedMonitorServer(initialDataset, {
    onRequest: (offset) => {
      if (offset === 50) {
        controller.abort(new DOMException("Refresh triggered", "AbortError"));
      }
    },
  });
  try {
    await assert.rejects(
      () => fetchAllMonitors(null, "ws-1", { signal: controller.signal }),
      (err: unknown) => err instanceof DOMException && err.name === "AbortError",
    );
  } finally {
    harness.restore();
  }

  // Subsequent refresh after monitor deletion resolves exact remaining monitors
  const afterDelete = initialDataset.filter((m) => m.id !== "mon-010");
  const harness2 = mockPaginatedMonitorServer(afterDelete);
  try {
    const fresh = await fetchAllMonitors(null, "ws-1");
    assert.equal(fresh.length, 79);
    assert.equal(fresh.some((m) => m.id === "mon-010"), false);
  } finally {
    harness2.restore();
  }
});

test("filterAndSortMonitors works across all fetched pages beyond the first 50 items", async () => {
  const dataset = Array.from({ length: 115 }, (_, idx) => makeMonitor(idx));
  const harness = mockPaginatedMonitorServer(dataset);
  try {
    const allMonitors = await fetchAllMonitors(null, "ws-1");
    const matchingDownHead = filterAndSortMonitors(
      allMonitors,
      {
        searchQuery: "105",
        stateFilter: "DOWN",
        methodFilter: "HEAD",
        sortBy: "name",
      },
      (state) => getHealthPresentation(state).severityRank,
    );
    assert.equal(matchingDownHead.length, 1);
    assert.equal(matchingDownHead[0].id, "mon-105");

    const sortedByInterval = filterAndSortMonitors(
      allMonitors,
      { stateFilter: "ALL", methodFilter: "ALL", sortBy: "interval" },
      (state) => getHealthPresentation(state).severityRank,
    );
    assert.equal(sortedByInterval[0].id, "mon-000");
    assert.equal(sortedByInterval[114].id, "mon-114");
  } finally {
    harness.restore();
  }
});

test("Frontend page wires fetchAllMonitors, preserves server logout failures, and keeps total counts accurate", async () => {
  const pageSource = fs.readFileSync(
    path.join(FRONTEND_ROOT, "app", "page.tsx"),
    "utf8",
  );
  assert.equal(pageSource.includes("fetchAllMonitors("), true);
  assert.equal(
    pageSource.includes("analytics.total_monitors > monitors.length"),
    true,
  );
  assert.equal(
    pageSource.includes("Unable to revoke session on the server"),
    true,
  );

  // Verify logout() propagates 503 failure instead of resolving silently
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({ detail: "Session revocation is temporarily unavailable" }),
      { status: 503, headers: { "content-type": "application/json" } },
    )) as typeof fetch;
  try {
    await assert.rejects(
      () => logout(),
      (err: unknown) => err instanceof ApiError && err.status === 503,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});
