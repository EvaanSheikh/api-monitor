import type {
  AnomalyResponse,
  AuthTokenResponse,
  ExecutionResponse,
  IncidentResponse,
  MonitorAnalyticsResponse,
  MonitorPayload,
  MonitorResponse,
  UserMeResponse,
  WorkspaceAnalyticsResponse,
  WorkspaceResponse,
} from "./types";

function resolveBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_API_URL) {
    return process.env.NEXT_PUBLIC_API_URL;
  }
  if (typeof window !== "undefined" && window.location?.hostname) {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return "http://127.0.0.1:8000";
}

export const API_BASE_URL = `${resolveBaseUrl().replace(/\/+$/, "")}/api/v1`;
const CSRF_COOKIE_NAME = "pw_csrf_token";
let csrfTokenInMemory: string | null = null;

export function clearCsrfToken(): void {
  csrfTokenInMemory = null;
}

function readCookieValue(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) {
    return null;
  }
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    if (key === name) {
      return decodeURIComponent(part.slice(idx + 1).trim());
    }
  }
  return null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly isAuthError: boolean;
  readonly isNetworkError: boolean;

  constructor(
    message: string,
    options: {
      status?: number;
      isNetworkError?: boolean;
      cause?: unknown;
    } = {},
  ) {
    super(message, { cause: options.cause });
    this.name = "ApiError";
    this.status = options.status ?? 0;
    this.isAuthError = this.status === 401;
    this.isNetworkError = Boolean(options.isNetworkError);
  }
}

export function isAbortError(error: unknown): boolean {
  return (
    error instanceof DOMException &&
    (error.name === "AbortError" || error.name === "TimeoutError")
  );
}

function buildCompositeSignal(
  userSignal: AbortSignal | undefined,
  timeoutMs: number,
): { signal: AbortSignal; cleanup: () => void } {
  if (
    typeof AbortSignal !== "undefined" &&
    typeof AbortSignal.timeout === "function"
  ) {
    const timeoutSignal = AbortSignal.timeout(timeoutMs);
    if (userSignal && typeof AbortSignal.any === "function") {
      return {
        signal: AbortSignal.any([userSignal, timeoutSignal]),
        cleanup: () => {},
      };
    }
    if (!userSignal) {
      return { signal: timeoutSignal, cleanup: () => {} };
    }
  }

  const controller = new AbortController();
  const timer = setTimeout(() => {
    controller.abort(new DOMException("Request timed out", "TimeoutError"));
  }, timeoutMs);

  const onUserAbort = () => {
    controller.abort(userSignal?.reason);
  };
  if (userSignal) {
    if (userSignal.aborted) {
      controller.abort(userSignal.reason);
    } else {
      userSignal.addEventListener("abort", onUserAbort, { once: true });
    }
  }

  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      userSignal?.removeEventListener("abort", onUserAbort);
    },
  };
}

function extractApiErrorMessage(payload: unknown, fallbackStatus: number): string {
  if (payload && typeof payload === "object") {
    const record = payload as Record<string, unknown>;
    const detail = record.detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const parts = detail
        .map((item) => {
          if (item && typeof item === "object") {
            const entry = item as Record<string, unknown>;
            const loc = Array.isArray(entry.loc)
              ? entry.loc
                  .filter((part) => part !== "body")
                  .map(String)
                  .join(".")
              : "";
            const msg = typeof entry.msg === "string" ? entry.msg : "";
            return loc && msg ? `${loc}: ${msg}` : msg || loc;
          }
          return typeof item === "string" ? item : "";
        })
        .filter(Boolean);
      if (parts.length > 0) {
        return parts.join("; ");
      }
    }
    if (typeof record.message === "string" && record.message.trim()) {
      return record.message;
    }
  }
  return `Request failed with status ${fallbackStatus}.`;
}

