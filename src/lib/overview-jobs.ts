export type OverviewJobsState = {
  active: boolean;
  source_ids: number[];
  sync: boolean;
  score: boolean;
  job_ids: string[];
};

export const IDLE_OVERVIEW_JOBS: OverviewJobsState = {
  active: false,
  source_ids: [],
  sync: false,
  score: false,
  job_ids: [],
};

export function normalizeOverviewJobs(raw: unknown): OverviewJobsState {
  if (!raw || typeof raw !== "object") {
    return IDLE_OVERVIEW_JOBS;
  }
  const record = raw as {
    active?: unknown;
    source_ids?: unknown;
    sync?: unknown;
    score?: unknown;
    job_ids?: unknown;
  };
  const sourceIds = Array.isArray(record.source_ids)
    ? [
        ...new Set(
          record.source_ids.filter(
            (value): value is number => Number.isInteger(value) && value > 0,
          ),
        ),
      ].sort((left, right) => left - right)
    : [];
  const sync = record.sync === true;
  const score = record.score === true;
  const jobIds = Array.isArray(record.job_ids)
    ? [
        ...new Set(
          record.job_ids
            .map((value) => (typeof value === "string" ? value.trim() : ""))
            .filter(Boolean),
        ),
      ]
    : [];
  const active =
    record.active === true || sourceIds.length > 0 || sync || score;
  return {
    active,
    source_ids: sourceIds,
    sync,
    score,
    job_ids: jobIds,
  };
}

export function reconcileTrackedJobIds(
  trackedJobIds: readonly string[],
  overviewJobs: OverviewJobsState,
): string[] {
  if (!trackedJobIds.length) return [];
  if (!overviewJobs.active && overviewJobs.job_ids.length === 0) {
    return [];
  }
  if (overviewJobs.job_ids.length === 0) {
    return [...trackedJobIds];
  }
  const activeSet = new Set(overviewJobs.job_ids);
  return trackedJobIds.filter((id) => activeSet.has(id));
}

export type OverviewPollingOptions = {
  discoverPreparing?: boolean;
  localScanningQueued?: boolean;
};

export function shouldPollOverviewJobs(
  activeView: string,
  overviewJobs: OverviewJobsState,
  trackedJobIds: readonly string[] = [],
  options: OverviewPollingOptions = {},
): boolean {
  if (activeView === "sources") {
    return (
      overviewJobs.active ||
      trackedJobIds.length > 0 ||
      Boolean(options.localScanningQueued)
    );
  }
  if (activeView === "discover") {
    return (
      overviewJobs.active ||
      trackedJobIds.length > 0 ||
      Boolean(options.discoverPreparing)
    );
  }
  return false;
}

export type SourcePreviewSummaryInput = {
  count: number;
  rawCount: number;
  pendingCatalogCount?: number;
};

export function formatSourcePreviewSummary({
  count,
  rawCount,
  pendingCatalogCount = 0,
}: SourcePreviewSummaryInput): string {
  if (rawCount === 0 && pendingCatalogCount === 0) {
    return "Preview found 0 recognizable books at that URL.";
  }
  if (count === 0 && pendingCatalogCount > 0) {
    return `Preview matched 0 confirmed genres across ${rawCount} book${rawCount === 1 ? "" : "s"}; ${pendingCatalogCount} untagged book${pendingCatalogCount === 1 ? "" : "s"} pending catalog verification during scanning.`;
  }
  if (count > 0 && pendingCatalogCount > 0) {
    return `Preview matched ${count} of ${rawCount} book${rawCount === 1 ? "" : "s"} (${pendingCatalogCount} untagged book${pendingCatalogCount === 1 ? "" : "s"} pending catalog verification during scanning).`;
  }
  if (count === 0) {
    return `Preview matched 0 of ${rawCount} book${rawCount === 1 ? "" : "s"}. Saving zero-match filters will keep existing candidates.`;
  }
  return `Preview matched ${count} of ${rawCount} book${rawCount === 1 ? "" : "s"}.`;
}
