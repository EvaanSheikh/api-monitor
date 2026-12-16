import React, { useEffect, useId, useRef, useState } from "react";
import {
  fetchMonitorAnalytics,
  fetchMonitorAnomaly,
  fetchMonitorExecutions,
  isAbortError,
} from "../lib/api";
import {
  formatBytes,
  formatIntervalSeconds,
  formatLatencyMs,
  formatPercentage,
  formatRelativeTime,
  formatShortTimeLocal,
  formatTimestampLocal,
} from "../lib/format";
import { formatCodeLabel, getAnomalyPresentation } from "../lib/health";
import type {
  AnomalyResponse,
  ExecutionResponse,
  IncidentResponse,
  MonitorAnalyticsResponse,
  MonitorResponse,
} from "../lib/types";
import {
  AdaptiveBadge,
  AnomalyStatusBadge,
  HealthBadge,
  IncidentStatusBadge,
} from "./StatusBadges";

interface MonitorDetailsModalProps {
  monitor: MonitorResponse | null;
  authenticated: boolean;
  workspaceId: string | null;
  workspaceIncidents: IncidentResponse[];
  lifecycleBusyId: string | null;
  onClose: () => void;
  onEdit: (monitor: MonitorResponse) => void;
  onTogglePause: (monitor: MonitorResponse) => void;
  onRequestDelete: (monitor: MonitorResponse) => void;
}

const EXECUTIONS_PAGE_SIZE = 20;

