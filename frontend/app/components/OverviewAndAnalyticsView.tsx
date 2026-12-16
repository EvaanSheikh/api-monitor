import React, { useMemo } from "react";
import {
  formatIntervalSeconds,
  formatLatencyMs,
  formatPercentage,
  formatRelativeTime,
  formatShortTimeLocal,
} from "../lib/format";
import {
  formatCodeLabel,
  getHealthPresentation,
  KNOWN_HEALTH_STATES,
} from "../lib/health";
import type {
  ExecutionResponse,
  IncidentResponse,
  MonitorResponse,
  WorkspaceAnalyticsResponse,
} from "../lib/types";
import { AdaptiveBadge, HealthBadge, IncidentStatusBadge } from "./StatusBadges";

interface OverviewViewProps {
  monitors: MonitorResponse[];
  incidents: IncidentResponse[];
  latestExecutions: Record<string, ExecutionResponse | null | undefined>;
  analytics: WorkspaceAnalyticsResponse | null;
  loading: boolean;
  lastSyncedAt: string | null;
  onOpenCreate: () => void;
  onOpenMonitor: (monitor: MonitorResponse) => void;
  onNavigateMonitors: () => void;
  onNavigateIncidents: () => void;
}

function summarizeWorkspaceBanner(monitors: MonitorResponse[]): {
  tone: "ok" | "warning" | "danger" | "neutral";
  title: string;
  subtitle: string;
} {
  if (monitors.length === 0) {
    return {
      tone: "neutral",
      title: "Ready to monitor your first endpoint",
      subtitle: "Add an API endpoint to start health checks and anomaly baselining.",
    };
  }

  let down = 0;
  let failing = 0;
  let degraded = 0;
  let slow = 0;
  let stale = 0;
  let unknown = 0;
  let paused = 0;
  let operational = 0;

  for (const m of monitors) {
    switch ((m.health_state || "").toUpperCase()) {
      case "DOWN":
        down += 1;
        break;
      case "FAILING":
        failing += 1;
        break;
      case "DEGRADED":
        degraded += 1;
        break;
      case "SLOW":
        slow += 1;
        break;
      case "STALE":
        stale += 1;
        break;
      case "PAUSED":
        paused += 1;
        break;
      case "OPERATIONAL":
        operational += 1;
        break;
      default:
        unknown += 1;
        break;
    }
  }

  if (down > 0 || failing > 0) {
    return {
      tone: "danger",
      title: `${down + failing} endpoint${down + failing === 1 ? "" : "s"} critically impacted`,
      subtitle: `${down} down, ${failing} failing, ${degraded} degraded, ${operational} operational.`,
    };
  }
  if (degraded > 0 || slow > 0 || stale > 0) {
    return {
      tone: "warning",
      title: "Partial service degradation or stale telemetry",
      subtitle: `${degraded} degraded, ${slow} slow, ${stale} stale, ${operational} operational.`,
    };
  }
  if (operational === 0 && unknown > 0) {
    return {
      tone: "neutral",
      title: "Awaiting initial probe observations",
      subtitle: `${unknown} monitor${unknown === 1 ? "" : "s"} pending baseline checks (${paused} paused).`,
    };
  }
  if (operational === 0 && paused === monitors.length) {
    return {
      tone: "neutral",
      title: "All monitors are paused",
      subtitle: `${paused} paused monitor${paused === 1 ? "" : "s"}. Resume a monitor to resume checks.`,
    };
  }
  return {
    tone: "ok",
    title: "Active monitored endpoints operational",
    subtitle: `${operational} operational${paused > 0 ? `, ${paused} paused` : ""}${unknown > 0 ? `, ${unknown} awaiting first check` : ""}.`,
  };
}

