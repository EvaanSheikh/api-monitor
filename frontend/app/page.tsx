"use client";

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AuthScreen } from "./components/AuthModal";
import { DeleteMonitorModal } from "./components/DeleteMonitorModal";
import { IncidentsView } from "./components/IncidentsView";
import { MonitorDetailsModal } from "./components/MonitorDetailsModal";
import { MonitorFormModal } from "./components/MonitorFormModal";
import { MonitorsView } from "./components/MonitorsView";
import {
  AnalyticsView,
  OverviewView,
} from "./components/OverviewAndAnalyticsView";
import {
  ApiError,
  clearCsrfToken,
  createMonitor,
  deleteMonitor,
  fetchAllMonitors,
  fetchIncidents,
  fetchCsrfToken,
  fetchMe,
  fetchWorkspaceAnalytics,
  fetchWorkspaces,
  isAbortError,
  logout,
  pauseMonitor,
  resumeMonitor,
  updateMonitor,
} from "./lib/api";
import type {
  ExecutionResponse,
  IncidentResponse,
  MonitorPayload,
  MonitorResponse,
  NavTab,
  UserMeResponse,
  WorkspaceAnalyticsResponse,
  WorkspaceResponse,
} from "./lib/types";

const WORKSPACE_STORAGE_KEY = "pulsewatch_workspace_id";
const POLL_INTERVAL_MS = 15_000;

