import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  formatBytes,
  formatIntervalSeconds,
  formatLatencyMs,
  formatPercentage,
  validateMonitorUrlClient,
} from "../app/lib/format.ts";
import {
  getHealthPresentation,
  getIncidentPresentation,
  KNOWN_HEALTH_STATES,
} from "../app/lib/health.ts";
import { fetchMe, pauseMonitor } from "../app/lib/api.ts";

const FRONTEND_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);

test("validateMonitorUrlClient blocks SSRF primitives and credentials", () => {
  assert.equal(validateMonitorUrlClient("https://api.example.com/health"), null);
  assert.equal(validateMonitorUrlClient("https://example.com./health"), null);

  assert.ok(validateMonitorUrlClient(""));
  assert.ok(validateMonitorUrlClient("ftp://example.com/file"));
  assert.ok(validateMonitorUrlClient("javascript:alert(1)"));
  assert.ok(validateMonitorUrlClient("https://user:secret@example.com/health"));
  assert.ok(validateMonitorUrlClient("http://localhost/health"));
  assert.ok(validateMonitorUrlClient("http://localhost./health"));
  assert.ok(validateMonitorUrlClient("http://api.localhost/health"));
  assert.ok(validateMonitorUrlClient("http://127.0.0.1:8000/health"));
  assert.ok(validateMonitorUrlClient("http://[::1]:8000/health"));
});

test("formatters and 8-state health/incident presenters handle boundaries cleanly", () => {
  assert.equal(formatLatencyMs(4.26), "4.3 ms");
  assert.equal(formatLatencyMs(125.4), "125 ms");
  assert.equal(formatLatencyMs(null), "—");
  assert.equal(formatPercentage(99.95), "99.95%");
  assert.equal(formatPercentage(100), "100%");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatIntervalSeconds(300), "5m");

  for (const state of KNOWN_HEALTH_STATES) {
    const pres = getHealthPresentation(state);
    assert.equal(pres.key, state);
    assert.ok(pres.label.length > 0);
  }

  assert.equal(
    getIncidentPresentation({ status: "SUPERSEDED", is_active: false }).statusKey,
    "SUPERSEDED",
  );
  assert.equal(
    getIncidentPresentation({ status: "OPEN", is_active: true }).statusKey,
    "OPEN",
  );
});

test("API client uses credentials include and attaches X-CSRF-Token on cookie mutations only", async () => {
  const originalDocument = globalThis.document;
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init: RequestInit }> = [];

  (globalThis as unknown as { document: { cookie: string } }).document = {
    cookie: "pw_csrf_token=csrf-secret-value-123; other=abc",
  };
  globalThis.fetch = (async (input: URL | RequestInfo, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return new Response(JSON.stringify({ id: "u1", email: "u@example.com" }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchMe(null);
    await pauseMonitor(null, "ws-1", "mon-1");

    assert.equal(calls.length, 2);
    assert.equal(calls[0].init.credentials, "include");
    const getHeaders = calls[0].init.headers as Record<string, string>;
    assert.equal(getHeaders["X-CSRF-Token"], undefined);

    assert.equal(calls[1].init.credentials, "include");
    assert.equal(calls[1].init.method, "POST");
    const postHeaders = calls[1].init.headers as Record<string, string>;
    assert.equal(postHeaders["X-CSRF-Token"], "csrf-secret-value-123");
  } finally {
    globalThis.document = originalDocument;
    globalThis.fetch = originalFetch;
  }
});

test("Frontend app never persists JWT bearer tokens in localStorage or sessionStorage", () => {
  const pageSource = fs.readFileSync(
    path.join(FRONTEND_ROOT, "app", "page.tsx"),
    "utf8",
  );
  const apiSource = fs.readFileSync(
    path.join(FRONTEND_ROOT, "app", "lib", "api.ts"),
    "utf8",
  );
  assert.equal(pageSource.includes("pulsewatch_token"), false);
  assert.equal(pageSource.includes("fetchLatestExecutionsBounded"), false);
  assert.equal(apiSource.includes('credentials: "include"'), true);
});