export function OverviewView({
  monitors,
  incidents,
  latestExecutions,
  analytics,
  loading,
  lastSyncedAt,
  onOpenCreate,
  onOpenMonitor,
  onNavigateMonitors,
  onNavigateIncidents,
}: OverviewViewProps) {
  const banner = useMemo(() => summarizeWorkspaceBanner(monitors), [monitors]);
  const monitorById = useMemo(
    () => new Map(monitors.map((m) => [m.id, m])),
    [monitors],
  );
  const activeIncidents = useMemo(
    () => incidents.filter((inc) => inc.is_active),
    [incidents],
  );

  const probeLatencyPoints = useMemo(() => {
    return monitors
      .map((m) => {
        const latest = latestExecutions[m.id];
        if (
          !latest ||
          latest.response_time_ms === null ||
          !Number.isFinite(latest.response_time_ms)
        ) {
          return null;
        }
        return {
          monitor: m,
          ms: latest.response_time_ms,
          timestamp: latest.completed_at ?? latest.scheduled_at,
        };
      })
      .filter((item): item is NonNullable<typeof item> => item !== null);
  }, [monitors, latestExecutions]);

  const maxProbeMs = Math.max(100, ...probeLatencyPoints.map((p) => p.ms));

  const stateCounts = useMemo(() => {
    const map = new Map<string, number>();
    for (const s of KNOWN_HEALTH_STATES) map.set(s, 0);
    for (const m of monitors) {
      const key = (m.health_state || "UNKNOWN").toUpperCase();
      map.set(key, (map.get(key) ?? 0) + 1);
    }
    return Array.from(map.entries()).filter(
      ([state, count]) =>
        count > 0 || KNOWN_HEALTH_STATES.includes(state as (typeof KNOWN_HEALTH_STATES)[number]),
    );
  }, [monitors]);

  return (
    <div className="overview-stack">
      <div className={`system-banner tone-banner-${banner.tone}`}>
        <div className="banner-left">
          <span className="banner-indicator" aria-hidden="true" />
          <div>
            <strong>{banner.title}</strong>
            <span>{banner.subtitle}</span>
          </div>
        </div>
        <span className="sync-time" title={lastSyncedAt ?? undefined}>
          {lastSyncedAt
            ? `Synced ${formatRelativeTime(lastSyncedAt)}`
            : loading
              ? "Syncing..."
              : "Not synced"}
        </span>
      </div>

      {/* Authoritative Workspace KPI Grid */}
      <section className="metric-grid" aria-label="Workspace analytics summary">
        <article className="metric-card">
          <span className="metric-label">Workspace Uptime</span>
          <strong className="metric-value">
            {analytics
              ? analytics.total_executions > 0
                ? formatPercentage(analytics.uptime_percentage)
                : "—"
              : loading
                ? "..."
                : "—"}
          </strong>
          <span className="metric-sub">
            {analytics
              ? `${analytics.successful_executions} / ${analytics.total_executions} genuine probes`
              : "Backend /analytics/summary"}
          </span>
        </article>

        <article className="metric-card">
          <span className="metric-label">Average Latency</span>
          <strong className="metric-value">
            {analytics
              ? formatLatencyMs(analytics.average_response_time_ms)
              : loading
                ? "..."
                : "—"}
          </strong>
          <span className="metric-sub">Across valid current-config probes</span>
        </article>

        <article className="metric-card">
          <span className="metric-label">Configured Monitors</span>
          <strong className="metric-value">
            {analytics ? analytics.total_monitors : monitors.length}
          </strong>
          <span className="metric-sub">
            {analytics
              ? `${analytics.active_monitors} active · ${
                  analytics.total_monitors - analytics.active_monitors
                } paused`
              : `${monitors.filter((m) => m.is_active).length} active`}
          </span>
        </article>

        <article className="metric-card">
          <span className="metric-label">Active Incidents</span>
          <strong
            className={`metric-value ${
              (analytics?.active_incidents ?? activeIncidents.length) > 0
                ? "text-danger"
                : ""
            }`}
          >
            {analytics ? analytics.active_incidents : activeIncidents.length}
          </strong>
          <span className="metric-sub">Open threshold incidents</span>
        </article>
      </section>

      {/* 8-State Distribution Strip */}
      <section className="panel" aria-label="Eight-state monitor breakdown">
        <div className="panel-head">
          <h2>Health State Distribution</h2>
          <button
            type="button"
            className="text-link-button"
            onClick={onNavigateMonitors}
          >
            Manage monitors →
          </button>
        </div>
        <div className="state-pill-grid">
          {stateCounts.map(([state, count]) => {
            const pres = getHealthPresentation(state);
            return (
              <div key={state} className={`state-count-tile tone-${pres.tone}`}>
                <span className="state-count-label">{pres.label}</span>
                <strong className="state-count-num">{count}</strong>
              </div>
            );
          })}
        </div>
      </section>

      <div className="overview-columns">
        {/* Latest Probe Response Snapshot (strictly real backend samples) */}
        <section className="panel" aria-label="Latest probe latencies">
          <div className="panel-head">
            <div>
              <h2>Latest Probe Latency</h2>
              <p className="panel-subtitle">
                Current configuration &amp; lifecycle probe measurements
              </p>
            </div>
          </div>

          {monitors.length === 0 ? (
            <div className="empty-state compact-empty">
              <strong>No monitors in workspace</strong>
              <span>Add a monitor to see live endpoint latency measurements.</span>
              <button
                type="button"
                className="primary-button"
                style={{ marginTop: "12px" }}
                onClick={onOpenCreate}
              >
                + Create Monitor
              </button>
            </div>
          ) : probeLatencyPoints.length === 0 ? (
            <div className="empty-state compact-empty">
              <strong>No completed probe samples yet</strong>
              <span>
                Wait for the scheduler worker to run a check, then open a
                monitor for full execution logs.
              </span>
            </div>
          ) : (
            <ul className="latency-bar-list">
              {probeLatencyPoints.map(({ monitor, ms, timestamp }) => {
                const widthPct = Math.min(100, Math.max(4, (ms / maxProbeMs) * 100));
                return (
                  <li key={monitor.id} className="latency-bar-item">
                    <div className="latency-bar-row-head">
                      <button
                        type="button"
                        className="table-link-button"
                        onClick={() => onOpenMonitor(monitor)}
                      >
                        {monitor.name}
                      </button>
                      <span title={timestamp}>
                        {formatLatencyMs(ms)} · {formatRelativeTime(timestamp)}
                      </span>
                    </div>
                    <div className="latency-bar-track" aria-hidden="true">
                      <div
                        className="latency-bar-fill"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        {/* Real Active Incidents */}
        <section className="panel" aria-label="Active incidents">
          <div className="panel-head">
            <div>
              <h2>Active Incidents</h2>
              <p className="panel-subtitle">
                Open incidents from backend <code>/incidents</code>
              </p>
            </div>
            <button
              type="button"
              className="text-link-button"
              onClick={onNavigateIncidents}
            >
              All incidents →
            </button>
          </div>

          {activeIncidents.length === 0 ? (
            <div className="empty-state compact-empty">
              <strong>No active incidents</strong>
              <span>
                Zero endpoints currently have an open incident in this
                workspace.
              </span>
            </div>
          ) : (
            <ul className="compact-incident-list">
              {activeIncidents.slice(0, 6).map((inc) => {
                const monitor = monitorById.get(inc.monitor_id);
                return (
                  <li key={inc.id} className="compact-incident-item">
                    <div className="compact-incident-left">
                      <IncidentStatusBadge incident={inc} />
                      {monitor ? (
                        <button
                          type="button"
                          className="table-link-button"
                          onClick={() => onOpenMonitor(monitor)}
                        >
                          {monitor.name}
                        </button>
                      ) : (
                        <span>Monitor {inc.monitor_id.slice(0, 8)}</span>
                      )}
                      <span className="muted-copy">
                        {formatCodeLabel(inc.failure_code)}
                      </span>
                    </div>
                    <span
                      className="compact-incident-times"
                      title={inc.opened_at}
                    >
                      Opened {formatShortTimeLocal(inc.opened_at)}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

interface AnalyticsViewProps {
  monitors: MonitorResponse[];
  analytics: WorkspaceAnalyticsResponse | null;
  latestExecutions: Record<string, ExecutionResponse | null | undefined>;
  onOpenMonitor: (monitor: MonitorResponse) => void;
}

export function AnalyticsView({
  monitors,
  analytics,
  latestExecutions,
  onOpenMonitor,
}: AnalyticsViewProps) {
  return (
    <section
      className="panel page-panel"
      aria-labelledby="analytics-view-title"
    >
      <div className="panel-head monitors-head">
        <div>
          <h2 id="analytics-view-title">Analytics &amp; Telemetry Scope</h2>
          <p className="panel-subtitle">
            Workspace totals aggregated directly by the PulseWatch backend.
          </p>
        </div>
      </div>

      <div className="inline-banner neutral" role="note">
        Workspace analytics reflect active current-configuration telemetry
        computed server-side (<code>GET /analytics/summary</code>). Per-monitor
        anomaly scores and time-ordered execution pages can be inspected by
        selecting any monitor below.
      </div>

      <div className="metric-grid" style={{ marginTop: "16px" }}>
        <article className="metric-card">
          <span className="metric-label">Total Valid Probes</span>
          <strong className="metric-value">
            {analytics ? analytics.total_executions : 0}
          </strong>
          <span className="metric-sub">
            {analytics ? `${analytics.successful_executions} succeeded` : "—"}
          </span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Failed Probes</span>
          <strong className="metric-value">
            {analytics ? analytics.failed_executions : 0}
          </strong>
          <span className="metric-sub">Excludes infrastructure interruptions</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Workspace Uptime</span>
          <strong className="metric-value">
            {analytics && analytics.total_executions > 0
              ? formatPercentage(analytics.uptime_percentage)
              : "—"}
          </strong>
          <span className="metric-sub">Authoritative backend ratio</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">Mean Response Time</span>
          <strong className="metric-value">
            {formatLatencyMs(analytics?.average_response_time_ms)}
          </strong>
          <span className="metric-sub">Valid latency observations</span>
        </article>
      </div>

      <h3 className="section-subheading">Monitor Health &amp; Adaptive Matrix</h3>

      {monitors.length === 0 ? (
        <div className="empty-state compact-empty">
          <strong>No monitors available</strong>
          <span>Create monitors to inspect per-endpoint analytics and anomaly snapshots.</span>
        </div>
      ) : (
        <div
          className="table-wrapper"
          tabIndex={0}
          role="region"
          aria-label="Monitor analytics comparison table"
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Monitor</th>
                <th scope="col">Health State</th>
                <th scope="col">Adaptive Cadence</th>
                <th scope="col">Latest Probe</th>
                <th scope="col">Config Scope</th>
                <th scope="col">Inspect</th>
              </tr>
            </thead>
            <tbody>
              {monitors.map((m) => {
                const latest = latestExecutions[m.id];
                return (
                  <tr key={m.id}>
                    <td>
                      <div className="table-monitor-title">{m.name}</div>
                      <div className="table-sub">{m.url}</div>
                    </td>
                    <td>
                      <HealthBadge state={m.health_state} />
                    </td>
                    <td>
                      <AdaptiveBadge
                        state={m.adaptive_state}
                        intervalSeconds={m.adaptive_interval_seconds}
                      />
                      <div className="table-sub">
                        Base {formatIntervalSeconds(m.interval_seconds)}
                      </div>
                    </td>
                    <td>
                      {latest ? (
                        <div>
                          <strong>
                            {latest.response_time_ms !== null
                              ? formatLatencyMs(latest.response_time_ms)
                              : latest.status}
                          </strong>
                          <div className="table-sub">
                            HTTP {latest.status_code ?? "—"} ·{" "}
                            {formatRelativeTime(
                              latest.completed_at ?? latest.scheduled_at,
                            )}
                          </div>
                        </div>
                      ) : (
                        <span className="muted-copy">No probe yet</span>
                      )}
                    </td>
                    <td>
                      <span className="version-pill">
                        v{m.config_version}/L{m.lifecycle_version}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() => onOpenMonitor(m)}
                      >
                        Anomaly &amp; Logs
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