export default function DashboardPage() {
  const [authReady, setAuthReady] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const [user, setUser] = useState<UserMeResponse | null>(null);

  const [workspaces, setWorkspaces] = useState<WorkspaceResponse[]>([]);
  const [workspaceId, setWorkspaceId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<NavTab>("overview");
  const [monitors, setMonitors] = useState<MonitorResponse[]>([]);
  const [incidents, setIncidents] = useState<IncidentResponse[]>([]);
  const [analytics, setAnalytics] = useState<WorkspaceAnalyticsResponse | null>(
    null,
  );
  const [latestExecutions, setLatestExecutions] = useState<
    Record<string, ExecutionResponse | null | undefined>
  >({});

  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);
  const [lifecycleBusyId, setLifecycleBusyId] = useState<string | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [editingMonitor, setEditingMonitor] = useState<MonitorResponse | null>(
    null,
  );
  const [deletingMonitor, setDeletingMonitor] =
    useState<MonitorResponse | null>(null);
  const [detailsMonitorId, setDetailsMonitorId] = useState<string | null>(null);

  const syncControllerRef = useRef<AbortController | null>(null);
  const syncEpochRef = useRef(0);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearSession = useCallback((notice?: string) => {
    syncControllerRef.current?.abort();
    if (pollTimerRef.current) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    clearCsrfToken();
    try {
      localStorage.removeItem(WORKSPACE_STORAGE_KEY);
    } catch {
      // Ignore storage access restrictions
    }
    setAuthenticated(false);
    setUser(null);
    setWorkspaces([]);
    setWorkspaceId(null);
    setMonitors([]);
    setIncidents([]);
    setAnalytics(null);
    setLatestExecutions({});
    setDetailsMonitorId(null);
    setEditingMonitor(null);
    setDeletingMonitor(null);
    setCreateOpen(false);
    setLastSyncedAt(null);
    setLoadError(null);
    if (notice) setSessionNotice(notice);
  }, []);

  const hydrateSession = useCallback(
    async (options: { signal?: AbortSignal; noticeOnUnauth?: boolean } = {}) => {
      const { signal, noticeOnUnauth = false } = options;
      try {
        await fetchCsrfToken(signal);
        const [me, wsList] = await Promise.all([
          fetchMe(null, signal),
          fetchWorkspaces(null, signal),
        ]);
        if (signal?.aborted) return;

        setAuthenticated(true);
        setUser(me);
        setWorkspaces(wsList);
        setSessionNotice(null);

        let preferredWsId: string | null = null;
        try {
          preferredWsId = localStorage.getItem(WORKSPACE_STORAGE_KEY);
        } catch {
          preferredWsId = null;
        }
        const matchedWs =
          wsList.find((w) => w.id === preferredWsId) ?? wsList[0] ?? null;
        setWorkspaceId(matchedWs ? matchedWs.id : null);
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.isAuthError) {
          clearSession(
            noticeOnUnauth
              ? "Your session expired. Sign in again to continue."
              : undefined,
          );
        } else {
          setLoadError(
            err instanceof Error
              ? err.message
              : "Failed to initialize authenticated session.",
          );
        }
      } finally {
        if (!signal?.aborted) {
          setAuthReady(true);
        }
      }
    },
    [clearSession],
  );

  useEffect(() => {
    const controller = new AbortController();

    async function bootstrap() {
      await Promise.resolve();
      if (controller.signal.aborted) return;
      await hydrateSession({ signal: controller.signal, noticeOnUnauth: false });
    }

    void bootstrap();
    return () => controller.abort();
  }, [hydrateSession]);

  const syncWorkspaceData = useCallback(
    async (options: { initial?: boolean } = {}) => {
      if (!authenticated || !workspaceId) return;

      syncControllerRef.current?.abort();
      const controller = new AbortController();
      syncControllerRef.current = controller;
      const epoch = ++syncEpochRef.current;

      if (options.initial) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      setLoadError(null);

      try {
        const [monitorList, incidentList, summary] = await Promise.all([
          fetchAllMonitors(null, workspaceId, { signal: controller.signal }),
          fetchIncidents(null, workspaceId, { limit: 100 }, controller.signal),
          fetchWorkspaceAnalytics(null, workspaceId, controller.signal),
        ]);

        if (controller.signal.aborted || epoch !== syncEpochRef.current) return;

        const latestMap: Record<string, ExecutionResponse | null> = {};
        for (const m of monitorList) {
          latestMap[m.id] = m.latest_execution ?? null;
        }

        setMonitors(monitorList);
        setIncidents(incidentList);
        setAnalytics(summary);
        setLatestExecutions(latestMap);
        setLastSyncedAt(new Date().toISOString());
      } catch (err) {
        if (isAbortError(err)) return;
        if (err instanceof ApiError && err.isAuthError) {
          clearSession("Your session expired or was revoked. Please sign in.");
          return;
        }
        setLoadError(
          err instanceof Error
            ? err.message
            : "Failed to refresh workspace monitoring data.",
        );
      } finally {
        if (!controller.signal.aborted && epoch === syncEpochRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [authenticated, workspaceId, clearSession],
  );

  useEffect(() => {
    if (!authenticated || !workspaceId) return;

    let cancelled = false;
    async function loop(isFirst: boolean) {
      await syncWorkspaceData({ initial: isFirst });
      if (cancelled) return;
      pollTimerRef.current = setTimeout(() => {
        void loop(false);
      }, POLL_INTERVAL_MS);
    }

    void loop(true);

    return () => {
      cancelled = true;
      syncControllerRef.current?.abort();
      if (pollTimerRef.current) {
        clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, [authenticated, workspaceId, syncWorkspaceData]);

  async function handleAuthSuccess() {
    setAuthReady(false);
    await hydrateSession({ noticeOnUnauth: true });
  }

  async function handleSignOut() {
    setActionError(null);
    try {
      await logout();
      clearSession("Signed out successfully.");
    } catch (err) {
      if (err instanceof ApiError && err.isAuthError) {
        clearSession("Signed out.");
        return;
      }
      const message =
        err instanceof Error
          ? err.message
          : "Unable to revoke session on the server. Please retry sign out.";
      setLoadError(message);
      setActionError(message);
    }
  }

  function handleSelectWorkspace(nextId: string) {
    if (nextId === workspaceId) return;
    try {
      localStorage.setItem(WORKSPACE_STORAGE_KEY, nextId);
    } catch {
      // Ignore storage failure
    }
    setDetailsMonitorId(null);
    setMonitors([]);
    setIncidents([]);
    setAnalytics(null);
    setLatestExecutions({});
    setWorkspaceId(nextId);
  }

  async function handleCreateMonitor(payload: MonitorPayload) {
    if (!authenticated || !workspaceId) {
      throw new Error("No active workspace selected.");
    }
    const created = await createMonitor(null, workspaceId, payload);
    setMonitors((prev) => [created, ...prev]);
    void syncWorkspaceData();
  }

  async function handleEditMonitor(payload: MonitorPayload) {
    if (!authenticated || !workspaceId || !editingMonitor) {
      throw new Error("Missing active workspace or monitor target.");
    }
    const updated = await updateMonitor(
      null,
      workspaceId,
      editingMonitor.id,
      payload,
    );
    setMonitors((prev) =>
      prev.map((m) => (m.id === updated.id ? updated : m)),
    );
    void syncWorkspaceData();
  }

  async function handleTogglePause(monitor: MonitorResponse) {
    if (!authenticated || !workspaceId || lifecycleBusyId) return;
    setActionError(null);
    setLifecycleBusyId(monitor.id);
    try {
      const updated = monitor.is_active
        ? await pauseMonitor(null, workspaceId, monitor.id)
        : await resumeMonitor(null, workspaceId, monitor.id);
      setMonitors((prev) =>
        prev.map((m) => (m.id === updated.id ? updated : m)),
      );
      void syncWorkspaceData();
    } catch (err) {
      if (err instanceof ApiError && err.isAuthError) {
        clearSession("Your session expired. Sign in again to continue.");
        return;
      }
      setActionError(
        err instanceof Error
          ? err.message
          : `Failed to ${monitor.is_active ? "pause" : "resume"} monitor.`,
      );
    } finally {
      setLifecycleBusyId(null);
    }
  }

  async function handleDeleteMonitor(monitorId: string) {
    if (!authenticated || !workspaceId) {
      throw new Error("No active workspace selected.");
    }
    await deleteMonitor(null, workspaceId, monitorId);
    setMonitors((prev) => prev.filter((m) => m.id !== monitorId));
    setIncidents((prev) => prev.filter((inc) => inc.monitor_id !== monitorId));
    if (detailsMonitorId === monitorId) {
      setDetailsMonitorId(null);
    }
    void syncWorkspaceData();
  }

  const activeDetailsMonitor = useMemo(
    () => monitors.find((m) => m.id === detailsMonitorId) ?? null,
    [monitors, detailsMonitorId],
  );

  const openIncidentCount = useMemo(
    () => incidents.filter((inc) => inc.is_active).length,
    [incidents],
  );

  const currentWorkspace = useMemo(
    () => workspaces.find((w) => w.id === workspaceId) ?? null,
    [workspaces, workspaceId],
  );

  useEffect(() => {
    const labelMap: Record<NavTab, string> = {
      overview: "Overview",
      monitors: "Monitors",
      incidents: "Incidents",
      analytics: "Analytics",
    };
    document.title = authenticated
      ? `${labelMap[activeTab]} | PulseWatch`
      : "Sign in | PulseWatch";
  }, [activeTab, authenticated]);

  if (!authReady) {
    return (
      <main className="loading-screen">
        <div className="loading-spinner" aria-hidden="true" />
        <strong>Initializing PulseWatch...</strong>
        <span>Verifying session and workspace access</span>
      </main>
    );
  }

  if (!authenticated) {
    return (
      <AuthScreen onSuccess={handleAuthSuccess} sessionNotice={sessionNotice} />
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-top">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none">
                <path
                  d="M3 12h4l2.5-6 4 12 2.5-6h5"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <span>PulseWatch</span>
          </div>

          {workspaces.length > 0 && (
            <div className="workspace-box">
              <label htmlFor="sidebar-workspace-select">Workspace</label>
              {workspaces.length === 1 ? (
                <div className="workspace-single-name">
                  {currentWorkspace?.name ?? "Workspace"}
                </div>
              ) : (
                <select
                  id="sidebar-workspace-select"
                  value={workspaceId ?? ""}
                  onChange={(e) => handleSelectWorkspace(e.target.value)}
                >
                  {workspaces.map((ws) => (
                    <option key={ws.id} value={ws.id}>
                      {ws.name}
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}

          <nav className="nav-list" aria-label="Primary">
            {(
              [
                { id: "overview", label: "Overview" },
                {
                  id: "monitors",
                  label: "Monitors",
                  badge:
                    analytics && analytics.total_monitors > monitors.length
                      ? analytics.total_monitors
                      : monitors.length,
                },
                {
                  id: "incidents",
                  label: "Incidents",
                  badge: openIncidentCount > 0 ? openIncidentCount : undefined,
                  badgeDanger: openIncidentCount > 0,
                },
                { id: "analytics", label: "Analytics" },
              ] as const
            ).map((item) => (
              <button
                key={item.id}
                type="button"
                className={`nav-item ${activeTab === item.id ? "active" : ""}`}
                aria-current={activeTab === item.id ? "page" : undefined}
                onClick={() => setActiveTab(item.id)}
              >
                <span>{item.label}</span>
                {"badge" in item && item.badge !== undefined && (
                  <span
                    className={`nav-badge ${"badgeDanger" in item && item.badgeDanger ? "danger" : ""}`}
                  >
                    {item.badge}
                  </span>
                )}
              </button>
            ))}
          </nav>
        </div>

        <div className="sidebar-footer">
          <div
            className={`connection-pill ${loadError ? "offline" : "connected"}`}
            role="status"
          >
            <span className="badge-dot" aria-hidden="true" />
            <span>{loadError ? "API Sync Issue" : "Backend Connected"}</span>
          </div>

          {user && (
            <div className="user-email" title={user.email}>
              {user.email}
            </div>
          )}

          <button
            type="button"
            className="logout-button"
            onClick={() => void handleSignOut()}
          >
            Sign out
          </button>
        </div>
      </aside>

      <div className="main-column">
        {/* Mobile navigation & quick bar visible on <= 760px */}
        <header className="mobile-header">
          <div className="mobile-header-top">
            <span className="brand-inline">PulseWatch</span>
            <div className="mobile-header-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => void syncWorkspaceData()}
                disabled={refreshing}
              >
                {refreshing ? "Syncing..." : "Sync"}
              </button>
              <button
                type="button"
                className="primary-button"
                onClick={() => setCreateOpen(true)}
                disabled={!workspaceId}
              >
                + New
              </button>
              <button
                type="button"
                className="secondary-button"
                onClick={() => void handleSignOut()}
              >
                Sign out
              </button>
            </div>
          </div>

          {workspaces.length > 1 && (
            <div className="mobile-workspace">
              <label htmlFor="mobile-workspace-select">Workspace:</label>
              <select
                id="mobile-workspace-select"
                value={workspaceId ?? ""}
                onChange={(e) => handleSelectWorkspace(e.target.value)}
              >
                {workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id}>
                    {ws.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <nav className="mobile-nav" aria-label="Mobile sections">
            {(["overview", "monitors", "incidents", "analytics"] as const).map(
              (tab) => (
                <button
                  key={tab}
                  type="button"
                  className={`mobile-nav-tab ${activeTab === tab ? "active" : ""}`}
                  aria-current={activeTab === tab ? "page" : undefined}
                  onClick={() => setActiveTab(tab)}
                >
                  {tab.charAt(0).toUpperCase() + tab.slice(1)}
                </button>
              ),
            )}
          </nav>
        </header>

        <main className="main-content">
          <header className="topbar">
            <div>
              <h1>
                {activeTab === "overview"
                  ? "Workspace Overview"
                  : activeTab === "monitors"
                    ? "Endpoint Monitors"
                    : activeTab === "incidents"
                      ? "Incident Timeline"
                      : "Workspace Analytics"}
              </h1>
              <p className="topbar-subtitle">
                {currentWorkspace
                  ? `${currentWorkspace.name} · 8-state health & adaptive telemetry`
                  : "API monitoring & reliability intelligence"}
              </p>
            </div>

            <div className="topbar-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => void syncWorkspaceData()}
                disabled={refreshing || !workspaceId}
              >
                {refreshing ? "Refreshing..." : "Refresh"}
              </button>
              <button
                type="button"
                className="primary-button"
                onClick={() => setCreateOpen(true)}
                disabled={!workspaceId}
              >
                + Create Monitor
              </button>
            </div>
          </header>

          {loadError && activeTab !== "monitors" && activeTab !== "incidents" && (
            <div className="inline-banner danger dismissible-banner" role="alert">
              <span>{loadError}</span>
              <button
                type="button"
                className="secondary-button"
                onClick={() => void syncWorkspaceData()}
              >
                Retry sync
              </button>
            </div>
          )}

          {!workspaceId ? (
            <section className="panel">
              <div className="empty-state">
                <strong>No workspace found for this account</strong>
                <span>
                  Register a new account with a workspace name or create a
                  workspace via the API.
                </span>
              </div>
            </section>
          ) : activeTab === "overview" ? (
            <OverviewView
              monitors={monitors}
              incidents={incidents}
              latestExecutions={latestExecutions}
              analytics={analytics}
              loading={loading}
              lastSyncedAt={lastSyncedAt}
              onOpenCreate={() => setCreateOpen(true)}
              onOpenMonitor={(m) => setDetailsMonitorId(m.id)}
              onNavigateMonitors={() => setActiveTab("monitors")}
              onNavigateIncidents={() => setActiveTab("incidents")}
            />
          ) : activeTab === "monitors" ? (
            <MonitorsView
              monitors={monitors}
              totalMonitorsCount={analytics?.total_monitors ?? null}
              latestExecutions={latestExecutions}
              loading={loading}
              error={loadError}
              lifecycleBusyId={lifecycleBusyId}
              actionError={actionError}
              onDismissActionError={() => setActionError(null)}
              onRetry={() => void syncWorkspaceData()}
              onOpenCreate={() => setCreateOpen(true)}
              onOpenDetails={(m) => setDetailsMonitorId(m.id)}
              onOpenEdit={(m) => setEditingMonitor(m)}
              onTogglePause={(m) => void handleTogglePause(m)}
              onRequestDelete={(m) => setDeletingMonitor(m)}
            />
          ) : activeTab === "incidents" ? (
            <IncidentsView
              incidents={incidents}
              monitors={monitors}
              loading={loading}
              error={loadError}
              onRetry={() => void syncWorkspaceData()}
              onOpenMonitor={(m) => setDetailsMonitorId(m.id)}
            />
          ) : (
            <AnalyticsView
              monitors={monitors}
              analytics={analytics}
              latestExecutions={latestExecutions}
              onOpenMonitor={(m) => setDetailsMonitorId(m.id)}
            />
          )}
        </main>
      </div>

      <MonitorFormModal
        open={createOpen}
        mode="create"
        onClose={() => setCreateOpen(false)}
        onSubmit={handleCreateMonitor}
      />

      <MonitorFormModal
        open={editingMonitor !== null}
        mode="edit"
        initialMonitor={editingMonitor}
        onClose={() => setEditingMonitor(null)}
        onSubmit={handleEditMonitor}
      />

      <DeleteMonitorModal
        monitor={deletingMonitor}
        onClose={() => setDeletingMonitor(null)}
        onConfirm={handleDeleteMonitor}
      />

      <MonitorDetailsModal
        monitor={activeDetailsMonitor}
        authenticated={authenticated}
        workspaceId={workspaceId}
        workspaceIncidents={incidents}
        lifecycleBusyId={lifecycleBusyId}
        onClose={() => setDetailsMonitorId(null)}
        onEdit={(m) => setEditingMonitor(m)}
        onTogglePause={(m) => void handleTogglePause(m)}
        onRequestDelete={(m) => setDeletingMonitor(m)}
      />
    </div>
  );
}
