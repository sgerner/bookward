export type JobStatusPayload = {
  id?: string;
  kind?: string;
  status?: string;
  error?: string | null;
  message?: string;
  detail?: string;
};

export type RecommendationsPagePayload<TBook> = {
  items?: TBook[];
  has_more?: boolean;
  message?: string;
  detail?: string;
};

export type HistoryEditRefreshFetch = (
  input: string,
  init?: RequestInit,
) => Promise<{
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
}>;

export type HistoryEditRefreshCoordinatorOptions<TBook> = {
  fetchImpl: HistoryEditRefreshFetch;
  getProfileHeaders: () => Record<string, string>;
  refreshHistoryScores: () => Promise<void>;
  onShortlistRefreshed: (books: TBook[]) => void;
  isDiscoverActive: () => boolean;
  refreshDiscoverNow: () => Promise<void>;
  shortlistPageSize?: number;
  maxShortlistPages?: number;
  pollIntervalMs?: number;
  maxPollAttempts?: number;
  sleep?: (ms: number) => Promise<void>;
};

const TERMINAL_JOB_STATUSES = new Set(["complete", "failed", "cancelled", "canceled"]);

const defaultSleep = (ms: number) =>
  new Promise<void>((resolve) => {
    setTimeout(resolve, ms);
  });

export function createHistoryEditRefreshCoordinator<TBook>(
  options: HistoryEditRefreshCoordinatorOptions<TBook>,
) {
  const shortlistPageSize = Math.max(1, Math.min(24, options.shortlistPageSize ?? 24));
  const maxShortlistPages = Math.max(1, options.maxShortlistPages ?? 50);
  const pollIntervalMs = Math.max(0, options.pollIntervalMs ?? 250);
  const maxPollAttempts = Math.max(1, options.maxPollAttempts ?? 120);
  const sleep = options.sleep ?? defaultSleep;

  let generation = 0;
  let discoverDirty = false;
  let destroyed = false;
  let activeAbortController: AbortController | null = null;
  let discoverRefreshInFlight: Promise<boolean> | null = null;

  function abortInFlight() {
    activeAbortController?.abort();
    activeAbortController = null;
  }

  async function waitForJob(
    jobId: string,
    expectedGeneration: number,
    signal: AbortSignal,
  ): Promise<"complete" | "failed" | "superseded" | "timeout"> {
    const trimmed = jobId.trim();
    if (!trimmed) return "complete";

    for (let attempt = 0; attempt < maxPollAttempts; attempt += 1) {
      if (destroyed || signal.aborted || generation !== expectedGeneration) {
        return "superseded";
      }
      try {
        const response = await options.fetchImpl(
          `/api/jobs/${encodeURIComponent(trimmed)}`,
          {
            headers: options.getProfileHeaders(),
            signal,
          },
        );
        if (destroyed || signal.aborted || generation !== expectedGeneration) {
          return "superseded";
        }
        if (!response.ok) {
          return "failed";
        }
        const payload = ((await response.json().catch(() => ({}))) ??
          {}) as JobStatusPayload;
        const status = String(payload.status ?? "").trim().toLowerCase();
        if (status === "complete") {
          return "complete";
        }
        if (TERMINAL_JOB_STATUSES.has(status)) {
          return "failed";
        }
      } catch {
        if (destroyed || signal.aborted || generation !== expectedGeneration) {
          return "superseded";
        }
        return "failed";
      }

      if (attempt + 1 < maxPollAttempts && pollIntervalMs > 0) {
        await sleep(pollIntervalMs);
      }
    }
    return destroyed || signal.aborted || generation !== expectedGeneration
      ? "superseded"
      : "timeout";
  }

  async function fetchShortlistSlices(
    expectedGeneration: number,
    signal: AbortSignal,
  ): Promise<TBook[] | null> {
    const collected: TBook[] = [];
    let offset = 0;

    for (let page = 0; page < maxShortlistPages; page += 1) {
      if (destroyed || signal.aborted || generation !== expectedGeneration) {
        return null;
      }
      const params = new URLSearchParams({
        status: "saved",
        limit: String(shortlistPageSize),
        offset: String(offset),
      });
      const response = await options.fetchImpl(
        `/api/recommendations?${params.toString()}`,
        {
          headers: options.getProfileHeaders(),
          signal,
        },
      );
      if (destroyed || signal.aborted || generation !== expectedGeneration) {
        return null;
      }
      if (!response.ok) {
        return null;
      }
      const payload = ((await response.json().catch(() => ({}))) ??
        {}) as RecommendationsPagePayload<TBook>;
      if (!Array.isArray(payload.items)) {
        return null;
      }
      collected.push(...payload.items);
      if (!payload.has_more || payload.items.length === 0) {
        break;
      }
      offset += payload.items.length;
    }

    return destroyed || signal.aborted || generation !== expectedGeneration
      ? null
      : collected;
  }

  async function runDiscoverRefresh(): Promise<boolean> {
    if (destroyed) return false;
    if (discoverRefreshInFlight) {
      return discoverRefreshInFlight;
    }
    let task: Promise<boolean> | null = null;
    const nextTask = (async () => {
      try {
        await options.refreshDiscoverNow();
        return true;
      } catch {
        return false;
      } finally {
        if (discoverRefreshInFlight === task) {
          discoverRefreshInFlight = null;
        }
      }
    })();
    task = nextTask;
    discoverRefreshInFlight = nextTask;
    return nextTask;
  }

  async function scheduleAfterHistoryEdit(jobId?: string | null): Promise<void> {
    if (destroyed) return;
    const expectedGeneration = ++generation;
    abortInFlight();
    const controller = new AbortController();
    activeAbortController = controller;

    try {
      if (typeof jobId === "string" && jobId.trim()) {
        const jobOutcome = await waitForJob(
          jobId,
          expectedGeneration,
          controller.signal,
        );
        if (jobOutcome === "superseded") {
          return;
        }
      }

      if (destroyed || controller.signal.aborted || generation !== expectedGeneration) {
        return;
      }

      const [, shortlistResult] = await Promise.allSettled([
        options.refreshHistoryScores(),
        fetchShortlistSlices(expectedGeneration, controller.signal),
      ]);

      if (destroyed || controller.signal.aborted || generation !== expectedGeneration) {
        return;
      }

      if (
        shortlistResult.status === "fulfilled" &&
        shortlistResult.value !== null
      ) {
        options.onShortlistRefreshed(shortlistResult.value);
      }

      if (options.isDiscoverActive()) {
        discoverDirty = false;
        await runDiscoverRefresh();
      } else {
        discoverDirty = true;
      }
    } finally {
      if (activeAbortController === controller) {
        activeAbortController = null;
      }
    }
  }

  async function refreshDiscoverOnEntry(): Promise<boolean> {
    if (destroyed || !discoverDirty) {
      return false;
    }
    discoverDirty = false;
    return runDiscoverRefresh();
  }

  function clearDiscoverDirty(): void {
    discoverDirty = false;
  }

  function reset(): void {
    generation += 1;
    discoverDirty = false;
    abortInFlight();
  }

  function destroy(): void {
    destroyed = true;
    discoverDirty = false;
    abortInFlight();
  }

  function isDiscoverDirty(): boolean {
    return discoverDirty;
  }

  return {
    scheduleAfterHistoryEdit,
    refreshDiscoverOnEntry,
    clearDiscoverDirty,
    isDiscoverDirty,
    reset,
    destroy,
  };
}