async function requestJson<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "DELETE";
    token?: string | null;
    body?: unknown;
    signal?: AbortSignal;
    timeoutMs?: number;
  } = {},
): Promise<T> {
  const {
    method = "GET",
    token,
    body,
    signal: userSignal,
    timeoutMs = 15_000,
  } = options;

  const { signal, cleanup } = buildCompositeSignal(userSignal, timeoutMs);
  const headers: Record<string, string> = {};
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  } else if (method !== "GET") {
    const csrfToken = csrfTokenInMemory ?? readCookieValue(CSRF_COOKIE_NAME);
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      credentials: "include",
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });

    if (response.status === 204) {
      return undefined as T;
    }

    const contentType = response.headers.get("content-type") ?? "";
    const parsed: unknown = contentType.includes("application/json")
      ? await response.json().catch(() => null)
      : await response.text().catch(() => null);

    if (!response.ok) {
      throw new ApiError(
        extractApiErrorMessage(parsed, response.status),
        { status: response.status },
      );
    }

    return parsed as T;
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    if (isAbortError(error)) {
      throw error;
    }
    throw new ApiError(
      "Unable to reach the PulseWatch API. Verify the backend server is running and CORS/network settings allow requests.",
      { isNetworkError: true, cause: error },
    );
  } finally {
    cleanup();
  }
}

export function login(
  email: string,
  password: string,
  signal?: AbortSignal,
): Promise<AuthTokenResponse> {
  return requestJson<AuthTokenResponse>("/auth/login", {
    method: "POST",
    body: { email, password },
    signal,
  });
}

export function register(
  email: string,
  password: string,
  workspaceName: string,
  signal?: AbortSignal,
): Promise<AuthTokenResponse> {
  return requestJson<AuthTokenResponse>("/auth/register", {
    method: "POST",
    body: {
      email,
      password,
      workspace_name: workspaceName,
    },
    signal,
  });
}

export function logout(
  token?: string | null,
  allSessions = false,
  signal?: AbortSignal,
): Promise<void> {
  const query = allSessions ? "?all_sessions=true" : "";
  return requestJson<void>(`/auth/logout${query}`, {
    method: "POST",
    token,
    signal,
  }).finally(clearCsrfToken);
}

export async function fetchCsrfToken(signal?: AbortSignal): Promise<void> {
  const payload = await requestJson<{ csrf_token: string }>("/auth/csrf", { signal });
  csrfTokenInMemory = payload.csrf_token;
}

export function fetchMe(
  token?: string | null,
  signal?: AbortSignal,
): Promise<UserMeResponse> {
  return requestJson<UserMeResponse>("/auth/me", { token, signal });
}

export function fetchWorkspaces(
  token?: string | null,
  signal?: AbortSignal,
): Promise<WorkspaceResponse[]> {
  return requestJson<WorkspaceResponse[]>("/workspaces", { token, signal });
}

export function createWorkspace(
  token: string | null | undefined,
  name: string,
  signal?: AbortSignal,
): Promise<WorkspaceResponse> {
  return requestJson<WorkspaceResponse>("/workspaces", {
    method: "POST",
    token,
    body: { name },
    signal,
  });
}

const DEFAULT_MONITOR_PAGE_SIZE = 50;
const MAX_MONITOR_PAGE_SIZE = 100;

function dedupeMonitors(monitors: readonly MonitorResponse[]): MonitorResponse[] {
  const seen = new Set<string>();
  const result: MonitorResponse[] = [];
  for (const monitor of monitors) {
    if (seen.has(monitor.id)) {
      continue;
    }
    seen.add(monitor.id);
    result.push(monitor);
  }
  return result;
}

function isAbortSignalLike(value: unknown): value is AbortSignal {
  return (
    Boolean(value) &&
    typeof value === "object" &&
    "aborted" in (value as Record<string, unknown>) &&
    typeof (value as AbortSignal).addEventListener === "function"
  );
}

