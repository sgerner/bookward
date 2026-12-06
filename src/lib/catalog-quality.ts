export type CatalogAuditStatus = {
  status: "idle" | "queued" | "running" | "failed" | "paused" | "complete";
  active: boolean;
  mode: "incremental" | "full";
  last_mode: "incremental" | "full" | null;
  batch_size: number;
  subbatch_size: number;
  remaining: number;
  quarantined_remaining?: number;
  progress: number;
  started_at: string | null;
  completed_at: string | null;
  job_id: string | null;
  last_error: string | null;
  can_retry: boolean;
};

export type CatalogQuality = {
  statuses: Array<{ quality_status: string; count: number }>;
  identifiers: {
    total: number;
    with_isbn13: number;
    with_catalog_match: number;
  };
  flags: Record<string, number>;
  quarantine_outage_count?: number;
  version: string;
  audit: CatalogAuditStatus;
};

export const CATALOG_QUALITY_POLL_INTERVAL_MS = 4000;

export const DEFAULT_CATALOG_QUALITY: CatalogQuality = {
  statuses: [],
  identifiers: {
    total: 0,
    with_isbn13: 0,
    with_catalog_match: 0,
  },
  flags: {},
  version: "",
  audit: {
    status: "idle",
    active: false,
    mode: "incremental",
    last_mode: null,
    batch_size: 50,
    subbatch_size: 10,
    remaining: 0,
    progress: 0,
    started_at: null,
    completed_at: null,
    job_id: null,
    last_error: null,
    can_retry: false,
  },
};

export const EMPTY_CATALOG_QUALITY: CatalogQuality = DEFAULT_CATALOG_QUALITY;

const VALID_AUDIT_STATUSES = new Set<CatalogAuditStatus["status"]>([
  "idle",
  "queued",
  "running",
  "failed",
  "paused",
  "complete",
]);