function MonitorDetailsBody({
  monitor,
  workspaceId,
  workspaceIncidents,
  lifecycleBusyId,
  titleId,
  onClose,
  onEdit,
  onTogglePause,
  onRequestDelete,
}: {
  monitor: MonitorResponse;
  workspaceId: string;
  workspaceIncidents: IncidentResponse[];
  lifecycleBusyId: string | null;
  titleId: string;
  onClose: () => void;
  onEdit: (monitor: MonitorResponse) => void;
  onTogglePause: (monitor: MonitorResponse) => void;
  onRequestDelete: (monitor: MonitorResponse) => void;
}) {
  const [offset, setOffset] = useState(0);
  const [refreshTick, setRefreshTick] = useState(0);
  const [executions, setExecutions] = useState<ExecutionResponse[]>([]);
  const [analytics, setAnalytics] = useState<MonitorAnalyticsResponse | null>(
    null,
  );
  const [anomaly, setAnomaly] = useState<AnomalyResponse | null>(null);
  const [summaryDone, setSummaryDone] = useState(false);
  const [execDone, setExecDone] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [execError, setExecError] = useState<string | null>(null);
  const [anomalyError, setAnomalyError] = useState<string | null>(null);

  const monitorId = monitor.id;
  const configVersion = monitor.config_version;
  const lifecycleVersion = monitor.lifecycle_version;

  useEffect(() => {
    const controller = new AbortController();

    async function run() {
      try {
        const [analyticsRes, anomalyRes] = await Promise.all([
          fetchMonitorAnalytics(null, workspaceId, monitorId, controller.signal),
          fetchMonitorAnomaly(null, workspaceId, monitorId, controller.signal).catch(
            (err) => {
              if (isAbortError(err)) throw err;
              if (!controller.signal.aborted) {
                setAnomalyError(
                  err instanceof Error
                    ? err.message
                    : "Failed to load anomaly telemetry.",
                );
              }
              return null;
            },
          ),
        ]);
        if (controller.signal.aborted) return;
        setSummaryError(null);
        setAnalytics(analyticsRes);
        if (anomalyRes) {
          setAnomaly(anomalyRes);
          setAnomalyError(null);
        }
      } catch (err) {
        if (isAbortError(err) || controller.signal.aborted) return;
        setSummaryError(
          err instanceof Error
            ? err.message
            : "Failed to load monitor summary.",
        );
      } finally {
        if (!controller.signal.aborted) {
          setSummaryDone(true);
        }
      }
    }

    void run();
    return () => controller.abort();
  }, [
    workspaceId,
    monitorId,
    configVersion,
    lifecycleVersion,
    refreshTick,
  ]);

  useEffect(() => {
    const controller = new AbortController();

    async function run() {
      try {
        const rows = await fetchMonitorExecutions(
          null,
          workspaceId,
          monitorId,
          { limit: EXECUTIONS_PAGE_SIZE, offset },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setExecError(null);
        setExecutions(rows);
      } catch (err) {
        if (isAbortError(err) || controller.signal.aborted) return;
        setExecError(
          err instanceof Error
            ? err.message
            : "Failed to load execution history.",
        );
      } finally {
        if (!controller.signal.aborted) {
          setExecDone(true);
        }
      }
    }

    void run();
    return () => controller.abort();
  }, [
    workspaceId,
    monitorId,
    offset,
    configVersion,
    lifecycleVersion,
    refreshTick,
  ]);

  function handleRefreshAll() {
    setSummaryDone(false);
    setExecDone(false);
    setSummaryError(null);
    setExecError(null);
    setAnomalyError(null);
    setRefreshTick((t) => t + 1);
  }

  function handlePageChange(nextOffset: number) {
    setExecDone(false);
    setExecError(null);
    setOffset(nextOffset);
  }

  const error = summaryError ?? execError;

  const loadingSummary = !summaryDone;
  const execLoading = !execDone;

  const monitorIncidents = workspaceIncidents.filter(
    (inc) => inc.monitor_id === monitor.id,
  );

  const anomalyPres = getAnomalyPresentation(anomaly);
  const currentConfigTrend = executions
    .filter(
      (ex: ExecutionResponse) =>
        ex.config_version === monitor.config_version &&
        ex.response_time_ms !== null &&
        Number.isFinite(ex.response_time_ms),
    )
    .reverse();

  const maxTrendLatency = Math.max(
    100,
    ...currentConfigTrend.map(
      (e: ExecutionResponse) => e.response_time_ms ?? 0,
    ),
  );

  const isLifecycleBusy = lifecycleBusyId === monitor.id;

  return (
    <div className="dialog-card details-card">
      <header className="details-header">
        <div className="details-title-block">
          <div className="details-badges">
            <HealthBadge state={monitor.health_state} />
            <AdaptiveBadge
              state={monitor.adaptive_state}
              intervalSeconds={monitor.adaptive_interval_seconds}
            />
            <span className="version-pill">
              Config v{monitor.config_version} · Lifecycle v
              {monitor.lifecycle_version}
            </span>
          </div>
          <h1 id={titleId}>{monitor.name}</h1>
          <p className="details-url">{monitor.url}</p>
          <p className="details-reason">{monitor.health_reason}</p>
        </div>

        <div className="details-header-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={handleRefreshAll}
            disabled={loadingSummary || execLoading}
          >
            {loadingSummary || execLoading ? "Refreshing..." : "Refresh"}
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => onTogglePause(monitor)}
            disabled={isLifecycleBusy}
          >
            {isLifecycleBusy
              ? monitor.is_active
                ? "Pausing..."
                : "Resuming..."
              : monitor.is_active
                ? "Pause"
                : "Resume"}
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              onClose();
              onEdit(monitor);
            }}
          >
            Edit
          </button>
          <button
            type="button"
            className="danger-button"
            onClick={() => {
              onClose();
              onRequestDelete(monitor);
            }}
          >
            Delete
          </button>
          <button
            type="button"
            className="icon-button dialog-close"
            onClick={onClose}
            aria-label="Close monitor details"
          >
            <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M18 6 6 18M6 6l12 12"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </div>
      </header>

      {error && (
        <div className="inline-banner danger" role="alert">
          {error}
        </div>
      )}

      <section className="details-grid" aria-label="Monitor summary">
        <div className="mini-stat">
          <span className="mini-stat-label">
            Uptime (v{monitor.config_version})
          </span>
          <strong className="mini-stat-value">
            {loadingSummary && !analytics
              ? "Loading..."
              : analytics && analytics.total_executions > 0
                ? formatPercentage(analytics.uptime_percentage)
                : "—"}
          </strong>
          <span className="mini-stat-sub">
            {analytics
              ? `${analytics.successful_executions} / ${analytics.total_executions} valid probes`
              : "Authoritative backend summary"}
          </span>
        </div>

        <div className="mini-stat">
          <span className="mini-stat-label">Average Latency</span>
          <strong className="mini-stat-value">
            {loadingSummary && !analytics
              ? "Loading..."
              : analytics
                ? formatLatencyMs(analytics.average_response_time_ms)
                : "—"}
          </strong>
          <span className="mini-stat-sub">
            Expected HTTP {monitor.expected_status_code} · Timeout{" "}
            {monitor.timeout_seconds}s
          </span>
        </div>

        <div className="mini-stat">
          <span className="mini-stat-label">Probe Schedule</span>
          <strong className="mini-stat-value">
            {monitor.method} · every{" "}
            {formatIntervalSeconds(monitor.interval_seconds)}
          </strong>
          <span
            className="mini-stat-sub"
            title={monitor.next_check_at ?? undefined}
          >
            {monitor.is_active
              ? `Next check: ${formatRelativeTime(monitor.next_check_at)}`
              : "Scheduling suspended while paused"}
          </span>
        </div>

        <div className="mini-stat">
          <span className="mini-stat-label">Adaptive Cadence</span>
          <strong className="mini-stat-value">
            {formatIntervalSeconds(monitor.adaptive_interval_seconds)}
          </strong>
          <span className="mini-stat-sub">{monitor.adaptive_reason}</span>
        </div>
      </section>

      <section className="details-section-card" aria-label="Anomaly snapshot">
        <div className="section-card-head">
          <div>
            <h2>ML Anomaly Snapshot (Read-Only)</h2>
            <p>
              Persisted background inference scoped to Config v
              {anomaly?.config_version ?? monitor.config_version}.
            </p>
          </div>
          <AnomalyStatusBadge anomaly={anomaly} />
        </div>

        {anomalyError ? (
          <div className="inline-banner danger" role="alert">
            {anomalyError}
          </div>
        ) : (
          <div className="anomaly-body">
            <div className="anomaly-main">
              <strong>{anomalyPres.headline}</strong>
              <p>{anomalyPres.detail}</p>
            </div>

            <dl className="anomaly-meta-grid">
              <div>
                <dt>Score</dt>
                <dd>
                  {anomalyPres.showScore && anomaly
                    ? `${anomaly.score.toFixed(3)} (${anomaly.label})`
                    : "Not scored"}
                </dd>
              </div>
              <div>
                <dt>Model version</dt>
                <dd>{anomaly?.model_version || "—"}</dd>
              </div>
              <div>
                <dt>Last trained</dt>
                <dd title={anomaly?.trained_at ?? undefined}>
                  {anomaly?.trained_at
                    ? `${formatShortTimeLocal(anomaly.trained_at)} (${formatRelativeTime(anomaly.trained_at)})`
                    : "Not trained"}
                </dd>
              </div>
              <div>
                <dt>Freshness</dt>
                <dd>{anomaly?.is_stale ? "Stale" : "Current"}</dd>
              </div>
            </dl>
          </div>
        )}
      </section>

      <section
        className="details-section-card"
        aria-label="Recent latency trend"
      >
        <div className="section-card-head">
          <div>
            <h2>
              Recent Response Time Trend (Config v{monitor.config_version})
            </h2>
            <p>
              Showing {currentConfigTrend.length} completed probe
              {currentConfigTrend.length === 1 ? "" : "s"} on the active page.
            </p>
          </div>
          {currentConfigTrend.length > 0 && (
            <span className="mono-chip">
              Peak: {Math.round(maxTrendLatency)} ms
            </span>
          )}
        </div>

        {currentConfigTrend.length < 2 ? (
          <div className="chart-notice">
            {currentConfigTrend.length === 0
              ? "No latency samples recorded for the current configuration page yet."
              : `Latest sample: ${formatLatencyMs(currentConfigTrend[0]?.response_time_ms)}. At least two samples are needed to draw a trend line.`}
          </div>
        ) : (
          <div className="mini-trend-wrap">
            <svg
              className="mini-trend-svg"
              viewBox="0 0 600 120"
              role="img"
              aria-label="Recent response times in milliseconds"
            >
              {(() => {
                const width = 600;
                const height = 100;
                const pts = currentConfigTrend.map(
                  (ex: ExecutionResponse, idx: number) => {
                    const x =
                      currentConfigTrend.length === 1
                        ? width / 2
                        : (idx / (currentConfigTrend.length - 1)) *
                            (width - 20) +
                          10;
                    const ratio =
                      (ex.response_time_ms ?? 0) / maxTrendLatency;
                    const y = height - ratio * (height - 20) + 10;
                    return `${x.toFixed(1)},${y.toFixed(1)}`;
                  },
                );
                return (
                  <polyline
                    fill="none"
                    stroke="#668cff"
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    points={pts.join(" ")}
                  />
                );
              })()}
            </svg>
          </div>
        )}
      </section>

      <section className="details-section-card" aria-label="Monitor incidents">
        <div className="section-card-head">
          <div>
            <h2>Incident History</h2>
            <p>Lifecycle and threshold incidents for this monitor.</p>
          </div>
          <span className="mono-chip">{monitorIncidents.length} loaded</span>
        </div>

        {monitorIncidents.length === 0 ? (
          <p className="muted-copy">
            No incidents recorded for this monitor.
          </p>
        ) : (
          <ul className="compact-incident-list">
            {monitorIncidents.map((inc) => (
              <li key={inc.id} className="compact-incident-item">
                <div className="compact-incident-left">
                  <IncidentStatusBadge incident={inc} />
                  <span>
                    v{inc.config_version} ·{" "}
                    {inc.failure_code
                      ? formatCodeLabel(inc.failure_code)
                      : "Threshold failure"}
                  </span>
                  {inc.resolution_reason && (
                    <span className="resolution-chip">
                      {formatCodeLabel(inc.resolution_reason)}
                    </span>
                  )}
                </div>
                <div className="compact-incident-times">
                  <span title={inc.opened_at}>
                    Opened {formatShortTimeLocal(inc.opened_at)}
                  </span>
                  {inc.resolved_at && (
                    <span title={inc.resolved_at}>
                      · Ended {formatShortTimeLocal(inc.resolved_at)}
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="details-section-card" aria-label="Execution logs">
        <div className="section-card-head">
          <div>
            <h2>Execution Logs</h2>
            <p>
              Includes historical observations tagged by config &amp; lifecycle
              version.
            </p>
          </div>
          <div className="pagination-controls">
            <button
              type="button"
              className="secondary-button"
              onClick={() =>
                handlePageChange(Math.max(0, offset - EXECUTIONS_PAGE_SIZE))
              }
              disabled={offset === 0 || execLoading}
            >
              Previous
            </button>
            <span className="page-indicator">
              {executions.length === 0
                ? offset === 0
                  ? "0 entries"
                  : `Offset ${offset} (0 shown)`
                : `Offset ${offset + 1}–${offset + executions.length}`}
            </span>
            <button
              type="button"
              className="secondary-button"
              onClick={() =>
                handlePageChange(offset + EXECUTIONS_PAGE_SIZE)
              }
              disabled={executions.length < EXECUTIONS_PAGE_SIZE || execLoading}
            >
              Next
            </button>
          </div>
        </div>

        <div
          className="table-wrapper"
          tabIndex={0}
          role="region"
          aria-label="Monitor execution history table"
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Status</th>
                <th scope="col">HTTP</th>
                <th scope="col">Latency</th>
                <th scope="col">Size</th>
                <th scope="col">Failure / Reason</th>
                <th scope="col">Scope</th>
              </tr>
            </thead>
            <tbody>
              {execLoading && executions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="table-empty-cell">
                    Loading executions...
                  </td>
                </tr>
              ) : execError && executions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="table-empty-cell">
                    Unable to load execution logs.
                  </td>
                </tr>
              ) : executions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="table-empty-cell">
                    {offset === 0
                      ? "No executions recorded yet."
                      : "No executions on this page."}
                  </td>
                </tr>
              ) : (
                executions.map((ex) => {
                  const ts = ex.completed_at ?? ex.scheduled_at;
                  const ok = ex.status.toUpperCase() === "SUCCEEDED";
                  return (
                    <tr key={ex.id}>
                      <td title={ts}>{formatTimestampLocal(ts)}</td>
                      <td>
                        <span
                          className={`semantic-badge compact ${
                            ok ? "tone-ok" : "tone-danger"
                          }`}
                        >
                          {ex.status}
                        </span>
                      </td>
                      <td>{ex.status_code ?? "—"}</td>
                      <td>{formatLatencyMs(ex.response_time_ms)}</td>
                      <td>{formatBytes(ex.response_size_bytes)}</td>
                      <td>{formatCodeLabel(ex.failure_code)}</td>
                      <td>
                        <span className="version-pill">
                          v{ex.config_version}/L{ex.lifecycle_version}
                        </span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

export function MonitorDetailsModal({
  monitor,
  authenticated,
  workspaceId,
  workspaceIncidents,
  lifecycleBusyId,
  onClose,
  onEdit,
  onTogglePause,
  onRequestDelete,
}: MonitorDetailsModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const open = monitor !== null;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.returnValue = "";
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
      dialog.returnValue = "";
    }
  }, [open]);

  function handleNativeClose() {
    const dialog = dialogRef.current;
    if (dialog) dialog.returnValue = "";
    onClose();
  }

  return (
    <dialog
      ref={dialogRef}
      className="pw-dialog pw-dialog-xl"
      aria-labelledby={titleId}
      onClose={handleNativeClose}
    >
      {monitor && authenticated && workspaceId && (
        <MonitorDetailsBody
          key={monitor.id}
          monitor={monitor}
          workspaceId={workspaceId}
          workspaceIncidents={workspaceIncidents}
          lifecycleBusyId={lifecycleBusyId}
          titleId={titleId}
          onClose={onClose}
          onEdit={onEdit}
          onTogglePause={onTogglePause}
          onRequestDelete={onRequestDelete}
        />
      )}
    </dialog>
  );
}
