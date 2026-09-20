"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

const API_V1_URL = `${API_URL}/api/v1`;

type Status = "Operational" | "Down" | "Paused";

type ApiMonitor = {
  id: string;
  workspace_id: string;
  name: string;
  url: string;
  method: string;
  interval_seconds: number;
  timeout_seconds: number;
  expected_status_code: number;
  is_active: boolean;
  next_check_at: string | null;
};

type Workspace = {
  id: string;
  name: string;
};

type Monitor = ApiMonitor & {
  status: Status;
  responseTime: number | null;
  uptime: number | null;
  lastCheck: string;

  latestStatus?: string;
  latestStatusCode?: number | null;
  latestResponseTime?: number | null;
  latestCompletedAt?: string | null;
  nextCheckAt?: string | null;
};

type AuthMode = "login" | "register";

type TelemetryPoint = {
  timestamp: string;
  responseTime: number;
  status: string;
  statusCode: number | null;
};

type MonitorEditData = {
  name: string;
  url: string;
  method: string;
  interval_seconds: number;
  timeout_seconds: number;
  expected_status_code: number;
};

export default function Dashboard() {
  const [token, setToken] = useState<string | null>(null);
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [monitors, setMonitors] = useState<Monitor[]>([]);
  const [telemetryHistory, setTelemetryHistory] =
    useState<Record<string, TelemetryPoint[]>>({});

  const [loading, setLoading] = useState(true);
  const [authOpen, setAuthOpen] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);

  const [page, setPage] = useState<
    "overview" | "monitors" | "incidents" | "analytics"
  >("overview");

  const [backendOnline, setBackendOnline] = useState(false);

  useEffect(() => {
    const savedToken = localStorage.getItem("pulsewatch_token");

    if (savedToken) {
      setToken(savedToken);
    } else {
      setLoading(false);
      setAuthOpen(true);
    }
  }, []);

  useEffect(() => {
    if (!token) return;

    loadWorkspace(token);
  }, [token]);

  /*
   * Refresh latest execution telemetry.
   */
  useEffect(() => {
    if (!token || !workspace || monitors.length === 0) return;

    const workspaceId = workspace.id;

    async function refreshTelemetry() {
      try {
        const results = await Promise.all(
          monitors.map(async (monitor) => {
            try {
              const response = await fetch(
                `${API_V1_URL}/workspaces/${workspaceId}/monitors/${monitor.id}/executions/latest`,
                {
                  headers: {
                    Authorization: `Bearer ${token}`,
                  },
                  cache: "no-store",
                }
              );

              if (!response.ok) {
                return null;
              }

              const execution = await response.json();

              if (!execution) {
                return null;
              }

              return {
                monitorId: monitor.id,
                execution,
              };
            } catch {
              return null;
            }
          })
        );

        const historyUpdates: Record<string, TelemetryPoint> = {};

        const updatedMonitors = monitors.map((monitor) => {
          const result = results.find(
            (item) => item?.monitorId === monitor.id
          );

          if (!result) {
            return monitor;
          }

          const execution = result.execution;

          /*
           * Ignore executions that have not completed yet.
           */
          if (
            execution.status === "QUEUED" ||
            execution.status === "PENDING"
          ) {
            return monitor;
          }

          const responseTime =
            typeof execution.response_time_ms === "number"
              ? execution.response_time_ms
              : null;

          if (
            responseTime !== null &&
            execution.completed_at
          ) {
            historyUpdates[monitor.id] = {
              timestamp: execution.completed_at,
              responseTime,
              status: execution.status,
              statusCode: execution.status_code ?? null,
            };
          }

          return {
            ...monitor,

            status:
              execution.status === "SUCCEEDED"
                ? "Operational"
                : execution.status === "FAILED"
                  ? "Down"
                  : monitor.status,

            latestStatus: execution.status,

            latestStatusCode:
              execution.status_code ?? null,

            latestResponseTime:
              responseTime,

            latestCompletedAt:
              execution.completed_at ?? null,

            responseTime,

            lastCheck: execution.completed_at
              ? new Date(
                  execution.completed_at
                ).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })
              : monitor.lastCheck,
          };
        });

        setMonitors(updatedMonitors);

        /*
         * Keep unique execution observations.
         */
        setTelemetryHistory((current) => {
          const next = {
            ...current,
          };

          for (const [monitorId, point] of Object.entries(
            historyUpdates
          )) {
            const existing = next[monitorId] ?? [];

            const alreadyExists = existing.some(
              (item) =>
                item.timestamp === point.timestamp &&
                item.status === point.status &&
                item.responseTime === point.responseTime
            );

            if (!alreadyExists) {
              next[monitorId] = [
                ...existing,
                point,
              ].slice(-100);
            }
          }

          return next;
        });
      } catch (error) {
        console.error(
          "Telemetry refresh failed:",
          error
        );
      }
    }

    refreshTelemetry();

    const intervalId = setInterval(
      refreshTelemetry,
      5000
    );

    return () => {
      clearInterval(intervalId);
    };
  }, [token, workspace, monitors.length]);

  async function loadWorkspace(accessToken: string) {
    try {
      setLoading(true);

      const response = await fetch(
        `${API_V1_URL}/workspaces`,
        {
          headers: {
            Authorization: `Bearer ${accessToken}`,
          },
          cache: "no-store",
        }
      );

      if (response.status === 401) {
        logout();
        return;
      }

      if (!response.ok) {
        throw new Error("Unable to load workspace.");
      }

      const workspaces =
        (await response.json()) as Workspace[];

      if (!workspaces.length) {
        throw new Error("No workspace found.");
      }

      const selectedWorkspace = workspaces[0];

      setWorkspace(selectedWorkspace);

      await loadMonitors(
        accessToken,
        selectedWorkspace.id
      );

      setBackendOnline(true);
    } catch (error) {
      console.error(error);
      setBackendOnline(false);
    } finally {
      setLoading(false);
    }
  }

  async function loadMonitors(
    accessToken: string,
    workspaceId: string
  ) {
    const response = await fetch(
      `${API_V1_URL}/workspaces/${workspaceId}/monitors`,
      {
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
        cache: "no-store",
      }
    );

    if (!response.ok) {
      throw new Error("Unable to load monitors.");
    }

    const data = (await response.json()) as ApiMonitor[];

    setMonitors(
      data.map((monitor) => ({
        ...monitor,

        status: monitor.is_active
          ? "Operational"
          : "Paused",

        responseTime: null,
        uptime: null,

        lastCheck: monitor.next_check_at
          ? "Scheduled"
          : "Not checked",
      }))
    );
  }

  async function createMonitor(data: {
    name: string;
    url: string;
    interval: number;
    method: "GET" | "HEAD";
    timeout: number;
    expectedStatus: number;
  }) {
    if (!token || !workspace) return;

    const response = await fetch(
      `${API_V1_URL}/workspaces/${workspace.id}/monitors`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },

        body: JSON.stringify({
          name: data.name,
          url: data.url,
          method: data.method,
          interval_seconds: data.interval * 60,
          timeout_seconds: data.timeout,
          expected_status_code: data.expectedStatus,
        }),
      }
    );

    if (!response.ok) {
      const error = await response.text();
      console.error(error);
      alert("Could not create monitor.");
      return;
    }

    const created =
      (await response.json()) as ApiMonitor;

    setMonitors((current) => [
      {
        ...created,
        status: "Operational",
        responseTime: null,
        uptime: null,
        lastCheck: "Waiting for first check",
      },
      ...current,
    ]);

    setModalOpen(false);
    setPage("monitors");
  }

  async function deleteMonitor(monitorId: string) {
    if (!token || !workspace) return;

    const monitor = monitors.find(
      (item) => item.id === monitorId
    );

    if (!monitor) return;

    const confirmed = window.confirm(
      `Delete "${monitor.name}"? This will permanently remove the monitor and its monitoring history.`
    );

    if (!confirmed) return;

    try {
      const response = await fetch(
        `${API_V1_URL}/workspaces/${workspace.id}/monitors/${monitorId}`,
        {
          method: "DELETE",

          headers: {
            Authorization: `Bearer ${token}`,
          },
        }
      );

      if (!response.ok) {
        throw new Error(
          "Failed to delete monitor."
        );
      }

      setMonitors((current) =>
        current.filter(
          (item) => item.id !== monitorId
        )
      );

      setTelemetryHistory((current) => {
        const next = { ...current };

        delete next[monitorId];

        return next;
      });
    } catch (error) {
      console.error(error);
      alert("Unable to delete monitor.");
    }
  }

  async function editMonitor(
    monitorId: string,
    data: MonitorEditData
  ) {
    if (!token || !workspace) return;

    try {
      const response = await fetch(
        `${API_V1_URL}/workspaces/${workspace.id}/monitors/${monitorId}`,
        {
          method: "PUT",

          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },

          body: JSON.stringify(data),
        }
      );

      if (!response.ok) {
        const detail = await response.text();

        throw new Error(
          detail || "Failed to update monitor."
        );
      }

      const updated =
        (await response.json()) as ApiMonitor;

      setMonitors((current) =>
        current.map((item) =>
          item.id === monitorId
            ? {
                ...item,
                ...updated,
                status: item.status,
                responseTime:
                  item.responseTime,
                uptime: item.uptime,
                lastCheck: item.lastCheck,
              }
            : item
        )
      );
    } catch (error) {
      console.error(error);
      alert("Unable to update monitor.");
    }
  }

  async function pauseMonitor(id: string) {
    if (!token || !workspace) return;

    const response = await fetch(
      `${API_V1_URL}/workspaces/${workspace.id}/monitors/${id}/pause`,
      {
        method: "POST",

        headers: {
          Authorization: `Bearer ${token}`,
        },
      }
    );

    if (!response.ok) {
      alert("Could not pause monitor.");
      return;
    }

    const updated =
      (await response.json()) as ApiMonitor;

    setMonitors((current) =>
      current.map((monitor) =>
        monitor.id === id
          ? {
              ...monitor,
              ...updated,
              status: "Paused",
              lastCheck: "Paused",
            }
          : monitor
      )
    );
  }

  function logout() {
    localStorage.removeItem(
      "pulsewatch_token"
    );

    setToken(null);
    setWorkspace(null);
    setMonitors([]);
    setAuthOpen(true);
  }

  const activeMonitors = monitors.filter(
    (monitor) => monitor.status !== "Paused"
  );

  const operational = monitors.filter(
    (monitor) =>
      monitor.status === "Operational"
  );

  const incidents = monitors.filter(
    (monitor) =>
      monitor.status === "Down"
  );

  const averageResponse = useMemo(() => {
    const values = monitors
      .map(
        (monitor) =>
          monitor.responseTime
      )
      .filter(
        (value): value is number =>
          value !== null
      );

    if (!values.length) return 0;

    return Math.round(
      values.reduce(
        (a, b) => a + b,
        0
      ) / values.length
    );
  }, [monitors]);

  const uptime = useMemo(() => {
    const executions = Object.values(
      telemetryHistory
    ).flat();

    if (!executions.length) {
      return "—";
    }

    const successful =
      executions.filter(
        (execution) =>
          execution.status ===
          "SUCCEEDED"
      ).length;

    return (
      (successful /
        executions.length *
        100)
    ).toFixed(2);
  }, [telemetryHistory]);

  if (loading) {
    return (
      <div className="loading-screen">
        <div className="loading-spinner" />

        <strong>
          Loading PulseWatch...
        </strong>

        <span>
          Connecting to monitoring control plane
        </span>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <Sidebar
        page={page}
        setPage={setPage}
        incidentCount={incidents.length}
        workspace={workspace}
        onLogout={logout}
      />

      <main className="main-content">
        <header className="topbar">
          <div>
            <p className="breadcrumb">
              {workspace?.name ??
                "Workspace"}{" "}
              / Monitoring
            </p>

            <h1>
              {page === "overview" &&
                "Monitoring overview"}

              {page === "monitors" &&
                "Monitors"}

              {page === "incidents" &&
                "Incidents"}

              {page === "analytics" &&
                "Analytics"}
            </h1>
          </div>

          <div className="topbar-actions">
            <span
              className={`connection-pill ${
                backendOnline
                  ? "connected"
                  : "offline"
              }`}
            >
              <span className="status-dot" />

              {backendOnline
                ? "Connected"
                : "Offline"}
            </span>

            <button
              className="primary-button"
              onClick={() =>
                setModalOpen(true)
              }
              disabled={!workspace}
            >
              <span>+</span>
              New monitor
            </button>
          </div>
        </header>

        <section className="system-banner">
          <div className="banner-left">
            <span
              className={`large-status-dot ${
                backendOnline
                  ? "healthy-dot"
                  : "danger-dot"
              }`}
            />

            <div>
              <strong>
                {backendOnline
                  ? "Monitoring system operational"
                  : "Backend connection unavailable"}
              </strong>

              <span>
                {backendOnline
                  ? "FastAPI control plane is connected."
                  : "Start the FastAPI backend to reconnect."}
              </span>
            </div>
          </div>
        </section>

        {page === "overview" && (
          <Overview
            monitors={monitors}
            activeCount={
              activeMonitors.length
            }
            operationalCount={
              operational.length
            }
            incidentCount={
              incidents.length
            }
            uptime={uptime}
            averageResponse={
              averageResponse
            }
            telemetryHistory={
              telemetryHistory
            }
            setPage={setPage}
            pauseMonitor={
              pauseMonitor
            }
            deleteMonitor={
              deleteMonitor
            }
            editMonitor={
              editMonitor
            }
          />
        )}

        {page === "monitors" && (
          <MonitorsPage
            monitors={monitors}
            pauseMonitor={
              pauseMonitor
            }
            deleteMonitor={
              deleteMonitor
            }
            editMonitor={
              editMonitor
            }
            onCreate={() =>
              setModalOpen(true)
            }
          />
        )}

        {page === "incidents" && (
          <IncidentsPage
            monitors={monitors}
          />
        )}

        {page === "analytics" && (
          <AnalyticsPage
            uptime={uptime}
            averageResponse={
              averageResponse
            }
            monitors={monitors}
            telemetryHistory={
              telemetryHistory
            }
          />
        )}

        <footer>
          <span>
            PulseWatch API Monitoring
          </span>

          <span className="backend-indicator">
            <span
              className={`status-dot ${
                backendOnline
                  ? "online"
                  : "danger"
              }`}
            />

            Backend{" "}
            {backendOnline
              ? "connected"
              : "offline"}
          </span>
        </footer>
      </main>

      {modalOpen && (
        <CreateMonitorModal
          onClose={() =>
            setModalOpen(false)
          }
          onCreate={createMonitor}
        />
      )}

      {authOpen && !token && (
        <AuthModal
          onAuthenticated={(
            accessToken
          ) => {
            localStorage.setItem(
              "pulsewatch_token",
              accessToken
            );

            setToken(accessToken);
            setAuthOpen(false);
          }}
        />
      )}
    </div>
  );
}