export function fetchMonitors(
  token: string | null | undefined,
  workspaceId: string,
  paramsOrSignal: { limit?: number; offset?: number } | AbortSignal = {},
  maybeSignal?: AbortSignal,
): Promise<MonitorResponse[]> {
  const params = isAbortSignalLike(paramsOrSignal) ? {} : paramsOrSignal;
  const signal = isAbortSignalLike(paramsOrSignal) ? paramsOrSignal : maybeSignal;

  const search = new URLSearchParams();
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set("offset", String(params.offset));
  }
  const query = search.toString();

  return requestJson<MonitorResponse[]>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors${query ? `?${query}` : ""}`,
    { token, signal },
  );
}

export async function fetchAllMonitors(
  token: string | null | undefined,
  workspaceId: string,
  options: {
    pageSize?: number;
    maxPages?: number;
    signal?: AbortSignal;
  } = {},
): Promise<MonitorResponse[]> {
  const rawPageSize = options.pageSize ?? DEFAULT_MONITOR_PAGE_SIZE;
  const pageSize = Math.max(
    1,
    Math.min(MAX_MONITOR_PAGE_SIZE, Math.floor(rawPageSize)),
  );
  const maxPages = Math.max(1, Math.floor(options.maxPages ?? 200));
  const { signal } = options;

  const collected: MonitorResponse[] = [];
  let offset = 0;

  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    if (signal?.aborted) {
      throw signal.reason instanceof Error
        ? signal.reason
        : new DOMException("The operation was aborted.", "AbortError");
    }

    const page = await fetchMonitors(
      token,
      workspaceId,
      { limit: pageSize, offset },
      signal,
    );

    if (signal?.aborted) {
      throw signal.reason instanceof Error
        ? signal.reason
        : new DOMException("The operation was aborted.", "AbortError");
    }

    collected.push(...page);

    if (page.length < pageSize) {
      break;
    }

    offset += pageSize;
  }

  return dedupeMonitors(collected);
}

export function createMonitor(
  token: string | null | undefined,
  workspaceId: string,
  payload: MonitorPayload,
  signal?: AbortSignal,
): Promise<MonitorResponse> {
  return requestJson<MonitorResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors`,
    { method: "POST", token, body: payload, signal },
  );
}

export function updateMonitor(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  payload: MonitorPayload,
  signal?: AbortSignal,
): Promise<MonitorResponse> {
  return requestJson<MonitorResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}`,
    { method: "PUT", token, body: payload, signal },
  );
}

export function deleteMonitor(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<void> {
  return requestJson<void>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}`,
    { method: "DELETE", token, signal },
  );
}

export function pauseMonitor(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<MonitorResponse> {
  return requestJson<MonitorResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/pause`,
    { method: "POST", token, signal },
  );
}

export function resumeMonitor(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<MonitorResponse> {
  return requestJson<MonitorResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/resume`,
    { method: "POST", token, signal },
  );
}

export function fetchWorkspaceAnalytics(
  token: string | null | undefined,
  workspaceId: string,
  signal?: AbortSignal,
): Promise<WorkspaceAnalyticsResponse> {
  return requestJson<WorkspaceAnalyticsResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/analytics/summary`,
    { token, signal },
  );
}

export function fetchMonitorAnalytics(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<MonitorAnalyticsResponse> {
  return requestJson<MonitorAnalyticsResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/analytics/summary`,
    { token, signal },
  );
}

export function fetchMonitorAnomaly(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<AnomalyResponse> {
  return requestJson<AnomalyResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/analytics/anomaly`,
    { token, signal },
  );
}

export function fetchMonitorExecutions(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<ExecutionResponse[]> {
  const search = new URLSearchParams();
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set("offset", String(params.offset));
  }
  const query = search.toString();
  return requestJson<ExecutionResponse[]>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/executions${query ? `?${query}` : ""}`,
    { token, signal },
  );
}

export function fetchLatestMonitorExecution(
  token: string | null | undefined,
  workspaceId: string,
  monitorId: string,
  signal?: AbortSignal,
): Promise<ExecutionResponse | null> {
  return requestJson<ExecutionResponse | null>(
    `/workspaces/${encodeURIComponent(workspaceId)}/monitors/${encodeURIComponent(monitorId)}/executions/latest`,
    { token, signal },
  );
}

export function fetchIncidents(
  token: string | null | undefined,
  workspaceId: string,
  params: { activeOnly?: boolean; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<IncidentResponse[]> {
  const search = new URLSearchParams();
  if (params.activeOnly !== undefined) {
    search.set("active_only", String(params.activeOnly));
  }
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set("offset", String(params.offset));
  }
  const query = search.toString();
  return requestJson<IncidentResponse[]>(
    `/workspaces/${encodeURIComponent(workspaceId)}/incidents${query ? `?${query}` : ""}`,
    { token, signal },
  );
}
