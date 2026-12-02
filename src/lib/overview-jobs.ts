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

export const TRACKED_JOB_POLL_INTERVAL_MS = 2500;

export type JobStatus = "queued" | "running" | "complete" | "failed";

export type NormalizedJobPayload = {
  id: string;
  kind: string;
  status: JobStatus;
  result: Record<string, unknown> | null;
  error: string | null;
};

export type TrackedJobsSnapshot = {
  active: boolean;
  jobIds: string[];
  scanningSourceIds: number[];
  sync: boolean;
  score: boolean;
};

export const IDLE_TRACKED_JOBS_SNAPSHOT: TrackedJobsSnapshot = {
  active: false,
  jobIds: [],
  scanningSourceIds: [],
  sync: false,
  score: false,
};

export function parseSourceJobKind(kind: string): number | null {
  if (!kind.startsWith("source:")) return null;
  const raw = kind.slice("source:".length).trim();
  if (!/^\d+$/.test(raw)) return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function normalizeJobPayload(
  raw: unknown,
  fallbackId = "",
): NormalizedJobPayload | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const record = raw as Record<string, unknown>;
  const id =
    typeof record.id === "string" && record.id.trim()
      ? record.id.trim()
      : fallbackId.trim();
  if (!id) return null;
  const kind = typeof record.kind === "string" ? record.kind : "";
  const statusRaw = record.status;
  const status: JobStatus =
    statusRaw === "queued" || statusRaw === "running" || statusRaw === "failed"
      ? statusRaw
      : statusRaw === "complete" || statusRaw === "completed"
        ? "complete"
        : "running";
  let result: Record<string, unknown> | null = null;
  if (
    record.result &&
    typeof record.result === "object" &&
    !Array.isArray(record.result)
  ) {
    result = record.result as Record<string, unknown>;
  } else if (typeof record.result === "string" && record.result.trim()) {
    try {
      const parsed = JSON.parse(record.result) as unknown;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        result = parsed as Record<string, unknown>;
      }
    } catch {
      result = null;
    }
  }
  const error =
    typeof record.error === "string" && record.error.trim()
      ? record.error
      : null;
  return { id, kind, status, result, error };
}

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

export function shouldPollTrackedJobs(
  activeView: string,
  trackedJobIds: readonly string[],
): boolean {
  return (
    (activeView === "sources" || activeView === "discover") &&
    trackedJobIds.length > 0
  );
}

/**
 * Fallback full-overview polling is used ONLY when no job ID is known to
 * report completion via `GET /api/jobs/[id]`.
 */
export function shouldPollOverviewJobs(
  activeView: string,
  overviewJobs: OverviewJobsState,
  trackedJobIds: readonly string[] = [],
  options: OverviewPollingOptions = {},
): boolean {
  if (trackedJobIds.length > 0 || overviewJobs.job_ids.length > 0) {
    return false;
  }
  if (activeView === "sources") {
    return overviewJobs.active || Boolean(options.localScanningQueued);
  }
  if (activeView === "discover") {
    return overviewJobs.active || Boolean(options.discoverPreparing);
  }
  return false;
}

type FetchLike = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

export type TrackedJobMeta = {
  sourceId?: number | null;
  kind?: string;
};

export type TrackedJobsPollerOptions = {
  fetchImpl?: FetchLike;
  getProfileHeaders: () => HeadersInit;
  onStateChange?: (state: TrackedJobsSnapshot) => void;
  onSettled: () => void | Promise<void>;
  onInvalidate: () => void | Promise<void>;
  onStop?: () => void;
  intervalMs?: number;
  setIntervalImpl?: (
    handler: () => void,
    timeoutMs: number,
  ) => ReturnType<typeof setInterval>;
  clearIntervalImpl?: (handle: ReturnType<typeof setInterval>) => void;
};

type TrackedEntry = {
  jobId: string;
  sourceId: number | null;
  kind: string;
};

