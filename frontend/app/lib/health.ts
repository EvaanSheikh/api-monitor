import type {
  AnomalyResponse,
  HealthState,
  IncidentResponse,
  KnownHealthState,
} from "./types";

export type SemanticTone =
  | "ok"
  | "caution"
  | "warning"
  | "danger"
  | "stale"
  | "paused"
  | "neutral";

export interface HealthPresentation {
  key: string;
  label: string;
  tone: SemanticTone;
  symbol: string;
  severityRank: number;
}

export const KNOWN_HEALTH_STATES: readonly KnownHealthState[] = [
  "DOWN",
  "FAILING",
  "DEGRADED",
  "SLOW",
  "STALE",
  "UNKNOWN",
  "PAUSED",
  "OPERATIONAL",
] as const;

const HEALTH_MAP: Record<KnownHealthState, HealthPresentation> = {
  DOWN: {
    key: "DOWN",
    label: "Down",
    tone: "danger",
    symbol: "!",
    severityRank: 0,
  },
  FAILING: {
    key: "FAILING",
    label: "Failing",
    tone: "danger",
    symbol: "^",
    severityRank: 1,
  },
  DEGRADED: {
    key: "DEGRADED",
    label: "Degraded",
    tone: "warning",
    symbol: "~",
    severityRank: 2,
  },
  SLOW: {
    key: "SLOW",
    label: "Slow",
    tone: "caution",
    symbol: "t",
    severityRank: 3,
  },
  STALE: {
    key: "STALE",
    label: "Stale",
    tone: "stale",
    symbol: "*",
    severityRank: 4,
  },
  UNKNOWN: {
    key: "UNKNOWN",
    label: "Unknown",
    tone: "neutral",
    symbol: "?",
    severityRank: 5,
  },
  PAUSED: {
    key: "PAUSED",
    label: "Paused",
    tone: "paused",
    symbol: "||",
    severityRank: 6,
  },
  OPERATIONAL: {
    key: "OPERATIONAL",
    label: "Operational",
    tone: "ok",
    symbol: "+",
    severityRank: 7,
  },
};

