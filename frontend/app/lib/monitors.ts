import type { MonitorResponse } from "./types";

export type MonitorSortKey = "severity" | "name" | "adaptive" | "interval";

export interface MonitorFilterOptions {
  searchQuery?: string;
  stateFilter?: string;
  methodFilter?: string;
  sortBy?: MonitorSortKey;
}

export function filterAndSortMonitors(
  monitors: readonly MonitorResponse[],
  options: MonitorFilterOptions,
  getSeverityRank: (state: string) => number,
): MonitorResponse[] {
  const query = (options.searchQuery ?? "").trim().toLowerCase();
  const stateFilter = options.stateFilter ?? "ALL";
  const methodFilter = options.methodFilter ?? "ALL";
  const sortBy = options.sortBy ?? "severity";

  const filtered = monitors.filter((m) => {
    if (stateFilter !== "ALL" && m.health_state.toUpperCase() !== stateFilter) {
      return false;
    }
    if (methodFilter !== "ALL" && m.method.toUpperCase() !== methodFilter) {
      return false;
    }
    if (query) {
      const matchName = m.name.toLowerCase().includes(query);
      const matchUrl = m.url.toLowerCase().includes(query);
      const matchReason = (m.health_reason || "").toLowerCase().includes(query);
      if (!matchName && !matchUrl && !matchReason) {
        return false;
      }
    }
    return true;
  });

  return filtered.sort((a, b) => {
    if (sortBy === "severity") {
      const diff = getSeverityRank(a.health_state) - getSeverityRank(b.health_state);
      if (diff !== 0) return diff;
      return a.name.localeCompare(b.name);
    }
    if (sortBy === "name") {
      return a.name.localeCompare(b.name);
    }
    if (sortBy === "adaptive") {
      return a.adaptive_interval_seconds - b.adaptive_interval_seconds;
    }
    return a.interval_seconds - b.interval_seconds;
  });
}
