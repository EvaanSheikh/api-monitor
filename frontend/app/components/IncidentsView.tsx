import React, { useMemo, useState } from "react";
import { formatRelativeTime, formatTimestampLocal } from "../lib/format";
import { formatCodeLabel, getIncidentPresentation } from "../lib/health";
import type { IncidentResponse, MonitorResponse } from "../lib/types";
import { IncidentStatusBadge } from "./StatusBadges";

interface IncidentsViewProps {
  incidents: IncidentResponse[];
  monitors: MonitorResponse[];
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onOpenMonitor: (monitor: MonitorResponse) => void;
}

type IncidentFilter = "ALL" | "OPEN" | "RESOLVED" | "SUPERSEDED";

export function IncidentsView({
  incidents,
  monitors,
  loading,
  error,
  onRetry,
  onOpenMonitor,
}: IncidentsViewProps) {
  const [statusFilter, setStatusFilter] = useState<IncidentFilter>("ALL");
  const [monitorFilter, setMonitorFilter] = useState<string>("ALL");

  const monitorById = useMemo(
    () => new Map(monitors.map((m) => [m.id, m])),
    [monitors],
  );

  const counts = useMemo(() => {
    let open = 0;
    let resolved = 0;
    let superseded = 0;
    for (const inc of incidents) {
      const pres = getIncidentPresentation(inc);
      if (pres.statusKey === "OPEN") open += 1;
      else if (pres.statusKey === "RESOLVED") resolved += 1;
      else if (pres.statusKey === "SUPERSEDED") superseded += 1;
    }
    return { open, resolved, superseded };
  }, [incidents]);

  const filtered = useMemo(() => {
    return incidents.filter((inc) => {
      const pres = getIncidentPresentation(inc);
      if (statusFilter !== "ALL" && pres.statusKey !== statusFilter) {
        return false;
      }
      if (monitorFilter !== "ALL" && inc.monitor_id !== monitorFilter) {
        return false;
      }
      return true;
    });
  }, [incidents, statusFilter, monitorFilter]);

  return (
    <section
      className="panel page-panel"
      aria-labelledby="incidents-view-title"
    >
      <div className="panel-head monitors-head">
        <div>
          <h2 id="incidents-view-title">Incidents</h2>
          <p className="panel-subtitle">
            {counts.open} open · {counts.resolved} resolved · {counts.superseded}{" "}
            superseded
          </p>
        </div>

        <button type="button" className="secondary-button" onClick={onRetry}>
          Refresh
        </button>
      </div>

      {error && (
        <div className="inline-banner danger dismissible-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary-button" onClick={onRetry}>
            Retry
          </button>
        </div>
      )}

      <search className="filter-bar" aria-label="Filter incidents">
        <div className="filter-field">
          <label htmlFor="incident-status-filter">Status</label>
          <select
            id="incident-status-filter"
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as IncidentFilter)
            }
          >
            <option value="ALL">All statuses ({incidents.length})</option>
            <option value="OPEN">Open ({counts.open})</option>
            <option value="RESOLVED">Resolved ({counts.resolved})</option>
            <option value="SUPERSEDED">Superseded ({counts.superseded})</option>
          </select>
        </div>

        <div className="filter-field">
          <label htmlFor="incident-monitor-filter">Monitor</label>
          <select
            id="incident-monitor-filter"
            value={monitorFilter}
            onChange={(e) => setMonitorFilter(e.target.value)}
          >
            <option value="ALL">All monitors</option>
            {monitors.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </div>
      </search>

      {loading && incidents.length === 0 ? (
        <div className="empty-state">
          <div className="loading-spinner" aria-hidden="true" />
          <strong>Loading incidents...</strong>
          <span>Retrieving incident records across the workspace.</span>
        </div>
      ) : incidents.length === 0 ? (
        <div className="empty-state">
          <strong>No incidents recorded</strong>
          <span>
            Consecutive threshold failures will open scoped incidents here.
            Config changes cleanly supersede older incidents; pausing suspends
            new evaluations.
          </span>
        </div>
      ) : filtered.length === 0 ? (
        <div className="empty-state">
          <strong>No incidents match these filters</strong>
          <button
            type="button"
            className="secondary-button"
            style={{ marginTop: "14px" }}
            onClick={() => {
              setStatusFilter("ALL");
              setMonitorFilter("ALL");
            }}
          >
            Reset filters
          </button>
        </div>
      ) : (
        <div
          className="table-wrapper"
          tabIndex={0}
          role="region"
          aria-label="Workspace incidents table"
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Status</th>
                <th scope="col">Monitor</th>
                <th scope="col">Failure Cause</th>
                <th scope="col">Resolution / Transition</th>
                <th scope="col">Config</th>
                <th scope="col">Opened</th>
                <th scope="col">Ended</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((incident) => {
                const monitor = monitorById.get(incident.monitor_id);
                const pres = getIncidentPresentation(incident);
                const endLabel =
                  pres.statusKey === "OPEN"
                    ? "Ongoing"
                    : incident.resolved_at
                      ? formatTimestampLocal(incident.resolved_at)
                      : "—";

                return (
                  <tr key={incident.id}>
                    <td>
                      <IncidentStatusBadge incident={incident} />
                    </td>
                    <td>
                      {monitor ? (
                        <button
                          type="button"
                          className="table-link-button"
                          onClick={() => onOpenMonitor(monitor)}
                        >
                          {monitor.name}
                        </button>
                      ) : (
                        <span className="muted-copy">
                          Monitor {incident.monitor_id.slice(0, 8)}
                        </span>
                      )}
                    </td>
                    <td>
                      {incident.failure_code
                        ? formatCodeLabel(incident.failure_code)
                        : "Threshold failure"}
                    </td>
                    <td>
                      {incident.resolution_reason ? (
                        <span className="resolution-chip">
                          {formatCodeLabel(incident.resolution_reason)}
                        </span>
                      ) : pres.statusKey === "OPEN" ? (
                        <span className="muted-copy">Active investigation</span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <span className="version-pill">
                        v{incident.config_version}
                      </span>
                    </td>
                    <td title={incident.opened_at}>
                      <div>{formatTimestampLocal(incident.opened_at)}</div>
                      <small className="table-sub">
                        {formatRelativeTime(incident.opened_at)}
                      </small>
                    </td>
                    <td title={incident.resolved_at ?? undefined}>
                      <div>{endLabel}</div>
                      {incident.resolved_at && (
                        <small className="table-sub">
                          {formatRelativeTime(incident.resolved_at)}
                        </small>
                      )}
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
