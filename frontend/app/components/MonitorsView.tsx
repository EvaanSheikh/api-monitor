import React, { useMemo, useState } from "react";
import {
  formatIntervalSeconds,
  formatLatencyMs,
  formatRelativeTime,
  formatTimestampLocal,
} from "../lib/format";
import {
  formatCodeLabel,
  getHealthPresentation,
  KNOWN_HEALTH_STATES,
} from "../lib/health";
import {
  filterAndSortMonitors,
  type MonitorSortKey,
} from "../lib/monitors";
import type { ExecutionResponse, MonitorResponse } from "../lib/types";
import { AdaptiveBadge, HealthBadge } from "./StatusBadges";

interface MonitorsViewProps {
  monitors: MonitorResponse[];
  totalMonitorsCount?: number | null;
  latestExecutions: Record<string, ExecutionResponse | null | undefined>;
  loading: boolean;
  error: string | null;
  lifecycleBusyId: string | null;
  actionError: string | null;
  onDismissActionError: () => void;
  onRetry: () => void;
  onOpenCreate: () => void;
  onOpenDetails: (monitor: MonitorResponse) => void;
  onOpenEdit: (monitor: MonitorResponse) => void;
  onTogglePause: (monitor: MonitorResponse) => void;
  onRequestDelete: (monitor: MonitorResponse) => void;
}

const PAGE_SIZE = 10;

