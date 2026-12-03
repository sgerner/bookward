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
export const JOB_MAX_CONSECUTIVE_POLL_ERRORS = 5;
const MAX_FOLLOWUP_DEPTH = 4;
const MAX_BATCH_FOLLOWUP_DEPTH = 100;
const MAX_SETTLED_ID_HISTORY = 256;
const VALID_JOB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

export type JobStatus = "queued" | "running" | "complete" | "failed";

export type NormalizedJobPayload = {
  id: string;
  kind: string;
  status: JobStatus;
  result: Record<string, unknown> | null;
  error: string | null;
};

export type SettledJobSummary = {
  id: string;
  kind: string;
  sourceId: number | null;
};

export type TrackedJobsSnapshot = {
  active: boolean;
  jobIds: string[];
  scanningSourceIds: number[];
  sync: boolean;
  score: boolean;
  settledJobIds?: string[];
  settledJobs?: SettledJobSummary[];
};

export const IDLE_TRACKED_JOBS_SNAPSHOT: TrackedJobsSnapshot = {
  active: false,
  jobIds: [],
  scanningSourceIds: [],
  sync: false,
  score: false,
};

export function isValidJobId(value: unknown): value is string {
  return typeof value === "string" && VALID_JOB_ID_RE.test(value.trim());
}

