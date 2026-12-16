import React from "react";
import {
  getAdaptivePresentation,
  getAnomalyPresentation,
  getHealthPresentation,
  getIncidentPresentation,
  type SemanticTone,
} from "../lib/health";
import type { AnomalyResponse, HealthState, IncidentResponse } from "../lib/types";

function toneClass(tone: SemanticTone): string {
  return `tone-${tone}`;
}

export function HealthBadge({
  state,
  compact = false,
}: {
  state: HealthState | string | null | undefined;
  compact?: boolean;
}) {
  const pres = getHealthPresentation(state);
  return (
    <span
      className={`semantic-badge ${toneClass(pres.tone)} ${compact ? "compact" : ""}`}
      title={`Health state: ${pres.key}`}
    >
      <span className="badge-dot" aria-hidden="true" />
      <span>{pres.label}</span>
    </span>
  );
}

export function AdaptiveBadge({
  state,
  intervalSeconds,
}: {
  state: string | null | undefined;
  intervalSeconds?: number;
}) {
  const pres = getAdaptivePresentation(state);
  return (
    <span
      className={`semantic-badge subtle-badge ${toneClass(pres.tone)}`}
      title={`Adaptive scheduling state: ${state ?? "BASELINE"}`}
    >
      <span>{pres.label}</span>
      {intervalSeconds !== undefined && (
        <span className="badge-meta">· {intervalSeconds}s</span>
      )}
    </span>
  );
}

export function IncidentStatusBadge({
  incident,
}: {
  incident: Pick<IncidentResponse, "status" | "is_active">;
}) {
  const pres = getIncidentPresentation(incident);
  return (
    <span
      className={`semantic-badge ${toneClass(pres.tone)}`}
      title={`Incident status: ${pres.statusKey}`}
    >
      <span className="badge-dot" aria-hidden="true" />
      <span>{pres.label}</span>
    </span>
  );
}

export function AnomalyStatusBadge({
  anomaly,
}: {
  anomaly: AnomalyResponse | null | undefined;
}) {
  const pres = getAnomalyPresentation(anomaly);
  return (
    <span
      className={`semantic-badge ${toneClass(pres.tone)}`}
      title={`Anomaly detector status: ${anomaly?.status ?? "UNAVAILABLE"}`}
    >
      <span className="badge-dot" aria-hidden="true" />
      <span>{pres.badgeLabel}</span>
    </span>
  );
}