export function createTrackedJobsPoller(options: TrackedJobsPollerOptions) {
  const send: FetchLike | undefined =
    options.fetchImpl ?? globalThis.fetch?.bind(globalThis);
  const intervalMs = options.intervalMs ?? TRACKED_JOB_POLL_INTERVAL_MS;
  const setTimer =
    options.setIntervalImpl ??
    ((handler, timeoutMs) => globalThis.setInterval(handler, timeoutMs));
  const clearTimer =
    options.clearIntervalImpl ??
    ((handle) => globalThis.clearInterval(handle));

  const entries = new Map<string, TrackedEntry>();
  const settledIds = new Set<string>();
  let timer: ReturnType<typeof setInterval> | null = null;
  let activeController: AbortController | null = null;
  let pollingActive = false;
  let generation = 0;
  let stoppedForAuthOrConflict = false;

  function buildSnapshot(): TrackedJobsSnapshot {
    if (entries.size === 0) return IDLE_TRACKED_JOBS_SNAPSHOT;
    const jobIds = [...entries.keys()];
    const sourceSet = new Set<number>();
    let sync = false;
    let score = false;
    for (const entry of entries.values()) {
      const sourceId = entry.sourceId ?? parseSourceJobKind(entry.kind);
      if (sourceId !== null) sourceSet.add(sourceId);
      if (entry.kind === "sync" || entry.kind === "sync_due") sync = true;
      if (entry.kind === "score" || entry.kind === "rebuild_embeddings") {
        score = true;
      }
    }
    return {
      active: true,
      jobIds,
      scanningSourceIds: [...sourceSet].sort((left, right) => left - right),
      sync,
      score,
    };
  }

  function emitState() {
    options.onStateChange?.(buildSnapshot());
  }

  function clearScheduledTimer() {
    if (timer !== null) {
      clearTimer(timer);
      timer = null;
    }
  }

  function scheduleTimer() {
    clearScheduledTimer();
    if (!pollingActive || stoppedForAuthOrConflict || entries.size === 0) {
      return;
    }
    timer = setTimer(() => {
      void pollOnce();
    }, intervalMs);
  }

  function abortInFlight() {
    if (!activeController) return;
    generation += 1;
    activeController.abort();
    activeController = null;
  }

  function stop() {
    pollingActive = false;
    clearScheduledTimer();
    abortInFlight();
  }

  function reset() {
    generation += 1;
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
    clearScheduledTimer();
    entries.clear();
    settledIds.clear();
    stoppedForAuthOrConflict = false;
    emitState();
  }

  function trackJob(rawJobId: unknown, meta: TrackedJobMeta = {}) {
    const jobId = typeof rawJobId === "string" ? rawJobId.trim() : "";
    if (!jobId) return;
    settledIds.delete(jobId);
    stoppedForAuthOrConflict = false;
    const existing = entries.get(jobId);
    const validSourceId =
      typeof meta.sourceId === "number" &&
      Number.isInteger(meta.sourceId) &&
      meta.sourceId > 0
        ? meta.sourceId
        : null;
    const kind =
      meta.kind?.trim() ||
      (validSourceId !== null ? `source:${validSourceId}` : "") ||
      existing?.kind ||
      "";
    const sourceId =
      validSourceId ?? parseSourceJobKind(kind) ?? existing?.sourceId ?? null;
    entries.set(jobId, { jobId, sourceId, kind });
    emitState();
    if (pollingActive && timer === null) {
      scheduleTimer();
    }
  }

  function syncOverviewJobs(overviewJobs: OverviewJobsState) {
    const overviewIdSet = new Set(overviewJobs.job_ids);
    for (const id of [...settledIds]) {
      if (!overviewIdSet.has(id)) {
        settledIds.delete(id);
      }
    }
    const inferredSingleSourceId =
      overviewJobs.job_ids.length === 1 &&
      overviewJobs.source_ids.length === 1 &&
      !overviewJobs.sync &&
      !overviewJobs.score
        ? overviewJobs.source_ids[0]
        : null;
    let changed = false;
    for (const id of overviewJobs.job_ids) {
      if (settledIds.has(id) || entries.has(id)) continue;
      const inferredKind =
        inferredSingleSourceId !== null
          ? `source:${inferredSingleSourceId}`
          : overviewJobs.sync &&
              overviewJobs.source_ids.length === 0 &&
              !overviewJobs.score
            ? "sync"
            : overviewJobs.score &&
                overviewJobs.source_ids.length === 0 &&
                !overviewJobs.sync
              ? "score"
              : "";
      entries.set(id, {
        jobId: id,
        sourceId: inferredSingleSourceId,
        kind: inferredKind,
      });
      changed = true;
    }
    if (changed) {
      emitState();
      if (pollingActive && timer === null) {
        scheduleTimer();
      }
    }
  }

  async function pollOnce(): Promise<void> {
    if (
      !send ||
      stoppedForAuthOrConflict ||
      activeController !== null ||
      entries.size === 0
    ) {
      return;
    }
    const requestGeneration = ++generation;
    const controller = new AbortController();
    activeController = controller;
    const idsToPoll = [...entries.keys()];
    try {
      const outcomes = await Promise.all(
        idsToPoll.map(async (jobId) => {
          const response = await send(
            `/api/jobs/${encodeURIComponent(jobId)}`,
            {
              headers: options.getProfileHeaders(),
              signal: controller.signal,
            },
          );
          return { jobId, response };
        }),
      );
      if (controller.signal.aborted || requestGeneration !== generation) return;
      if (
        outcomes.some(
          ({ response }) =>
            response.status === 401 || response.status === 409,
        )
      ) {
        stoppedForAuthOrConflict = true;
        entries.clear();
        emitState();
        stop();
        options.onStop?.();
        await options.onInvalidate();
        return;
      }

      let anySettled = false;
      let anyUpdated = false;
      for (const { jobId, response } of outcomes) {
        if (response.status === 404) {
          if (entries.delete(jobId)) {
            settledIds.add(jobId);
            anySettled = true;
          }
          continue;
        }
        if (!response.ok) {
          continue;
        }
        const raw = (await response.json()) as unknown;
        if (controller.signal.aborted || requestGeneration !== generation) {
          return;
        }
        const normalized = normalizeJobPayload(raw, jobId);
        if (!normalized) continue;
        if (
          normalized.status === "complete" ||
          normalized.status === "failed"
        ) {
          if (entries.delete(jobId)) {
            settledIds.add(jobId);
            anySettled = true;
          }
          if (
            normalized.status === "complete" &&
            normalized.result &&
            typeof normalized.result.score_job_id === "string" &&
            normalized.result.score_job_id.trim()
          ) {
            const followId = normalized.result.score_job_id.trim();
            if (!settledIds.has(followId) && !entries.has(followId)) {
              entries.set(followId, {
                jobId: followId,
                sourceId: null,
                kind: "score",
              });
              anyUpdated = true;
            }
          }
          continue;
        }
        const current = entries.get(jobId);
        if (current) {
          const nextKind = normalized.kind || current.kind;
          const nextSourceId =
            parseSourceJobKind(nextKind) ?? current.sourceId;
          if (nextKind !== current.kind || nextSourceId !== current.sourceId) {
            entries.set(jobId, {
              jobId,
              sourceId: nextSourceId,
              kind: nextKind,
            });
            anyUpdated = true;
          }
        }
      }

      if (anySettled || anyUpdated) {
        emitState();
      }
      if (entries.size === 0) {
        clearScheduledTimer();
        if (anySettled) {
          await options.onSettled();
        }
      }
    } catch {
      // Aborted requests and transient network errors preserve tracked IDs for the next tick.
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
    }
  }

  function start() {
    if (stoppedForAuthOrConflict) return () => stop();
    pollingActive = true;
    if (timer === null && entries.size > 0) {
      scheduleTimer();
    }
    return () => {
      stop();
    };
  }

  return {
    start,
    stop,
    reset,
    abortInFlight,
    pollOnce,
    trackJob,
    syncOverviewJobs,
    getSnapshot: buildSnapshot,
  };
}

export type SourcePreviewSummaryInput = {
  count: number;
  rawCount: number;
  untaggedCount?: number;
  includeGenres: string;
};

export function formatSourcePreviewSummary(
  preview: SourcePreviewSummaryInput,
): string {
  const untaggedCount = preview.untaggedCount ?? 0;
  const hasInclude = preview.includeGenres.trim().length > 0;
  if (hasInclude && untaggedCount > 0 && preview.rawCount > 0) {
    return preview.count === 0
      ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} directly; ${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} will be verified in catalog audits.`
      : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} (${untaggedCount} untagged queued for catalog verification).`;
  }
  return preview.count === 0
    ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}. Saving zero-match filters will keep existing candidates.`
    : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}.`;
}