export function MonitorsView({
  monitors,
  totalMonitorsCount = null,
  latestExecutions,
  loading,
  error,
  lifecycleBusyId,
  actionError,
  onDismissActionError,
  onRetry,
  onOpenCreate,
  onOpenDetails,
  onOpenEdit,
  onTogglePause,
  onRequestDelete,
}: MonitorsViewProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [stateFilter, setStateFilter] = useState<string>("ALL");
  const [methodFilter, setMethodFilter] = useState<string>("ALL");
  const [sortBy, setSortBy] = useState<MonitorSortKey>("severity");
  const [page, setPage] = useState(0);

  const availableStates = useMemo(() => {
    const present = new Set<string>(KNOWN_HEALTH_STATES);
    for (const m of monitors) {
      if (m.health_state) present.add(m.health_state.toUpperCase());
    }
    return Array.from(present);
  }, [monitors]);

  const filtered = useMemo(
    () =>
      filterAndSortMonitors(
        monitors,
        { searchQuery, stateFilter, methodFilter, sortBy },
        (state) => getHealthPresentation(state).severityRank,
      ),
    [monitors, searchQuery, stateFilter, methodFilter, sortBy],
  );

  const displayTotal =
    totalMonitorsCount !== null && totalMonitorsCount > monitors.length
      ? totalMonitorsCount
      : monitors.length;

  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);

  const visibleMonitors = useMemo(() => {
    const start = safePage * PAGE_SIZE;
    return filtered.slice(start, start + PAGE_SIZE);
  }, [filtered, safePage]);

  return (
    <section className="panel page-panel" aria-labelledby="monitors-view-title">
      <div className="panel-head monitors-head">
        <div>
          <h2 id="monitors-view-title">Monitors</h2>
          <p className="panel-subtitle">
            {displayTotal} total
            {displayTotal !== monitors.length ? ` (${monitors.length} loaded)` : ""} ·{" "}
            {filtered.length} matching filters
          </p>
        </div>

        <button
          type="button"
          className="primary-button"
          onClick={onOpenCreate}
        >
          + Create Monitor
        </button>
      </div>

      {actionError && (
        <div className="inline-banner danger dismissible-banner" role="alert">
          <span>{actionError}</span>
          <button
            type="button"
            className="text-link-button"
            onClick={onDismissActionError}
          >
            Dismiss
          </button>
        </div>
      )}

      {error && (
        <div className="inline-banner danger dismissible-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={onRetry}>
            Retry
          </button>
        </div>
      )}

      <search className="filter-bar" aria-label="Filter and sort monitors">
        <div className="filter-field filter-search">
          <label htmlFor="monitor-search-input">Search</label>
          <input
            id="monitor-search-input"
            type="search"
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setPage(0);
            }}
            placeholder="Name, URL, or reason..."
          />
        </div>

        <div className="filter-field">
          <label htmlFor="monitor-state-filter">Health State</label>
          <select
            id="monitor-state-filter"
            value={stateFilter}
            onChange={(e) => {
              setStateFilter(e.target.value);
              setPage(0);
            }}
          >
            <option value="ALL">All states</option>
            {availableStates.map((st) => (
              <option key={st} value={st}>
                {getHealthPresentation(st).label}
              </option>
            ))}
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="monitor-method-filter">Method</label>
          <select
            id="monitor-method-filter"
            value={methodFilter}
            onChange={(e) => {
              setMethodFilter(e.target.value);
              setPage(0);
            }}
          >
            <option value="ALL">All</option>
            <option value="GET">GET</option>
            <option value="HEAD">HEAD</option>
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="monitor-sort-select">Sort by</label>
          <select
            id="monitor-sort-select"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as MonitorSortKey)}
          >
            <option value="severity">Severity first</option>
            <option value="name">Name (A–Z)</option>
            <option value="adaptive">Adaptive cadence</option>
            <option value="interval">Base interval</option>
          </select>
        </div>
      </search>

      {loading && monitors.length === 0 ? (
        <div className="empty-state">
          <div className="loading-spinner" aria-hidden="true" />
          <strong>Loading monitors...</strong>
          <span>Fetching configured endpoints and latest health states.</span>
        </div>
      ) : monitors.length === 0 ? (
        <div className="empty-state">
          <strong>No monitors configured yet</strong>
          <span>
            Create your first HTTP/HTTPS monitor to start collecting uptime,
            latency, incident, and anomaly telemetry.
          </span>
          <button
            type="button"
            className="primary-button"
            style={{ marginTop: "14px" }}
            onClick={onOpenCreate}
          >
            + Create Monitor
          </button>
        </div>
      ) : filtered.length === 0 ? (
        <div className="empty-state">
          <strong>No monitors match these filters</strong>
          <span>Adjust your search or state filter to view endpoints.</span>
          <button
            type="button"
            className="secondary-button"
            style={{ marginTop: "14px" }}
            onClick={() => {
              setSearchQuery("");
              setStateFilter("ALL");
              setMethodFilter("ALL");
              setPage(0);
            }}
          >
            Clear filters
          </button>
        </div>
      ) : (
        <>
          <div className="monitor-card-list" role="list">
            {visibleMonitors.map((monitor) => {
              const latest = latestExecutions[monitor.id];
              const isBusy = lifecycleBusyId === monitor.id;
              const latestTs = latest
                ? (latest.completed_at ?? latest.scheduled_at)
                : null;

              return (
                <article
                  key={monitor.id}
                  className="monitor-item-card"
                  role="listitem"
                >
                  <div className="monitor-card-main">
                    <div className="monitor-card-top">
                      <h3>{monitor.name}</h3>
                      <HealthBadge state={monitor.health_state} />
                      <AdaptiveBadge
                        state={monitor.adaptive_state}
                        intervalSeconds={monitor.adaptive_interval_seconds}
                      />
                      <span className="version-pill">
                        v{monitor.config_version}
                      </span>
                    </div>

                    <p className="monitor-card-url">{monitor.url}</p>
                    <p className="monitor-card-reason">
                      {monitor.health_reason}
                    </p>
                  </div>

                  <div className="monitor-card-metrics">
                    <div className="metric-pair">
                      <span>Schedule</span>
                      <strong>
                        {monitor.method} ·{" "}
                        {formatIntervalSeconds(monitor.interval_seconds)}
                      </strong>
                      <small>
                        Expect {monitor.expected_status_code} ·{" "}
                        {monitor.timeout_seconds}s timeout
                      </small>
                    </div>

                    <div className="metric-pair">
                      <span>Latest probe</span>
                      {latest ? (
                        <>
                          <strong>
                            {latest.response_time_ms !== null
                              ? formatLatencyMs(latest.response_time_ms)
                              : formatCodeLabel(latest.failure_code)}
                          </strong>
                          <small title={latestTs ?? undefined}>
                            HTTP {latest.status_code ?? "—"} ·{" "}
                            {formatRelativeTime(latestTs)}
                          </small>
                        </>
                      ) : (
                        <>
                          <strong>No probe yet</strong>
                          <small>
                            {monitor.is_active
                              ? `Next ${formatRelativeTime(monitor.next_check_at)}`
                              : "Monitor paused"}
                          </small>
                        </>
                      )}
                    </div>

                    <div className="metric-pair">
                      <span>Next check</span>
                      <strong title={monitor.next_check_at ?? undefined}>
                        {monitor.is_active
                          ? formatRelativeTime(monitor.next_check_at)
                          : "Paused"}
                      </strong>
                      <small>
                        {monitor.is_active && monitor.next_check_at
                          ? formatTimestampLocal(monitor.next_check_at)
                          : "Resume to schedule checks"}
                      </small>
                    </div>
                  </div>

                  <div className="monitor-card-actions">
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => onOpenDetails(monitor)}
                      aria-label={`View details for ${monitor.name}`}
                    >
                      View
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => onOpenEdit(monitor)}
                      aria-label={`Edit ${monitor.name}`}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => onTogglePause(monitor)}
                      disabled={isBusy}
                      aria-label={
                        monitor.is_active
                          ? `Pause ${monitor.name}`
                          : `Resume ${monitor.name}`
                      }
                    >
                      {isBusy
                        ? monitor.is_active
                          ? "Pausing..."
                          : "Resuming..."
                        : monitor.is_active
                          ? "Pause"
                          : "Resume"}
                    </button>
                    <button
                      type="button"
                      className="danger-button"
                      onClick={() => onRequestDelete(monitor)}
                      aria-label={`Delete ${monitor.name}`}
                    >
                      Delete
                    </button>
                  </div>
                </article>
              );
            })}
          </div>

          {pageCount > 1 && (
            <div className="pagination-bar">
              <span className="page-indicator">
                Page {safePage + 1} of {pageCount} ({filtered.length} monitors)
              </span>
              <div className="pagination-controls">
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  disabled={safePage === 0}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() =>
                    setPage((p) => Math.min(pageCount - 1, p + 1))
                  }
                  disabled={safePage >= pageCount - 1}
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