function humanizeToken(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function getHealthPresentation(
  state: HealthState | string | null | undefined,
): HealthPresentation {
  const normalized = typeof state === "string" ? state.trim().toUpperCase() : "";
  if (normalized in HEALTH_MAP) {
    return HEALTH_MAP[normalized as KnownHealthState];
  }
  return {
    key: normalized || "UNKNOWN",
    label: normalized ? humanizeToken(normalized) : "Unknown",
    tone: "neutral",
    symbol: "?",
    severityRank: 8,
  };
}

export interface IncidentPresentation {
  statusKey: string;
  label: string;
  tone: SemanticTone;
}

export function getIncidentPresentation(
  incident: Pick<IncidentResponse, "status" | "is_active">,
): IncidentPresentation {
  const normalized = (incident.status || "").trim().toUpperCase();
  if (normalized === "OPEN" || (normalized === "" && incident.is_active)) {
    return { statusKey: "OPEN", label: "Open", tone: "danger" };
  }
  if (normalized === "RESOLVED") {
    return { statusKey: "RESOLVED", label: "Resolved", tone: "ok" };
  }
  if (normalized === "SUPERSEDED") {
    return { statusKey: "SUPERSEDED", label: "Superseded", tone: "neutral" };
  }
  return {
    statusKey: normalized || "UNKNOWN",
    label: normalized ? humanizeToken(normalized) : "Unknown",
    tone: "neutral",
  };
}

const REASON_LABELS: Record<string, string> = {
  RECOVERY_CONFIRMED: "Recovery confirmed",
  ENDPOINT_RECOVERED: "Endpoint recovered",
  CONFIG_CHANGED: "Configuration changed",
  CONFIG_SUPERSEDED: "Superseded by configuration change",
  MONITOR_PAUSED: "Monitor paused",
  LIFECYCLE_SUPERSEDED: "Superseded by pause/resume lifecycle",
  TIMEOUT: "Request timed out",
  CONNECTION_ERROR: "Connection error",
  HTTP_STATUS_MISMATCH: "Unexpected HTTP status",
  SSRF_BLOCKED: "Destination blocked by security policy",
  WORKER_LOST: "Worker lease expired before completion",
  REDIRECT_LIMIT_EXCEEDED: "Exceeded maximum redirects",
};

export function formatCodeLabel(code: string | null | undefined): string {
  if (!code) {
    return "—";
  }
  const normalized = code.trim().toUpperCase();
  if (normalized in REASON_LABELS) {
    return REASON_LABELS[normalized];
  }
  return humanizeToken(normalized);
}

export function getAdaptivePresentation(
  adaptiveState: string | null | undefined,
): { label: string; tone: SemanticTone } {
  const normalized = (adaptiveState || "").trim().toUpperCase();
  switch (normalized) {
    case "BASELINE":
      return { label: "Baseline", tone: "neutral" };
    case "ACCELERATED":
      return { label: "Accelerated", tone: "warning" };
    case "RECOVERING":
      return { label: "Recovering", tone: "caution" };
    case "BACKOFF":
      return { label: "Backed off", tone: "danger" };
    case "PAUSED":
      return { label: "Paused", tone: "paused" };
    default:
      return {
        label: normalized ? humanizeToken(normalized) : "Baseline",
        tone: "neutral",
      };
  }
}

export interface AnomalyPresentation {
  badgeLabel: string;
  tone: SemanticTone;
  headline: string;
  detail: string;
  showScore: boolean;
}

export function getAnomalyPresentation(
  anomaly: AnomalyResponse | null | undefined,
): AnomalyPresentation {
  if (!anomaly) {
    return {
      badgeLabel: "Not Loaded",
      tone: "neutral",
      headline: "Anomaly snapshot unavailable",
      detail: "No anomaly telemetry has been retrieved yet.",
      showScore: false,
    };
  }

  const status = (anomaly.status || "").toUpperCase();
  const label = (anomaly.label || "").toUpperCase();

  if (status === "READY" && !anomaly.is_stale) {
    if (anomaly.is_anomaly || label === "ANOMALY") {
      return {
        badgeLabel: "Anomaly Detected",
        tone: "warning",
        headline: "Unusual latency/failure pattern detected",
        detail: anomaly.reason || "Recent behavior deviates from historical baseline.",
        showScore: Number.isFinite(anomaly.score),
      };
    }
    return {
      badgeLabel: "Normal",
      tone: "ok",
      headline: "Within baseline expectations",
      detail: anomaly.reason || "No statistical anomalies detected.",
      showScore: Number.isFinite(anomaly.score),
    };
  }

  if (status === "FAILED") {
    return {
      badgeLabel: "Model Failed",
      tone: "danger",
      headline: "Background anomaly training failed",
      detail:
        anomaly.reason || "The latest background model training run failed.",
      showScore: false,
    };
  }

  if (status === "INSUFFICIENT_DATA" || label === "INSUFFICIENT_DATA") {
    return {
      badgeLabel: "Insufficient Data",
      tone: "neutral",
      headline: "Baseline still collecting samples",
      detail:
        anomaly.reason ||
        "More completed executions are required before anomaly scoring is active.",
      showScore: false,
    };
  }

  if (status === "TRAINING") {
    return {
      badgeLabel: "Training",
      tone: "caution",
      headline: "Anomaly baseline training in progress",
      detail:
        anomaly.reason || "Background worker is fitting the current baseline.",
      showScore: false,
    };
  }

  if (status === "UNAVAILABLE" || status === "MODEL_UNAVAILABLE") {
    return {
      badgeLabel: "Unavailable",
      tone: "neutral",
      headline: "Anomaly model not ready",
      detail: anomaly.reason || "No trained anomaly snapshot is currently active.",
      showScore: false,
    };
  }

  if (status === "STALE" || anomaly.is_stale) {
    return {
      badgeLabel: "Stale Snapshot",
      tone: "stale",
      headline: "Anomaly model needs retraining",
      detail:
        anomaly.reason ||
        "Snapshot was trained for an older configuration or cadence window.",
      showScore: status === "READY" && Number.isFinite(anomaly.score),
    };
  }

  return {
    badgeLabel: "Unavailable",
    tone: "neutral",
    headline: "Anomaly model not ready",
    detail: anomaly.reason || "No trained anomaly snapshot is currently active.",
    showScore: false,
  };
}