export function normalizeCatalogQuality(raw: unknown): CatalogQuality {
  const record =
    raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const auditRaw =
    record.audit && typeof record.audit === "object"
      ? (record.audit as Record<string, unknown>)
      : {};
  const statusCandidate = String(auditRaw.status ?? "");
  const status = VALID_AUDIT_STATUSES.has(
    statusCandidate as CatalogAuditStatus["status"],
  )
    ? (statusCandidate as CatalogAuditStatus["status"])
    : "idle";
  const mode = auditRaw.mode === "full" ? "full" : "incremental";
  const lastMode =
    auditRaw.last_mode === "full" || auditRaw.last_mode === "incremental"
      ? auditRaw.last_mode
      : null;
  const remaining =
    typeof auditRaw.remaining === "number" &&
    Number.isFinite(auditRaw.remaining) &&
    auditRaw.remaining >= 0
      ? Math.floor(auditRaw.remaining)
      : 0;
  const quarantinedRemaining =
    typeof auditRaw.quarantined_remaining === "number" &&
    Number.isFinite(auditRaw.quarantined_remaining) &&
    auditRaw.quarantined_remaining >= 0
      ? Math.floor(auditRaw.quarantined_remaining)
      : undefined;
  const progress =
    typeof auditRaw.progress === "number" && Number.isFinite(auditRaw.progress)
      ? Math.max(0, Math.min(1, auditRaw.progress))
      : 0;
  const batchSize =
    typeof auditRaw.batch_size === "number" &&
    Number.isInteger(auditRaw.batch_size) &&
    auditRaw.batch_size > 0
      ? auditRaw.batch_size
      : 50;
  const subbatchSize =
    typeof auditRaw.subbatch_size === "number" &&
    Number.isInteger(auditRaw.subbatch_size) &&
    auditRaw.subbatch_size > 0
      ? auditRaw.subbatch_size
      : 10;
  const statuses = Array.isArray(record.statuses)
    ? record.statuses
        .filter(
          (item): item is { quality_status: string; count: number } =>
            Boolean(item && typeof item === "object") &&
            typeof (item as Record<string, unknown>).quality_status ===
              "string" &&
            typeof (item as Record<string, unknown>).count === "number" &&
            Number.isFinite((item as Record<string, unknown>).count),
        )
        .map((item) => ({
          quality_status: item.quality_status,
          count: item.count,
        }))
    : [];
  const identifiersRaw =
    record.identifiers && typeof record.identifiers === "object"
      ? (record.identifiers as Record<string, unknown>)
      : {};
  const flagsRaw =
    record.flags && typeof record.flags === "object" && !Array.isArray(record.flags)
      ? (record.flags as Record<string, unknown>)
      : {};
  const flags: Record<string, number> = {};
  for (const [key, value] of Object.entries(flagsRaw)) {
    if (typeof value === "number" && Number.isFinite(value)) {
      flags[key] = value;
    }
  }
  const quarantineOutageCount =
    typeof record.quarantine_outage_count === "number" &&
    Number.isFinite(record.quarantine_outage_count) &&
    record.quarantine_outage_count >= 0
      ? Math.floor(record.quarantine_outage_count)
      : undefined;
  return {
    statuses,
    identifiers: {
      total:
        typeof identifiersRaw.total === "number" &&
        Number.isFinite(identifiersRaw.total)
          ? identifiersRaw.total
          : 0,
      with_isbn13:
        typeof identifiersRaw.with_isbn13 === "number" &&
        Number.isFinite(identifiersRaw.with_isbn13)
          ? identifiersRaw.with_isbn13
          : 0,
      with_catalog_match:
        typeof identifiersRaw.with_catalog_match === "number" &&
        Number.isFinite(identifiersRaw.with_catalog_match)
          ? identifiersRaw.with_catalog_match
          : 0,
    },
    flags,
    ...(quarantineOutageCount !== undefined
      ? { quarantine_outage_count: quarantineOutageCount }
      : {}),
    version: typeof record.version === "string" ? record.version : "",
    audit: {
      status,
      active: Boolean(auditRaw.active),
      mode,
      last_mode: lastMode,
      batch_size: batchSize,
      subbatch_size: subbatchSize,
      remaining,
      ...(quarantinedRemaining !== undefined
        ? { quarantined_remaining: quarantinedRemaining }
        : {}),
      progress,
      started_at:
        typeof auditRaw.started_at === "string" && auditRaw.started_at
          ? auditRaw.started_at
          : null,
      completed_at:
        typeof auditRaw.completed_at === "string" && auditRaw.completed_at
          ? auditRaw.completed_at
          : null,
      job_id:
        typeof auditRaw.job_id === "string" && auditRaw.job_id
          ? auditRaw.job_id
          : null,
      last_error:
        typeof auditRaw.last_error === "string" && auditRaw.last_error
          ? auditRaw.last_error
          : null,
      can_retry: Boolean(auditRaw.can_retry || status === "failed"),
    },
  };
}

export function getQuarantinedOutageCount(
  quality:
    | Pick<CatalogQuality, "statuses" | "flags" | "quarantine_outage_count">
    | null
    | undefined,
): number {
  if (!quality) return 0;
  const quarantineCount = quality.statuses.reduce(
    (sum, item) =>
      item.quality_status === "quarantine" && Number.isFinite(item.count)
        ? sum + Math.max(0, Math.floor(item.count))
        : sum,
    0,
  );
  if (quarantineCount <= 0) return 0;
  if (
    typeof quality.quarantine_outage_count === "number" &&
    Number.isFinite(quality.quarantine_outage_count)
  ) {
    return Math.min(
      quarantineCount,
      Math.max(0, Math.floor(quality.quarantine_outage_count)),
    );
  }
  const providerOutageFlags = Math.max(
    0,
    Math.floor(quality.flags?.catalog_provider_unavailable ?? 0),
    Math.floor(quality.flags?.catalog_provider_rate_limited ?? 0),
  );
  return Math.min(quarantineCount, providerOutageFlags);
}