export function parseSourceJobKind(
  kind: string | null | undefined,
): number | null {
  if (!kind || !kind.startsWith("source:")) return null;
  const raw = kind.slice("source:".length).trim();
  if (!/^[1-9]\d*$/.test(raw)) return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function normalizePolledJobStatus(payload: {
  status?: unknown;
  error?: unknown;
  finished_at?: unknown;
}): JobStatus {
  const raw =
    typeof payload.status === "string"
      ? payload.status.trim().toLowerCase()
      : "";
  if (raw === "queued" || raw === "running") return raw;
  if (raw === "complete" || raw === "completed" || raw === "done") {
    return "complete";
  }
  if (
    raw === "failed" ||
    raw === "error" ||
    raw === "cancelled" ||
    raw === "canceled" ||
    raw === "aborted"
  ) {
    return "failed";
  }
  if (typeof payload.error === "string" && payload.error.trim()) {
    return "failed";
  }
  if (typeof payload.finished_at === "string" && payload.finished_at.trim()) {
    return "complete";
  }
  return "queued";
}

function parseResultObject(rawResult: unknown): Record<string, unknown> | null {
  if (!rawResult) return null;
  if (typeof rawResult === "string") {
    const trimmed = rawResult.trim();
    if (!trimmed) return null;
    try {
      const parsed = JSON.parse(trimmed) as unknown;
      return parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? (parsed as Record<string, unknown>)
        : null;
    } catch {
      return null;
    }
  }
  if (typeof rawResult === "object" && !Array.isArray(rawResult)) {
    return rawResult as Record<string, unknown>;
  }
  return null;
}

export function extractEmbeddedResultFailure(
  result: Record<string, unknown> | null,
): string | null {
  if (!result) return null;
  const channels = Array.isArray(result.channels) ? result.channels : [];
  const failedChannels = channels.filter(
    (entry): entry is { channel?: unknown; status?: unknown; error?: unknown } =>
      Boolean(
        entry &&
          typeof entry === "object" &&
          (entry as { status?: unknown }).status === "failed",
      ),
  );
  if (failedChannels.length) {
    return failedChannels
      .map((entry) => {
        const label =
          entry.channel === "discord"
            ? "Discord"
            : entry.channel === "email"
              ? "Email"
              : String(entry.channel || "Channel");
        const detail =
          typeof entry.error === "string" && entry.error.trim()
            ? entry.error.trim()
            : "";
        return detail ? `${label}: ${detail}` : `${label} delivery failed.`;
      })
      .join(" ");
  }
  const deliveries = Array.isArray(result.deliveries) ? result.deliveries : [];
  const failedDelivery = deliveries.find(
    (entry): entry is { status?: unknown; error?: unknown } =>
      Boolean(
        entry &&
          typeof entry === "object" &&
          (entry as { status?: unknown }).status === "failed" &&
          typeof (entry as { error?: unknown }).error === "string" &&
          (entry as { error: string }).error.trim(),
      ),
  );
  if (result.status === "failed") {
    if (typeof result.error === "string" && result.error.trim()) {
      return result.error.trim();
    }
    if (failedDelivery?.error) {
      return String(failedDelivery.error).trim();
    }
    if (result.reason === "retry_limit_reached") {
      return "Digest delivery reached the automatic retry limit.";
    }
    return "The background action could not be completed.";
  }
  return null;
}

export type SettledTrackedJob = {
  id: string;
  kind: string;
  actionKey: string;
  sourceId: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  pollExhausted: boolean;
};

export type SettledTrackedJobsBatch = {
  completed: SettledTrackedJob[];
  failed: SettledTrackedJob[];
  dropped: SettledTrackedJob[];
  shouldRefreshWorkspace: boolean;
};

export function formatFailedJobNotice(job: {
  kind?: string;
  actionKey?: string;
  sourceId?: number | null;
  error?: string | null;
}): string {
  const cleaned = job.error?.trim();
  if (cleaned) return cleaned;
  const kind = job.kind ?? "";
  const actionKey = job.actionKey ?? "";
  if (kind === "sync" || actionKey === "sync") {
    return "Recommendation refresh failed.";
  }
  if (kind === "rebuild_embeddings" || actionKey === "rebuild-embeddings") {
    return "Embedding rebuild failed.";
  }
  if (kind.startsWith("source:") || (job.sourceId ?? null) !== null) {
    return "Source scan failed.";
  }
  if (kind === "candidate_quality" || actionKey.startsWith("catalog-audit-")) {
    return "Catalog audit failed.";
  }
  if (
    kind.startsWith("digest:") ||
    kind.startsWith("notification_retry:") ||
    actionKey.startsWith("digest-")
  ) {
    return "Digest could not be delivered.";
  }
  return "A background update could not be completed.";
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
  const result = parseResultObject(record.result);
  const directError =
    typeof record.error === "string" && record.error.trim()
      ? record.error.trim()
      : null;
  const rawStatus = normalizePolledJobStatus(record);
  const embeddedFailure =
    rawStatus === "complete" ? extractEmbeddedResultFailure(result) : null;
  const status: JobStatus = embeddedFailure ? "failed" : rawStatus;
  return {
    id,
    kind,
    status,
    result,
    error: directError ?? embeddedFailure,
  };
}

export function normalizeOverviewJobs(raw: unknown): OverviewJobsState {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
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

/**
 * Reconciles initial/hydrated `overviewJobs` against jobs that have already
 * settled, failed, or dropped in the client poller so pending indicators clear
 * immediately even if the engine cannot be refreshed during a prolonged outage.
 */
export function resolveEffectiveOverviewJobs(
  overviewJobs: OverviewJobsState,
  snapshot: TrackedJobsSnapshot,
): OverviewJobsState {
  if (!overviewJobs.active && overviewJobs.job_ids.length === 0) {
    return IDLE_OVERVIEW_JOBS;
  }
  const settledIds = snapshot.settledJobIds ?? [];
  if (settledIds.length === 0 || overviewJobs.job_ids.length === 0) {
    return overviewJobs;
  }
  const settledSet = new Set(settledIds);
  const remainingJobIds = overviewJobs.job_ids.filter(
    (id) => !settledSet.has(id),
  );
  if (remainingJobIds.length === 0) {
    return IDLE_OVERVIEW_JOBS;
  }

  const settledJobs = snapshot.settledJobs ?? [];
  const settledSourceIds = new Set<number>();
  let settledSync = false;
  let settledScore = false;
  for (const job of settledJobs) {
    if (!overviewJobs.job_ids.includes(job.id)) continue;
    const srcId = job.sourceId ?? parseSourceJobKind(job.kind);
    if (srcId !== null) settledSourceIds.add(srcId);
    if (job.kind === "sync" || job.kind === "sync_due") settledSync = true;
    if (job.kind === "score" || job.kind === "rebuild_embeddings") {
      settledScore = true;
    }
  }

  const activeSourceSet = new Set(snapshot.scanningSourceIds);
  const sourceIds = overviewJobs.source_ids.filter(
    (id) => activeSourceSet.has(id) || !settledSourceIds.has(id),
  );
  const sync = overviewJobs.sync && (snapshot.sync || !settledSync);
  const score = overviewJobs.score && (snapshot.score || !settledScore);
  const active =
    sourceIds.length > 0 || sync || score || remainingJobIds.length > 0;
  return {
    active,
    source_ids: sourceIds,
    sync,
    score,
    job_ids: remainingJobIds,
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
  actionKey?: string;
  skipIfSettled?: boolean;
};

export type TrackedJobsPollerOptions = {
  fetchImpl?: FetchLike;
  getProfileHeaders: () => HeadersInit;
  onStateChange?: (state: TrackedJobsSnapshot) => void;
  onSettled: (batch: SettledTrackedJobsBatch) => void | Promise<void>;
  onFailureNotice?: (message: string, job: SettledTrackedJob) => void;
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
  actionKey: string;
  followupDepth: number;
  consecutivePollErrors: number;
  inFlight: boolean;
  abortController: AbortController | null;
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
  const settledHistory = new Map<string, SettledJobSummary>();
  let timer: ReturnType<typeof setInterval> | null = null;
  let pollingActive = false;
  let generation = 0;
  let stoppedForAuthOrConflict = false;
  let pendingWorkspaceRefresh = false;

  function rememberSettled(
    id: string,
    summary?: { kind?: string; sourceId?: number | null },
  ) {
    if (settledHistory.has(id)) {
      settledHistory.delete(id);
    }
    settledHistory.set(id, {
      id,
      kind: summary?.kind ?? "",
      sourceId: summary?.sourceId ?? null,
    });
    while (settledHistory.size > MAX_SETTLED_ID_HISTORY) {
      const oldest = settledHistory.keys().next().value;
      if (oldest === undefined) break;
      settledHistory.delete(oldest);
    }
  }

  function buildSnapshot(): TrackedJobsSnapshot {
    const settledExtras =
      settledHistory.size > 0
        ? {
            settledJobIds: [...settledHistory.keys()],
            settledJobs: [...settledHistory.values()],
          }
        : {};
    if (entries.size === 0) {
      return settledHistory.size > 0
        ? { ...IDLE_TRACKED_JOBS_SNAPSHOT, ...settledExtras }
        : IDLE_TRACKED_JOBS_SNAPSHOT;
    }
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
      ...settledExtras,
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

  function ensureTimer() {
    if (
      timer !== null ||
      !pollingActive ||
      stoppedForAuthOrConflict ||
      entries.size === 0
    ) {
      return;
    }
    timer = setTimer(() => {
      void pollOnce();
    }, intervalMs);
  }

  function abortInFlight() {
    let abortedAny = false;
    for (const entry of entries.values()) {
      if (entry.abortController) {
        entry.abortController.abort();
        entry.abortController = null;
        abortedAny = true;
      }
      entry.inFlight = false;
    }
    if (abortedAny) {
      generation += 1;
    }
  }

  function stop() {
    pollingActive = false;
    clearScheduledTimer();
    abortInFlight();
  }

  function reset() {
    generation += 1;
    abortInFlight();
    clearScheduledTimer();
    entries.clear();
    settledHistory.clear();
    stoppedForAuthOrConflict = false;
    pendingWorkspaceRefresh = false;
    emitState();
  }

  function registerEntry(
    rawJobId: unknown,
    meta: TrackedJobMeta = {},
    followupDepth = 0,
  ): boolean {
    const jobId = typeof rawJobId === "string" ? rawJobId.trim() : "";
    if (!isValidJobId(jobId)) return false;
    if ((followupDepth > 0 || meta.skipIfSettled) && settledHistory.has(jobId)) {
      return false;
    }
    if (followupDepth === 0 && !meta.skipIfSettled) {
      settledHistory.delete(jobId);
    }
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
    const actionKey = meta.actionKey?.trim() || existing?.actionKey || "";

    if (existing) {
      existing.kind = kind;
      existing.sourceId = sourceId;
      if (actionKey) existing.actionKey = actionKey;
      if (followupDepth === 0 && !meta.skipIfSettled) {
        existing.consecutivePollErrors = 0;
      }
      return true;
    }

    entries.set(jobId, {
      jobId,
      sourceId,
      kind,
      actionKey,
      followupDepth,
      consecutivePollErrors: 0,
      inFlight: false,
      abortController: null,
    });
    return true;
  }

  function trackJob(rawJobId: unknown, meta: TrackedJobMeta = {}) {
    if (!registerEntry(rawJobId, meta, 0)) return;
    emitState();
    ensureTimer();
  }

  function syncOverviewJobs(overviewJobs: OverviewJobsState) {
    const inferredSingleSourceId =
      overviewJobs.job_ids.length === 1 &&
      overviewJobs.source_ids.length === 1 &&
      !overviewJobs.sync &&
      !overviewJobs.score
        ? overviewJobs.source_ids[0]
        : null;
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
    let changed = false;
    for (const id of overviewJobs.job_ids) {
      if (settledHistory.has(id) || entries.has(id)) continue;
      if (
        registerEntry(
          id,
          {
            sourceId: inferredSingleSourceId,
            kind: inferredKind,
            skipIfSettled: true,
          },
          0,
        )
      ) {
        changed = true;
      }
    }
    if (changed) {
      emitState();
      ensureTimer();
    }
  }

  function toSettledRecord(
    entry: TrackedEntry,
    result: Record<string, unknown> | null,
    error: string | null,
    pollExhausted: boolean,
  ): SettledTrackedJob {
    return {
      id: entry.jobId,
      kind: entry.kind,
      actionKey: entry.actionKey,
      sourceId: entry.sourceId,
      result,
      error,
      pollExhausted,
    };
  }

  async function pollOnce(): Promise<void> {
    if (!send || stoppedForAuthOrConflict) return;
    if (entries.size === 0) {
      clearScheduledTimer();
      return;
    }
    const entriesToPoll = [...entries.values()].filter(
      (entry) => !entry.inFlight,
    );
    if (entriesToPoll.length === 0) return;

    const pollGeneration = generation;
    const completed: SettledTrackedJob[] = [];
    const failed: SettledTrackedJob[] = [];
    const dropped: SettledTrackedJob[] = [];
    let authOrConflict = false;
    let stateChanged = false;
    const headers = options.getProfileHeaders();

    await Promise.all(
      entriesToPoll.map(async (entry) => {
        const controller = new AbortController();
        entry.inFlight = true;
        entry.abortController = controller;
        try {
          const response = await send(
            `/api/jobs/${encodeURIComponent(entry.jobId)}`,
            {
              headers,
              signal: controller.signal,
            },
          );
          const payload = ((await response.json().catch(() => ({}))) ??
            {}) as Record<string, unknown>;

          if (
            pollGeneration !== generation ||
            controller.signal.aborted ||
            entries.get(entry.jobId) !== entry
          ) {
            return;
          }

          if (response.status === 401 || response.status === 409) {
            authOrConflict = true;
            return;
          }

          if (!response.ok) {
            if (response.status === 400 || response.status === 404) {
              entries.delete(entry.jobId);
              rememberSettled(entry.jobId, entry);
              stateChanged = true;
              dropped.push(toSettledRecord(entry, null, null, false));
              return;
            }
            entry.consecutivePollErrors += 1;
            if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
              entries.delete(entry.jobId);
              rememberSettled(entry.jobId, entry);
              stateChanged = true;
              const errDetail =
                typeof payload.message === "string" && payload.message.trim()
                  ? payload.message.trim()
                  : typeof payload.detail === "string" && payload.detail.trim()
                    ? payload.detail.trim()
                    : "Job status could not be verified.";
              failed.push(toSettledRecord(entry, null, errDetail, true));
            }
            return;
          }

          entry.consecutivePollErrors = 0;
          const normalized = normalizeJobPayload(payload, entry.jobId);
          if (!normalized) return;

          if (normalized.kind && normalized.kind !== entry.kind) {
            entry.kind = normalized.kind;
            stateChanged = true;
          }
          const parsedSourceId = parseSourceJobKind(entry.kind);
          if (parsedSourceId !== null && entry.sourceId !== parsedSourceId) {
            entry.sourceId = parsedSourceId;
            stateChanged = true;
          }

          if (
            normalized.status !== "complete" &&
            normalized.status !== "failed"
          ) {
            return;
          }

          entries.delete(entry.jobId);
          rememberSettled(entry.jobId, entry);
          stateChanged = true;

          if (normalized.status === "failed") {
            pendingWorkspaceRefresh = true;
            failed.push(
              toSettledRecord(
                entry,
                normalized.result,
                normalized.error,
                false,
              ),
            );
            return;
          }

          pendingWorkspaceRefresh = true;
          completed.push(
            toSettledRecord(entry, normalized.result, null, false),
          );

          const result = normalized.result;
          if (result) {
            const rawBatchFollowup = result.followup_job_id;
            if (
              isValidJobId(rawBatchFollowup) &&
              rawBatchFollowup.trim() !== entry.jobId &&
              entry.followupDepth < MAX_BATCH_FOLLOWUP_DEPTH
            ) {
              if (
                registerEntry(
                  rawBatchFollowup,
                  {
                    sourceId: entry.sourceId,
                    kind: entry.kind || undefined,
                    actionKey: entry.actionKey || undefined,
                    skipIfSettled: true,
                  },
                  entry.followupDepth + 1,
                )
              ) {
                stateChanged = true;
              }
            }
            if (entry.followupDepth < MAX_FOLLOWUP_DEPTH) {
              for (const followupKey of ["score_job_id", "job_id"] as const) {
                const followId = result[followupKey];
                if (
                  isValidJobId(followId) &&
                  followId.trim() !== entry.jobId
                ) {
                  if (
                    registerEntry(
                      followId,
                      {
                        kind:
                          followupKey === "score_job_id" ||
                          entry.kind === "goodreads_rss"
                            ? "score"
                            : undefined,
                        skipIfSettled: true,
                      },
                      entry.followupDepth + 1,
                    )
                  ) {
                    stateChanged = true;
                  }
                }
              }
            }
          }
        } catch {
          if (
            pollGeneration !== generation ||
            controller.signal.aborted ||
            entries.get(entry.jobId) !== entry
          ) {
            return;
          }
          entry.consecutivePollErrors += 1;
          if (entry.consecutivePollErrors >= JOB_MAX_CONSECUTIVE_POLL_ERRORS) {
            entries.delete(entry.jobId);
            rememberSettled(entry.jobId, entry);
            stateChanged = true;
            failed.push(
              toSettledRecord(
                entry,
                null,
                "Bookward's recommendation engine is unavailable.",
                true,
              ),
            );
          }
        } finally {
          if (entry.abortController === controller) {
            entry.abortController = null;
          }
          entry.inFlight = false;
        }
      }),
    );

    if (pollGeneration !== generation) return;

    if (authOrConflict) {
      stoppedForAuthOrConflict = true;
      for (const [id, entry] of entries) {
        rememberSettled(id, entry);
      }
      entries.clear();
      pendingWorkspaceRefresh = false;
      emitState();
      stop();
      options.onStop?.();
      await options.onInvalidate();
      return;
    }

    if (entries.size === 0) {
      clearScheduledTimer();
    } else {
      ensureTimer();
    }

    if (stateChanged) {
      emitState();
    }

    for (const job of failed) {
      options.onFailureNotice?.(formatFailedJobNotice(job), job);
    }

    if (
      entries.size === 0 &&
      (completed.length > 0 || failed.length > 0 || dropped.length > 0)
    ) {
      const shouldRefreshWorkspace = pendingWorkspaceRefresh;
      pendingWorkspaceRefresh = false;
      await options.onSettled({
        completed,
        failed,
        dropped,
        shouldRefreshWorkspace,
      });
    }
  }

  function start() {
    if (stoppedForAuthOrConflict) return () => stop();
    pollingActive = true;
    ensureTimer();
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
    hasSettled(rawId: string): boolean {
      return settledHistory.has(rawId.trim());
    },
    getSnapshot: buildSnapshot,
  };
}
