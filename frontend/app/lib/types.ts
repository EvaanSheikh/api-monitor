export type KnownHealthState =
  | "PAUSED"
  | "UNKNOWN"
  | "STALE"
  | "DOWN"
  | "FAILING"
  | "DEGRADED"
  | "SLOW"
  | "OPERATIONAL";

export type HealthState = KnownHealthState | (string & {});

export type HttpMethod = "GET" | "HEAD";

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
}

export interface UserMeResponse {
  id: string;
  email: string;
}

export interface WorkspaceResponse {
  id: string;
  name: string;
  notification_email?: string | null;
}

export interface MonitorPayload {
  name: string;
  url: string;
  method: HttpMethod;
  interval_seconds: number;
  timeout_seconds: number;
  expected_status_code: number;
}

export interface MonitorResponse {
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
  config_version: number;
  lifecycle_version: number;
  health_state: HealthState;
  health_reason: string;
  adaptive_state: string;
  adaptive_reason: string;
  adaptive_interval_seconds: number;
  latest_execution?: ExecutionResponse | null;
}

export interface ExecutionResponse {
  id: string;
  monitor_id: string;
  scheduled_at: string;
  completed_at: string | null;
  status: string;
  status_code: number | null;
  response_time_ms: number | null;
  response_size_bytes: number | null;
  failure_code: string | null;
  config_version: number;
  lifecycle_version: number;
}

export type IncidentStatus = "OPEN" | "RESOLVED" | "SUPERSEDED" | (string & {});

export interface IncidentResponse {
  id: string;
  monitor_id: string;
  status: IncidentStatus;
  is_active: boolean;
  opened_at: string;
  resolved_at: string | null;
  failure_code: string | null;
  config_version: number;
  resolution_reason: string | null;
}

export interface WorkspaceAnalyticsResponse {
  total_monitors: number;
  active_monitors: number;
  total_executions: number;
  successful_executions: number;
  failed_executions: number;
  uptime_percentage: number;
  average_response_time_ms: number | null;
  active_incidents: number;
}

export interface MonitorAnalyticsResponse {
  monitor_id: string;
  total_executions: number;
  successful_executions: number;
  uptime_percentage: number;
  average_response_time_ms: number | null;
}

export type AnomalyStatus =
  | "READY"
  | "INSUFFICIENT_DATA"
  | "UNAVAILABLE"
  | "STALE"
  | "FAILED"
  | (string & {});

export type AnomalyLabel =
  | "NORMAL"
  | "ANOMALY"
  | "INSUFFICIENT_DATA"
  | "MODEL_UNAVAILABLE"
  | (string & {});

export interface AnomalyResponse {
  monitor_id: string;
  config_version: number;
  status: AnomalyStatus;
  is_anomaly: boolean;
  score: number;
  label: AnomalyLabel;
  reason: string;
  model_version: string;
  trained_at: string | null;
  is_stale: boolean;
}

export type NavTab = "overview" | "monitors" | "incidents" | "analytics";