export function shouldPollCatalogAudit(
  activeView: string,
  audit: Pick<CatalogAuditStatus, "active"> | null | undefined,
): boolean {
  return activeView === "settings" && Boolean(audit?.active);
}

export function didCatalogAuditComplete(
  wasActive: boolean,
  nextAudit: Pick<CatalogAuditStatus, "active" | "status"> | null | undefined,
): boolean {
  return Boolean(
    wasActive &&
      nextAudit &&
      !nextAudit.active &&
      (nextAudit.status === "complete" || nextAudit.status === "idle"),
  );
}

type FetchLike = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

export type CatalogQualityPollerOptions = {
  fetchImpl?: FetchLike;
  getProfileHeaders: () => HeadersInit;
  onUpdate: (quality: CatalogQuality) => void;
  onResetOverride: () => void;
  onInvalidate: () => void | Promise<void>;
  onStop?: () => void;
  intervalMs?: number;
  setIntervalImpl?: (
    handler: () => void,
    timeoutMs: number,
  ) => ReturnType<typeof setInterval>;
  clearIntervalImpl?: (handle: ReturnType<typeof setInterval>) => void;
};

export function createCatalogQualityPoller(options: CatalogQualityPollerOptions) {
  const send: FetchLike | undefined =
    options.fetchImpl ?? globalThis.fetch?.bind(globalThis);
  const intervalMs = options.intervalMs ?? CATALOG_QUALITY_POLL_INTERVAL_MS;
  const setTimer =
    options.setIntervalImpl ??
    ((handler, timeoutMs) => globalThis.setInterval(handler, timeoutMs));
  const clearTimer =
    options.clearIntervalImpl ??
    ((handle) => globalThis.clearInterval(handle));

  let timer: ReturnType<typeof setInterval> | null = null;
  let activeController: AbortController | null = null;
  let pollingActive = false;
  let generation = 0;
  let stoppedForAuthOrConflict = false;
  let revalidatedCompletion = false;

  function clearScheduledTimer() {
    if (timer !== null) {
      clearTimer(timer);
      timer = null;
    }
  }

  function scheduleTimer() {
    clearScheduledTimer();
    if (!pollingActive || stoppedForAuthOrConflict) return;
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
    stoppedForAuthOrConflict = false;
    revalidatedCompletion = false;
    options.onResetOverride();
    if (pollingActive) {
      scheduleTimer();
    }
  }

  async function pollOnce(): Promise<void> {
    if (!send || stoppedForAuthOrConflict || activeController !== null) return;
    const requestGeneration = ++generation;
    const controller = new AbortController();
    activeController = controller;
    try {
      const response = await send("/api/candidates/quality", {
        headers: options.getProfileHeaders(),
        signal: controller.signal,
      });
      if (controller.signal.aborted || requestGeneration !== generation) return;
      if (response.status === 401 || response.status === 409) {
        stoppedForAuthOrConflict = true;
        stop();
        options.onStop?.();
        await options.onInvalidate();
        return;
      }
      if (!response.ok) {
        // Transient 5xx or upstream errors preserve current counts until the next tick.
        return;
      }
      const raw = (await response.json()) as unknown;
      if (controller.signal.aborted || requestGeneration !== generation) return;
      if (!raw || typeof raw !== "object" || Array.isArray(raw) || !("audit" in raw)) {
        return;
      }
      const normalized = normalizeCatalogQuality(raw);
      options.onUpdate(normalized);
      if (!normalized.audit.active) {
        stop();
        if (
          didCatalogAuditComplete(true, normalized.audit) &&
          !revalidatedCompletion
        ) {
          revalidatedCompletion = true;
          await options.onInvalidate();
        }
      }
    } catch {
      // Aborted requests and transient network/JSON errors keep current counts.
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
    }
  }

  function start() {
    if (stoppedForAuthOrConflict) return () => stop();
    pollingActive = true;
    revalidatedCompletion = false;
    if (timer === null) {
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
  };
}