/* =========================================================
   AUTH
   ========================================================= */

function AuthModal({
  onAuthenticated,
}: {
  onAuthenticated: (
    token: string
  ) => void;
}) {
  const [mode, setMode] =
    useState<AuthMode>(
      "register"
    );

  const [email, setEmail] =
    useState("");

  const [password, setPassword] =
    useState("");

  const [
    workspaceName,
    setWorkspaceName,
  ] = useState(
    "Personal Workspace"
  );

  const [loading, setLoading] =
    useState(false);

  const [error, setError] =
    useState("");

  async function submit(
    event: FormEvent
  ) {
    event.preventDefault();

    setLoading(true);
    setError("");

    try {
      const endpoint =
        mode === "register"
          ? "/auth/register"
          : "/auth/login";

      const body =
        mode === "register"
          ? {
              email,
              password,
              workspace_name:
                workspaceName,
            }
          : {
              email,
              password,
            };

      const response =
        await fetch(
          `${API_V1_URL}${endpoint}`,
          {
            method: "POST",

            headers: {
              "Content-Type":
                "application/json",
            },

            body: JSON.stringify(
              body
            ),
          }
        );

      const data =
        await response.json();

      if (!response.ok) {
        throw new Error(
          data.detail ??
            "Authentication failed."
        );
      }

      onAuthenticated(
        data.access_token
      );
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : "Authentication failed."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="modal-overlay">
      <div className="auth-modal">
        <div className="auth-brand">
          <span className="brand-mark">
            P
          </span>

          PulseWatch
        </div>

        <div className="auth-header">
          <p className="modal-eyebrow">
            API OBSERVABILITY
          </p>

          <h2>
            {mode === "register"
              ? "Create your workspace"
              : "Welcome back"}
          </h2>

          <p>
            {mode === "register"
              ? "Start monitoring your APIs in minutes."
              : "Sign in to your monitoring workspace."}
          </p>
        </div>

        <form onSubmit={submit}>
          {mode === "register" && (
            <label>
              Workspace name

              <input
                value={
                  workspaceName
                }
                onChange={(
                  event
                ) =>
                  setWorkspaceName(
                    event.target
                      .value
                  )
                }
                placeholder="Personal Workspace"
                required
              />
            </label>
          )}

          <label>
            Email

            <input
              type="email"
              value={email}
              onChange={(event) =>
                setEmail(
                  event.target
                    .value
                )
              }
              placeholder="you@example.com"
              required
            />
          </label>

          <label>
            Password

            <input
              type="password"
              value={password}
              onChange={(event) =>
                setPassword(
                  event.target
                    .value
                )
              }
              placeholder={
                mode ===
                "register"
                  ? "Minimum 12 characters"
                  : "Your password"
              }
              required
            />
          </label>

          {error && (
            <div className="auth-error">
              {error}
            </div>
          )}

          <button
            className="primary-button auth-submit"
            disabled={loading}
          >
            {loading
              ? "Connecting..."
              : mode ===
                  "register"
                ? "Create workspace"
                : "Sign in"}
          </button>
        </form>

        <button
          className="auth-switch"
          onClick={() => {
            setMode(
              mode ===
                "register"
                ? "login"
                : "register"
            );

            setError("");
          }}
        >
          {mode === "register"
            ? "Already have an account? Sign in"
            : "Need an account? Create one"}
        </button>
      </div>
    </div>
  );
}

/* =========================================================
   SIDEBAR
   ========================================================= */

function Sidebar({
  page,
  setPage,
  incidentCount,
  workspace,
  onLogout,
}: {
  page: string;

  setPage: (
    page:
      | "overview"
      | "monitors"
      | "incidents"
      | "analytics"
  ) => void;

  incidentCount: number;

  workspace:
    | Workspace
    | null;

  onLogout: () => void;
}) {
  return (
    <aside className="sidebar">
      <div>
        <div className="brand">
          <span className="brand-mark">
            P
          </span>

          PulseWatch
        </div>

        <div className="workspace-selector">
          <div className="workspace-avatar">
            {(workspace?.name ??
              "P")
              .charAt(0)
              .toUpperCase()}
          </div>

          <div>
            <strong>
              {workspace?.name ??
                "Workspace"}
            </strong>

            <span>
              Monitoring workspace
            </span>
          </div>

          <span className="chevron">
            ⌄
          </span>
        </div>

        <nav>
          <p className="nav-label">
            MONITORING
          </p>

          <NavItem
            active={
              page === "overview"
            }
            label="Overview"
            icon="◉"
            onClick={() =>
              setPage("overview")
            }
          />

          <NavItem
            active={
              page === "monitors"
            }
            label="Monitors"
            icon="◌"
            onClick={() =>
              setPage("monitors")
            }
          />

          <NavItem
            active={
              page === "incidents"
            }
            label="Incidents"
            icon="△"
            count={
              incidentCount
            }
            onClick={() =>
              setPage("incidents")
            }
          />

          <NavItem
            active={
              page === "analytics"
            }
            label="Analytics"
            icon="▥"
            onClick={() =>
              setPage("analytics")
            }
          />
        </nav>
      </div>

      <div className="sidebar-bottom">
        <div className="system-status">
          <span className="status-dot online" />

          <div>
            <strong>
              Monitoring system
            </strong>

            <span>
              Operational
            </span>
          </div>
        </div>

        <button
          className="logout-button"
          onClick={onLogout}
        >
          Sign out
        </button>
      </div>
    </aside>
  );
}

function NavItem({
  active,
  label,
  icon,
  count,
  onClick,
}: {
  active?: boolean;
  label: string;
  icon: string;
  count?: number;
  onClick?: () => void;
}) {
  return (
    <button
      className={`nav-item ${
        active ? "active" : ""
      }`}
      onClick={onClick}
    >
      <span>{icon}</span>

      {label}

      {count !== undefined &&
        count > 0 && (
          <span className="nav-count">
            {count}
          </span>
        )}
    </button>
  );
}

/* =========================================================
   OVERVIEW
   ========================================================= */

function Overview({
  monitors,
  activeCount,
  operationalCount,
  incidentCount,
  uptime,
  averageResponse,
  telemetryHistory,
  setPage,
  pauseMonitor,
  deleteMonitor,
  editMonitor,
}: {
  monitors: Monitor[];

  activeCount: number;
  operationalCount: number;
  incidentCount: number;

  uptime: string;
  averageResponse: number;

  telemetryHistory:
    Record<
      string,
      TelemetryPoint[]
    >;

  setPage: (
    page:
      | "overview"
      | "monitors"
      | "incidents"
      | "analytics"
  ) => void;

  pauseMonitor: (
    id: string
  ) => void;

  deleteMonitor: (
    id: string
  ) => void;

  editMonitor: (
    id: string,
    data: MonitorEditData
  ) => void;
}) {
  return (
    <>
      <section className="metric-grid">
        <Metric
          title="Active monitors"
          value={String(
            activeCount
          )}
          description={`${operationalCount} operational · ${
            monitors.length -
            activeCount
          } paused`}
          icon="◉"
        />

        <Metric
          title="Observed uptime"
          value={
            uptime === "—"
              ? "—"
              : `${uptime}%`
          }
          description="Observed from collected executions"
          icon="↗"
          positive
        />

        <Metric
          title="Open incidents"
          value={String(
            incidentCount
          )}
          description={
            incidentCount
              ? "Requires attention"
              : "Everything looks good"
          }
          icon="△"
          warning={
            incidentCount > 0
          }
        />

        <Metric
          title="Avg. response time"
          value={
            averageResponse
              ? `${averageResponse} ms`
              : "—"
          }
          description="Execution data appears after checks run"
          icon="◌"
        />
      </section>

      <section className="content-grid">
        <div className="panel large-panel">
          <div className="panel-header">
            <div>
              <h2>
                API performance
              </h2>

              <p>
                Response-time telemetry
                from monitor executions.
              </p>
            </div>

            <select
              className="range-select"
              defaultValue="24h"
            >
              <option value="24h">
                Last 24 hours
              </option>

              <option value="7d">
                Last 7 days
              </option>

              <option value="30d">
                Last 30 days
              </option>
            </select>
          </div>

          <PerformanceChart
            history={
              telemetryHistory
            }
          />
        </div>

        <div className="panel incident-panel">
          <div className="panel-header">
            <div>
              <h2>
                Active incidents
              </h2>

              <p>
                Current monitor failures.
              </p>
            </div>

            <span className="count-badge">
              {incidentCount}
            </span>
          </div>

          {incidentCount === 0 ? (
            <div className="empty-state">
              <div className="empty-icon">
                ✓
              </div>

              <strong>
                No active incidents
              </strong>

              <span>
                All configured monitors are
                currently healthy.
              </span>
            </div>
          ) : (
            monitors
              .filter(
                (monitor) =>
                  monitor.status ===
                  "Down"
              )
              .map(
                (monitor) => (
                  <div
                    className="incident-card"
                    key={
                      monitor.id
                    }
                  >
                    <div className="incident-icon">
                      !
                    </div>

                    <div className="incident-content">
                      <strong>
                        {
                          monitor.name
                        }
                      </strong>

                      <span>
                        Endpoint unavailable
                      </span>

                      <div className="incident-meta">
                        Started{" "}
                        {
                          monitor.lastCheck
                        }
                      </div>
                    </div>
                  </div>
                )
              )
          )}

          <button
            className="text-button"
            onClick={() =>
              setPage(
                "incidents"
              )
            }
          >
            View all incidents →
          </button>
        </div>
      </section>

      <MonitorTable
        monitors={monitors}
        pauseMonitor={
          pauseMonitor
        }
        deleteMonitor={
          deleteMonitor
        }
        editMonitor={
          editMonitor
        }
        compact
        onViewAll={() =>
          setPage("monitors")
        }
      />
    </>
  );
}

/* =========================================================
   MONITORS
   ========================================================= */

function MonitorsPage({
  monitors,
  pauseMonitor,
  deleteMonitor,
  editMonitor,
  onCreate,
}: {
  monitors: Monitor[];

  pauseMonitor: (
    id: string
  ) => void;

  deleteMonitor: (
    id: string
  ) => void;

  editMonitor: (
    id: string,
    data: MonitorEditData
  ) => void;

  onCreate: () => void;
}) {
  return (
    <section className="panel monitors-panel">
      <div className="panel-header">
        <div>
          <h2>
            All monitors
          </h2>

          <p>
            API endpoints configured
            in your workspace.
          </p>
        </div>

        <button
          className="secondary-button"
          onClick={onCreate}
        >
          + Add monitor
        </button>
      </div>

      <MonitorTable
        monitors={monitors}
        pauseMonitor={
          pauseMonitor
        }
        deleteMonitor={
          deleteMonitor
        }
        editMonitor={
          editMonitor
        }
      />
    </section>
  );
}

function MonitorTable({
  monitors,
  pauseMonitor,
  deleteMonitor,
  editMonitor,
  compact = false,
  onViewAll,
}: {
  monitors: Monitor[];

  pauseMonitor: (
    id: string
  ) => void;

  deleteMonitor: (
    id: string
  ) => void;

  editMonitor: (
    id: string,
    data: MonitorEditData
  ) => void;

  compact?: boolean;

  onViewAll?: () => void;
}) {
  const visible = compact
    ? monitors.slice(0, 5)
    : monitors;

  return (
    <div className="monitor-table">
      {compact && (
        <div className="monitor-table-header">
          <div>
            <h2>
              Monitors
            </h2>

            <p>
              Endpoint configuration
              and status.
            </p>
          </div>

          {onViewAll && (
            <button
              className="secondary-button"
              onClick={
                onViewAll
              }
            >
              View all
            </button>
          )}
        </div>
      )}

      {!compact && (
        <div className="monitor-column-header">
          <span>
            MONITOR
          </span>

          <span>
            STATUS
          </span>

          <span>
            INTERVAL
          </span>

          <span>
            RESPONSE
          </span>

          <span>
            NEXT CHECK
          </span>

          <span>
            ACTIONS
          </span>
        </div>
      )}

      {visible.length === 0 ? (
        <div className="large-empty">
          <div className="empty-icon">
            +
          </div>

          <h3>
            No monitors yet
          </h3>

          <p>
            Add your first API endpoint
            to start collecting uptime
            and response-time data.
          </p>
        </div>
      ) : (
        <div className="monitor-list">
          {visible.map(
            (monitor) => (
              <article
                className="monitor-row"
                key={
                  monitor.id
                }
              >
                <div className="monitor-main">
                  <div className="monitor-title-row">
                    <span
                      className={`status-dot ${
                        monitor.status ===
                        "Operational"
                          ? "status-up"
                          : monitor.status ===
                              "Down"
                            ? "status-down"
                            : "status-unknown"
                      }`}
                    />

                    <h3>
                      {
                        monitor.name
                      }
                    </h3>

                    <StatusBadge
                      status={
                        monitor.status
                      }
                    />
                  </div>

                  <p className="monitor-url">
                    {
                      monitor.method
                    }{" "}
                    {
                      monitor.url
                    }
                  </p>
                </div>

                <div className="monitor-info">
                  <span>
                    Status
                  </span>

                  <StatusBadge
                    status={
                      monitor.status
                    }
                  />
                </div>

                <div className="monitor-info">
                  <span>
                    Interval
                  </span>

                  <strong>
                    {Math.round(
                      monitor.interval_seconds /
                        60
                    )}{" "}
                    min
                  </strong>
                </div>

                <div className="monitor-info monitor-response">
                  <span>
                    Response
                  </span>

                  <strong
                    className={
                      monitor.responseTime ===
                      null
                        ? ""
                        : monitor.responseTime <
                            500
                          ? "response-fast"
                          : monitor.responseTime <
                              1000
                            ? "response-medium"
                            : "response-slow"
                    }
                  >
                    {monitor.responseTime !==
                    null
                      ? `${Math.round(
                          monitor.responseTime
                        )} ms`
                      : "—"}
                  </strong>
                </div>

                <div className="monitor-info">
                  <span>
                    Next check
                  </span>

                  <strong>
                    {monitor.next_check_at
                      ? new Date(
                          monitor.next_check_at
                        ).toLocaleTimeString(
                          [],
                          {
                            hour: "2-digit",
                            minute:
                              "2-digit",
                          }
                        )
                      : "—"}
                  </strong>
                </div>

                <div className="monitor-actions">
                  <button
                    className="secondary-button"
                    onClick={() => {
                      const name =
                        window.prompt(
                          "Monitor name:",
                          monitor.name
                        );

                      if (
                        name ===
                        null
                      )
                        return;

                      const url =
                        window.prompt(
                          "Monitor URL:",
                          monitor.url
                        );

                      if (
                        url ===
                        null
                      )
                        return;

                      const interval =
                        window.prompt(
                          "Interval in seconds:",
                          String(
                            monitor.interval_seconds
                          )
                        );

                      if (
                        interval ===
                        null
                      )
                        return;

                      const timeout =
                        window.prompt(
                          "Timeout in seconds:",
                          String(
                            monitor.timeout_seconds
                          )
                        );

                      if (
                        timeout ===
                        null
                      )
                        return;

                      const expectedStatus =
                        window.prompt(
                          "Expected status code:",
                          String(
                            monitor.expected_status_code
                          )
                        );

                      if (
                        expectedStatus ===
                        null
                      )
                        return;

                      editMonitor(
                        monitor.id,
                        {
                          name:
                            name.trim(),
                          url:
                            url.trim(),
                          method:
                            monitor.method,
                          interval_seconds:
                            Number(
                              interval
                            ),
                          timeout_seconds:
                            Number(
                              timeout
                            ),
                          expected_status_code:
                            Number(
                              expectedStatus
                            ),
                        }
                      );
                    }}
                  >
                    Edit
                  </button>

                  {monitor.is_active ? (
                    <button
                      className="secondary-button"
                      onClick={() =>
                        pauseMonitor(
                          monitor.id
                        )
                      }
                    >
                      Pause
                    </button>
                  ) : (
                    <span className="monitor-paused">
                      Paused
                    </span>
                  )}

                  <button
                    className="danger-button"
                    onClick={() => {
                      const confirmed =
                        window.confirm(
                          `Delete "${monitor.name}"? This cannot be undone.`
                        );

                      if (
                        confirmed
                      ) {
                        deleteMonitor(
                          monitor.id
                        );
                      }
                    }}
                  >
                    Delete
                  </button>
                </div>
              </article>
            )
          )}
        </div>
      )}
    </div>
  );
}

/* =========================================================
   INCIDENTS
   ========================================================= */

function IncidentsPage({
  monitors,
}: {
  monitors: Monitor[];
}) {
  const incidents =
    monitors.filter(
      (monitor) =>
        monitor.status ===
        "Down"
    );

  return (
    <section className="panel page-panel">
      <div className="panel-header">
        <div>
          <h2>
            Incident management
          </h2>

          <p>
            Current monitor failures and
            service incidents.
          </p>
        </div>

        <span className="count-badge">
          {incidents.length}
        </span>
      </div>

      {incidents.length ===
      0 ? (
        <div className="large-empty">
          <div className="empty-icon">
            ✓
          </div>

          <h3>
            No active incidents
          </h3>

          <p>
            No monitor failures are
            currently reported.
          </p>
        </div>
      ) : (
        <div className="incident-list">
          {incidents.map(
            (monitor) => (
              <div
                className="full-incident"
                key={
                  monitor.id
                }
              >
                <div className="incident-icon">
                  !
                </div>

                <div>
                  <strong>
                    {
                      monitor.name
                    }
                  </strong>

                  <p>
                    {
                      monitor.url
                    }
                  </p>

                  <span>
                    Service unavailable ·{" "}
                    {
                      monitor.lastCheck
                    }
                  </span>
                </div>

                <span className="status-badge down">
                  Open
                </span>
              </div>
            )
          )}
        </div>
      )}
    </section>
  );
}

/* =========================================================
   ANALYTICS
   ========================================================= */

function AnalyticsPage({
  uptime,
  averageResponse,
  monitors,
  telemetryHistory,
}: {
  uptime: string;
  averageResponse: number;
  monitors: Monitor[];
  telemetryHistory:
    Record<
      string,
      TelemetryPoint[]
    >;
}) {
  const operational =
    monitors.filter(
      (monitor) =>
        monitor.status ===
        "Operational"
    ).length;

  return (
    <>
      <section className="metric-grid">
        <Metric
          title="30-day uptime"
          value={
            uptime === "—"
              ? "—"
              : `${uptime}%`
          }
          description="Based on recorded executions"
          icon="↗"
          positive
        />

        <Metric
          title="Avg. latency"
          value={
            averageResponse
              ? `${averageResponse} ms`
              : "—"
          }
          description="Recorded monitor executions"
          icon="◌"
        />

        <Metric
          title="Total monitors"
          value={String(
            monitors.length
          )}
          description="Configured endpoints"
          icon="◉"
        />

        <Metric
          title="Availability"
          value={
            monitors.length
              ? `${Math.round(
                  (operational /
                    monitors.length) *
                    100
                )}%`
              : "—"
          }
          description="Current monitor state"
          icon="✓"
          positive
        />
      </section>

      <section className="panel page-panel">
        <div className="panel-header">
          <div>
            <h2>
              Response time analytics
            </h2>

            <p>
              Latency telemetry from
              monitor executions.
            </p>
          </div>
        </div>

        <PerformanceChart
          tall
          history={
            telemetryHistory
          }
        />
      </section>
    </>
  );
}

/* =========================================================
   COMPONENTS
   ========================================================= */

function Metric({
  title,
  value,
  description,
  icon,
  positive,
  warning,
}: {
  title: string;
  value: string;
  description: string;
  icon: string;
  positive?: boolean;
  warning?: boolean;
}) {
  return (
    <article className="metric-card">
      <div className="metric-top">
        <span>
          {title}
        </span>

        <span
          className={`metric-icon ${
            warning
              ? "warning"
              : ""
          }`}
        >
          {icon}
        </span>
      </div>

      <strong>
        {value}
      </strong>

      <p
        className={
          positive
            ? "positive"
            : warning
              ? "warning-text"
              : ""
        }
      >
        {description}
      </p>
    </article>
  );
}

function StatusBadge({
  status,
}: {
  status: Status;
}) {
  const className =
    status === "Operational"
      ? "status-badge operational"
      : status === "Down"
        ? "status-badge down"
        : "status-badge paused";

  return (
    <span className={className}>
      <span className="status-dot" />

      {status}
    </span>
  );
}

function PerformanceChart({
  tall,
  history,
}: {
  tall?: boolean;

  history:
    Record<
      string,
      TelemetryPoint[]
    >;
}) {
  const points =
    Object.values(history)
      .flat()
      .sort(
        (a, b) =>
          new Date(
            a.timestamp
          ).getTime() -
          new Date(
            b.timestamp
          ).getTime()
      );

  const values =
    points.map(
      (point) =>
        point.responseTime
    );

  const maxResponse =
    Math.max(
      400,
      ...values,
      1
    );

  const chartWidth = 800;
  const chartHeight = 220;

  const path =
    values.length > 1
      ? values
          .map(
            (
              value,
              index
            ) => {
              const x =
                (index /
                  Math.max(
                    values.length -
                      1,
                    1
                  )) *
                chartWidth;

              const y =
                chartHeight -
                (value /
                  maxResponse) *
                  chartHeight;

              return `${
                index === 0
                  ? "M"
                  : "L"
              }${x},${y}`;
            }
          )
          .join(" ")
      : "";

  const latest =
    values.length > 0
      ? values[
          values.length -
            1
        ]
      : null;

  return (
    <div
      className={`chart ${
        tall
          ? "chart-tall"
          : ""
      }`}
    >
      <div className="chart-y">
        <span>
          {Math.round(
            maxResponse
          )}
          ms
        </span>

        <span>
          {Math.round(
            maxResponse *
              0.75
          )}
          ms
        </span>

        <span>
          {Math.round(
            maxResponse *
              0.5
          )}
          ms
        </span>

        <span>
          {Math.round(
            maxResponse *
              0.25
          )}
          ms
        </span>

        <span>
          0ms
        </span>
      </div>

      <div className="chart-area">
        <div className="grid-line" />
        <div className="grid-line" />
        <div className="grid-line" />
        <div className="grid-line" />
        <div className="grid-line" />

        {path ? (
          <svg
            className="chart-line"
            viewBox={`0 0 ${chartWidth} ${chartHeight}`}
            preserveAspectRatio="none"
          >
            <path
              d={path}
              fill="none"
              stroke="currentColor"
              strokeWidth="3"
            />
          </svg>
        ) : (
          <div className="chart-empty">
            Waiting for execution telemetry...
          </div>
        )}

        <div className="chart-x">
          <span>
            {points.length
              ? new Date(
                  points[0]
                    .timestamp
                ).toLocaleTimeString(
                  [],
                  {
                    hour: "2-digit",
                    minute:
                      "2-digit",
                  }
                )
              : "Start"}
          </span>

          <span>
            {points.length >
            2
              ? new Date(
                  points[
                    Math.floor(
                      points.length /
                        2
                    )
                  ].timestamp
                ).toLocaleTimeString(
                  [],
                  {
                    hour: "2-digit",
                    minute:
                      "2-digit",
                  }
                )
              : ""}
          </span>

          <span>
            Now
          </span>
        </div>
      </div>

      {latest !== null && (
        <div className="chart-latest">
          Latest:{" "}
          {latest} ms
        </div>
      )}
    </div>
  );
}

/* =========================================================
   CREATE MONITOR
   ========================================================= */

function CreateMonitorModal({
  onClose,
  onCreate,
}: {
  onClose: () => void;

  onCreate: (
    data: {
      name: string;
      url: string;
      interval: number;
      method: "GET" | "HEAD";
      timeout: number;
      expectedStatus: number;
    }
  ) => void;
}) {
  const [name, setName] =
    useState("");

  const [url, setUrl] =
    useState("");

  const [interval, setInterval] =
    useState("5");

  const [method, setMethod] =
    useState<
      "GET" | "HEAD"
    >("GET");

  const [timeout, setTimeout] =
    useState("10");

  const [
    expectedStatus,
    setExpectedStatus,
  ] = useState("200");

  function submit(
    event: FormEvent
  ) {
    event.preventDefault();

    if (
      !name.trim() ||
      !url.trim()
    ) {
      return;
    }

    onCreate({
      name: name.trim(),
      url: url.trim(),
      interval:
        Number(interval),
      method,
      timeout:
        Number(timeout),
      expectedStatus:
        Number(
          expectedStatus
        ),
    });
  }

  return (
    <div
      className="modal-overlay"
      onMouseDown={onClose}
    >
      <div
        className="modal"
        onMouseDown={(
          event
        ) =>
          event.stopPropagation()
        }
      >
        <div className="modal-header">
          <div>
            <p className="modal-eyebrow">
              MONITOR CONFIGURATION
            </p>

            <h2>
              Create monitor
            </h2>

            <p>
              Add an endpoint to your
              monitoring workspace.
            </p>
          </div>

          <button
            className="close-button"
            onClick={
              onClose
            }
          >
            ×
          </button>
        </div>

        <form
          onSubmit={
            submit
          }
        >
          <label>
            Monitor name

            <input
              value={name}
              onChange={(
                event
              ) =>
                setName(
                  event.target
                    .value
                )
              }
              placeholder="Production API"
              required
            />
          </label>

          <label>
            Endpoint URL

            <input
              type="url"
              value={url}
              onChange={(
                event
              ) =>
                setUrl(
                  event.target
                    .value
                )
              }
              placeholder="https://api.example.com/health"
              required
            />
          </label>

          <label>
            HTTP method

            <select
              value={method}
              onChange={(
                event
              ) =>
                setMethod(
                  event.target
                    .value as
                    | "GET"
                    | "HEAD"
                )
              }
            >
              <option value="GET">
                GET
              </option>

              <option value="HEAD">
                HEAD
              </option>
            </select>
          </label>

          <label>
            Check interval

            <select
              value={interval}
              onChange={(
                event
              ) =>
                setInterval(
                  event.target
                    .value
                )
              }
            >
              <option value="1">
                Every 1 minute
              </option>

              <option value="5">
                Every 5 minutes
              </option>

              <option value="10">
                Every 10 minutes
              </option>

              <option value="30">
                Every 30 minutes
              </option>
            </select>
          </label>

          <label>
            Request timeout

            <select
              value={timeout}
              onChange={(
                event
              ) =>
                setTimeout(
                  event.target
                    .value
                )
              }
            >
              <option value="5">
                5 seconds
              </option>

              <option value="10">
                10 seconds
              </option>

              <option value="15">
                15 seconds
              </option>

              <option value="30">
                30 seconds
              </option>

              <option value="60">
                60 seconds
              </option>
            </select>
          </label>

          <label>
            Expected status code

            <select
              value={
                expectedStatus
              }
              onChange={(
                event
              ) =>
                setExpectedStatus(
                  event.target
                    .value
                )
              }
            >
              <option value="200">
                200 — OK
              </option>

              <option value="201">
                201 — Created
              </option>

              <option value="204">
                204 — No Content
              </option>

              <option value="301">
                301 — Moved Permanently
              </option>

              <option value="302">
                302 — Found
              </option>
            </select>
          </label>

          <div className="security-note">
            <span>
              ✓
            </span>

            HTTP requests are
            executed through the
            monitoring engine.
          </div>

          <div className="modal-actions">
            <button
              type="button"
              className="secondary-button"
              onClick={
                onClose
              }
            >
              Cancel
            </button>

            <button
              type="submit"
              className="primary-button"
            >
              Create monitor
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}