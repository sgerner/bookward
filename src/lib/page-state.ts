export type View = "discover" | "saved" | "decisions" | "sources" | "settings";
export type DecisionFilter = "all" | "maybe_later" | "rejected" | "read";
export type ReadingHistorySort =
  | "recent"
  | "oldest"
  | "score_high"
  | "score_low"
  | "rating_high"
  | "title";

export type UrlViewState = {
  view: View;
  decisionFilter: DecisionFilter;
  digestMode: boolean;
};

export type UrlLike = {
  href: string;
  pathname: string;
  search: string;
  hash: string;
  searchParams: {
    get(name: string): string | null;
    has(name: string): boolean;
  };
};

export type ReadingHistoryScorePatch = {
  id: number;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

export type ReadingHistoryScoreBatchResponse = {
  ok: boolean;
  status: number;
  scores?: ReadingHistoryScorePatch[];
  message?: string;
};

export type ReadingHistoryScoreBatchOutcome =
  | { status: "stale" }
  | {
      status: "ready";
      nextOffset: number;
      buffered: Map<number, ReadingHistoryScorePatch>;
    }
  | {
      status: "error";
      message: string;
      nextOffset: number;
      buffered: Map<number, ReadingHistoryScorePatch>;
    };

export const READING_HISTORY_SCORE_BATCH_SIZE = 200;
const LEGACY_READING_HISTORY_SCORE_BATCH_SIZE = 20;

export async function runReadingHistoryScoreBatches(params: {
  total: number;
  startOffset: number;
  initialBuffer: ReadonlyMap<number, ReadingHistoryScorePatch>;
  batchSize?: number;
  isCurrent?: () => boolean;
  fetchBatch: (
    offset: number,
    limit: number,
  ) => Promise<ReadingHistoryScoreBatchResponse>;
  onBatch?: (progress: {
    nextOffset: number;
    batch: ReadingHistoryScorePatch[];
    buffered: Map<number, ReadingHistoryScorePatch>;
  }) => void;
}): Promise<ReadingHistoryScoreBatchOutcome> {
  let currentOffset = params.startOffset;
  let activeBatchSize = params.batchSize ?? READING_HISTORY_SCORE_BATCH_SIZE;
  let buffered = new Map(params.initialBuffer);

  while (currentOffset < params.total) {
    let response: ReadingHistoryScoreBatchResponse;
    try {
      response = await params.fetchBatch(currentOffset, activeBatchSize);
    } catch (error) {
      if (params.isCurrent && !params.isCurrent()) {
        return { status: "stale" };
      }
      return {
        status: "error",
        message:
          error instanceof Error
            ? error.message
            : "Reading history scores could not be loaded.",
        nextOffset: currentOffset,
        buffered,
      };
    }

    if (params.isCurrent && !params.isCurrent()) {
      return { status: "stale" };
    }

    if (
      !response.ok &&
      response.status === 400 &&
      activeBatchSize > LEGACY_READING_HISTORY_SCORE_BATCH_SIZE
    ) {
      activeBatchSize = LEGACY_READING_HISTORY_SCORE_BATCH_SIZE;
      continue;
    }

    if (!response.ok || !Array.isArray(response.scores)) {
      return {
        status: "error",
        message:
          response.message || "Reading history scores could not be loaded.",
        nextOffset: currentOffset,
        buffered,
      };
    }

    const nextBuffer = new Map(buffered);
    for (const score of response.scores) {
      nextBuffer.set(score.id, score);
    }
    buffered = nextBuffer;
    currentOffset += activeBatchSize;
    params.onBatch?.({
      nextOffset: currentOffset,
      batch: response.scores,
      buffered,
    });
  }

  if (params.isCurrent && !params.isCurrent()) {
    return { status: "stale" };
  }

  return {
    status: "ready",
    nextOffset: currentOffset,
    buffered,
  };
}

const VALID_VIEWS = new Set<View>([
  "discover",
  "saved",
  "decisions",
  "sources",
  "settings",
]);
const VALID_DECISION_FILTERS = new Set<DecisionFilter>([
  "all",
  "maybe_later",
  "rejected",
  "read",
]);

export function readView(value: string | null): View {
  return value && VALID_VIEWS.has(value as View) ? (value as View) : "discover";
}

export function readDecisionFilter(value: string | null): DecisionFilter {
  return value && VALID_DECISION_FILTERS.has(value as DecisionFilter)
    ? (value as DecisionFilter)
    : "all";
}

export function readUrlViewState(
  url: UrlLike,
  digestReviewRequested = false,
): UrlViewState {
  const view = readView(url.searchParams.get("view"));
  const decisionFilter =
    view === "decisions"
      ? readDecisionFilter(url.searchParams.get("filter"))
      : "all";
  const digestRequested =
    view === "discover" && url.searchParams.get("digest") === "1";
  const staleDigestPeriod =
    url.searchParams.has("digest_period") && !digestReviewRequested;
  return {
    view,
    decisionFilter,
    digestMode: digestRequested && !staleDigestPeriod,
  };
}

export function buildViewUrl(
  currentUrl: UrlLike,
  next: {
    view: View;
    decisionFilter?: DecisionFilter;
    digestMode?: boolean;
    clearDigestPeriod?: boolean;
  },
): URL {
  const url = new URL(currentUrl.href);
  const digestMode = next.view === "discover" && Boolean(next.digestMode);
  if (next.view === "discover" && !digestMode) {
    url.searchParams.delete("view");
  } else {
    url.searchParams.set("view", next.view);
  }

  if (next.view !== "discover" || !digestMode) {
    url.searchParams.delete("digest");
    if (next.view !== "discover" || next.clearDigestPeriod !== false) {
      url.searchParams.delete("digest_period");
    }
  }

  const filter = next.view === "decisions" ? (next.decisionFilter ?? "all") : "all";
  if (filter === "all") {
    url.searchParams.delete("filter");
  } else {
    url.searchParams.set("filter", filter);
  }
  return url;
}

export function isSameNavigationUrl(left: UrlLike, right: UrlLike): boolean {
  return (
    left.pathname === right.pathname &&
    left.search === right.search &&
    left.hash === right.hash
  );
}

export type UrlNavigationControllerOptions = {
  getState: () => UrlViewState;
  setState: (patch: Partial<UrlViewState>) => void;
  getDigestReviewRequested: () => boolean;
  getCurrentLocationUrl: () => URL | null;
  pushUrl: (url: URL) => void;
  scrollToTop?: () => void;
  onViewEvaluated?: (view: View) => void;
  onResetDecisionPagination?: () => void;
  onClearDecisionsError?: () => void;
  onExitDigestMode?: () => void;
  onRequestReadingHistoryLoad?: () => void;
};

export function createUrlNavigationController(
  options: UrlNavigationControllerOptions,
) {
  return {
    syncFromUrl(url: UrlLike) {
      const nextUrlState = readUrlViewState(
        url,
        options.getDigestReviewRequested(),
      );
      const previous = options.getState();

      options.onViewEvaluated?.(nextUrlState.view);
      if (previous.view !== nextUrlState.view) {
        options.setState({ view: nextUrlState.view });
        options.scrollToTop?.();
      }
      if (previous.decisionFilter !== nextUrlState.decisionFilter) {
        options.setState({ decisionFilter: nextUrlState.decisionFilter });
        options.onResetDecisionPagination?.();
        options.onClearDecisionsError?.();
      }
      if (previous.digestMode !== nextUrlState.digestMode) {
        options.setState({ digestMode: nextUrlState.digestMode });
        if (!nextUrlState.digestMode) {
          options.onExitDigestMode?.();
        }
      }
    },

    selectDecisionFilter(nextFilter: DecisionFilter) {
      const current = options.getState();
      const filterChanged = current.decisionFilter !== nextFilter;
      options.setState({ decisionFilter: nextFilter });
      if (filterChanged) {
        options.onResetDecisionPagination?.();
      }
      options.onClearDecisionsError?.();
      if (nextFilter === "read") {
        options.onRequestReadingHistoryLoad?.();
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl && current.view === "decisions") {
        const nextUrl = buildViewUrl(currentUrl, {
          view: "decisions",
          decisionFilter: nextFilter,
        });
        if (!isSameNavigationUrl(currentUrl, nextUrl)) {
          options.pushUrl(nextUrl);
        }
      }
    },

    go(view: View, nextDecisionFilter?: DecisionFilter) {
      const current = options.getState();
      const targetFilter: DecisionFilter =
        view === "decisions"
          ? (nextDecisionFilter ??
            (current.view === "decisions" ? current.decisionFilter : "all"))
          : "all";
      if (
        view === current.view &&
        (nextDecisionFilter === undefined ||
          targetFilter === current.decisionFilter)
      ) {
        return;
      }
      const viewChanged = view !== current.view;
      const keepDigestMode = view === "discover" && current.digestMode;
      const exitedDigestMode = view !== "discover" && current.digestMode;

      options.onViewEvaluated?.(view);
      options.setState({
        view,
        decisionFilter: targetFilter,
        digestMode: keepDigestMode,
      });
      if (exitedDigestMode) {
        options.onExitDigestMode?.();
      }
      if (view === "decisions") {
        options.onResetDecisionPagination?.();
        if (targetFilter === "read") {
          options.onRequestReadingHistoryLoad?.();
        }
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl) {
        const nextUrl = buildViewUrl(currentUrl, {
          view,
          decisionFilter: targetFilter,
          digestMode: keepDigestMode,
          clearDigestPeriod: !keepDigestMode,
        });
        if (!isSameNavigationUrl(currentUrl, nextUrl)) {
          options.pushUrl(nextUrl);
        }
        if (viewChanged) {
          options.scrollToTop?.();
        }
      }
    },

    goHome() {
      const current = options.getState();
      options.onViewEvaluated?.("discover");
      options.setState({
        view: "discover",
        decisionFilter: "all",
        digestMode: false,
      });
      if (current.digestMode) {
        options.onExitDigestMode?.();
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl) {
        const nextUrl = new URL("/", currentUrl.origin);
        if (!isSameNavigationUrl(currentUrl, nextUrl)) {
          options.pushUrl(nextUrl);
        }
        options.scrollToTop?.();
      }
    },
  };
}

export function mergeLoadedBooks<T extends { id: number; status: string }>(
  serverBooks: readonly T[],
  serverDecisions: readonly T[],
  additionalDiscoverBooks: readonly T[],
  additionalDecisionBooks: readonly T[],
  statusOverrides: Readonly<Record<number, string>> = {},
): T[] {
  const seen = new Set<number>();
  const merged: T[] = [];
  for (const source of [
    serverBooks,
    serverDecisions,
    additionalDiscoverBooks,
    additionalDecisionBooks,
  ]) {
    for (const book of source) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      const override = statusOverrides[book.id];
      merged.push(override === undefined ? book : { ...book, status: override });
    }
  }
  return merged;
}

export function reconcilePagedBooks<T extends { id: number; status: string }>(
  serverBooks: readonly T[],
  serverDecisions: readonly T[],
  additionalDiscoverBooks: readonly T[],
  additionalDecisionBooks: readonly T[],
): { additionalDiscoverBooks: T[]; additionalDecisionBooks: T[] } {
  const serverIds = new Set<number>();
  for (const book of serverBooks) serverIds.add(book.id);
  for (const book of serverDecisions) serverIds.add(book.id);

  const seenDiscover = new Set<number>();
  const nextDiscover: T[] = [];
  for (const book of additionalDiscoverBooks) {
    if (serverIds.has(book.id) || seenDiscover.has(book.id)) continue;
    if (book.status !== "recommended") continue;
    seenDiscover.add(book.id);
    nextDiscover.push(book);
  }

  const seenDecisions = new Set<number>();
  const nextDecisions: T[] = [];
  for (const book of additionalDecisionBooks) {
    if (
      serverIds.has(book.id) ||
      seenDiscover.has(book.id) ||
      seenDecisions.has(book.id)
    ) {
      continue;
    }
    if (book.status !== "rejected" && book.status !== "maybe_later") continue;
    seenDecisions.add(book.id);
    nextDecisions.push(book);
  }

  return {
    additionalDiscoverBooks: nextDiscover,
    additionalDecisionBooks: nextDecisions,
  };
}

export function reconcileBookMutation<T extends { id: number; status: string }>(params: {
  serverBooks: readonly T[];
  serverDecisions: readonly T[];
  additionalDiscoverBooks: readonly T[];
  additionalDecisionBooks: readonly T[];
  id: number;
  nextStatus: string;
  snapshot?: T;
  restoreDiscoverIndex?: number;
  restoreDecisionIndex?: number;
}): { additionalDiscoverBooks: T[]; additionalDecisionBooks: T[] } {
  const {
    serverBooks,
    serverDecisions,
    id,
    nextStatus,
    snapshot,
    restoreDiscoverIndex,
    restoreDecisionIndex,
  } = params;
  const reconciled = reconcilePagedBooks(
    serverBooks,
    serverDecisions,
    params.additionalDiscoverBooks.filter((book) => book.id !== id),
    params.additionalDecisionBooks.filter((book) => book.id !== id),
  );

  const inServerSlice =
    serverBooks.some((book) => book.id === id) ||
    serverDecisions.some((book) => book.id === id);
  if (inServerSlice || !snapshot) {
    return reconciled;
  }

  const updated = { ...snapshot, status: nextStatus };
  if (nextStatus === "recommended") {
    const nextDiscover = [...reconciled.additionalDiscoverBooks];
    if (
      restoreDiscoverIndex !== undefined &&
      restoreDiscoverIndex >= 0 &&
      restoreDiscoverIndex <= nextDiscover.length
    ) {
      nextDiscover.splice(restoreDiscoverIndex, 0, updated);
    } else {
      nextDiscover.push(updated);
    }
    return {
      additionalDiscoverBooks: nextDiscover,
      additionalDecisionBooks: reconciled.additionalDecisionBooks,
    };
  }

  if (nextStatus === "rejected" || nextStatus === "maybe_later") {
    const nextDecisions = [...reconciled.additionalDecisionBooks];
    if (
      restoreDecisionIndex !== undefined &&
      restoreDecisionIndex >= 0 &&
      restoreDecisionIndex <= nextDecisions.length
    ) {
      nextDecisions.splice(restoreDecisionIndex, 0, updated);
    } else {
      nextDecisions.push(updated);
    }
    return {
      additionalDiscoverBooks: reconciled.additionalDiscoverBooks,
      additionalDecisionBooks: nextDecisions,
    };
  }

  return reconciled;
}

export function applyReadingHistoryScores<
  T extends {
    id: number;
    algorithm_score: number | null;
    algorithm_explanation: string[];
    metadata_confidence: number | null;
  },
>(
  items: readonly T[],
  scoresById: ReadonlyMap<number, ReadingHistoryScorePatch>,
): T[] {
  if (scoresById.size === 0) return [...items];
  return items.map((item) => {
    const score = scoresById.get(item.id);
    return score
      ? {
          ...item,
          algorithm_score: score.algorithm_score,
          algorithm_explanation: score.algorithm_explanation,
          metadata_confidence: score.metadata_confidence,
        }
      : item;
  });
}

export function countActiveCycleReadingHistoryScores<T extends { id: number }>(
  items: readonly T[],
  activeCycleScores: ReadonlyMap<number, ReadingHistoryScorePatch>,
): number {
  if (activeCycleScores.size === 0 || items.length === 0) return 0;
  let count = 0;
  for (const item of items) {
    if (activeCycleScores.has(item.id)) {
      count += 1;
    }
  }
  return count;
}

export function sortReadingHistory<
  T extends {
    id: number;
    title: string;
    rating: number | null;
    read_at: string | null;
    created_at: string;
    algorithm_score: number | null;
  },
>(
  items: readonly T[],
  sort: ReadingHistorySort,
  scoresPending = false,
  activeScoredIds?: ReadonlySet<number> | null,
): T[] {
  const hasReadDate = (item: T) => Boolean(item.read_at && item.read_at.trim());
  const timestamps = new Map<number, number>();
  const readTimestamp = (item: T) => {
    const cached = timestamps.get(item.id);
    if (cached !== undefined) return cached;
    const raw = hasReadDate(item) ? item.read_at! : item.created_at;
    const timestamp = Date.parse(raw);
    const normalized = Number.isFinite(timestamp) ? timestamp : 0;
    timestamps.set(item.id, normalized);
    return normalized;
  };
  const compareDatedChronology = (left: T, right: T, ascending: boolean) => {
    const leftDated = hasReadDate(left);
    const rightDated = hasReadDate(right);
    if (leftDated !== rightDated) return leftDated ? -1 : 1;
    const delta = ascending
      ? readTimestamp(left) - readTimestamp(right)
      : readTimestamp(right) - readTimestamp(left);
    return delta || left.title.localeCompare(right.title);
  };
  const hasPartialActiveCycle = Boolean(
    scoresPending && activeScoredIds && activeScoredIds.size > 0,
  );
  const effectiveScore = (item: T): number | null => {
    if (hasPartialActiveCycle && !activeScoredIds!.has(item.id)) {
      return null;
    }
    return typeof item.algorithm_score === "number" &&
      Number.isFinite(item.algorithm_score)
      ? item.algorithm_score
      : null;
  };

  return [...items].sort((left, right) => {
    if (sort === "oldest") {
      return compareDatedChronology(left, right, true);
    }
    if (sort === "score_high" || sort === "score_low") {
      const leftScore = effectiveScore(left);
      const rightScore = effectiveScore(right);
      if (scoresPending && leftScore === null && rightScore === null) {
        return compareDatedChronology(left, right, false);
      }
      if (leftScore === null) {
        return rightScore === null ? left.title.localeCompare(right.title) : 1;
      }
      if (rightScore === null) return -1;
      const scoreOrder =
        sort === "score_high" ? rightScore - leftScore : leftScore - rightScore;
      return scoreOrder || left.title.localeCompare(right.title);
    }
    if (sort === "rating_high") {
      return (right.rating ?? 0) - (left.rating ?? 0) || left.title.localeCompare(right.title);
    }
    if (sort === "title") {
      return left.title.localeCompare(right.title);
    }
    return compareDatedChronology(left, right, false);
  });
}

export type JobStatusSnapshot = {
  id: string;
  kind?: string;
  status: string;
  error?: string | null;
};

export type ScoreJobPollResponse = {
  ok: boolean;
  status: number;
  job?: JobStatusSnapshot;
  message?: string;
};

export type ScoreJobMutationHandle = {
  commit: (jobId: string | null | undefined) => void;
  cancel: () => void;
};

export type ScoreJobFenceControllerOptions = {
  fetchJob: (jobId: string, signal: AbortSignal) => Promise<ScoreJobPollResponse>;
  refreshDiscover: () => Promise<void>;
  pollIntervalMs?: number;
  maxPollDurationMs?: number;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  now?: () => number;
};

const DEFAULT_SCORE_JOB_POLL_INTERVAL_MS = 250;
const DEFAULT_SCORE_JOB_MAX_POLL_DURATION_MS = 60_000;

function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.resolve();
  return new Promise<void>((resolve) => {
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export function createScoreJobFenceController(
  options: ScoreJobFenceControllerOptions,
) {
  const pollIntervalMs =
    options.pollIntervalMs ?? DEFAULT_SCORE_JOB_POLL_INTERVAL_MS;
  const maxPollDurationMs =
    options.maxPollDurationMs ?? DEFAULT_SCORE_JOB_MAX_POLL_DURATION_MS;
  const sleepFn = options.sleep ?? abortableSleep;
  const nowFn = options.now ?? (() => Date.now());

  let pollGeneration = 0;
  let activeMutationCount = 0;
  let dirtyRefresh = false;
  let activeJobId: string | null = null;
  let pollAbortController: AbortController | null = null;
  let activeTask: Promise<void> | null = null;
  let activeTaskGeneration = 0;
  let gatePromise: Promise<void> | null = null;
  let gateResolve: (() => void) | null = null;

  function ensureGate(): void {
    if (!gatePromise) {
      gatePromise = new Promise<void>((resolve) => {
        gateResolve = resolve;
      });
    }
  }

  function resolveGateIfSettled(): void {
    if (activeMutationCount === 0 && activeTask === null && !dirtyRefresh) {
      const resolve = gateResolve;
      gatePromise = null;
      gateResolve = null;
      resolve?.();
    }
  }

  function runCycle(generation: number, jobId: string | null): Promise<void> {
    pollAbortController?.abort();
    const controller = new AbortController();
    pollAbortController = controller;
    activeJobId = jobId;
    activeTaskGeneration = generation;
    let cycleDone = false;

    const task = (async () => {
      let abortedBySessionBoundary = false;
      try {
        if (jobId) {
          const startedAt = nowFn();
          while (!controller.signal.aborted && generation === pollGeneration) {
            if (nowFn() - startedAt > maxPollDurationMs) {
              break;
            }
            let response: ScoreJobPollResponse;
            try {
              response = await options.fetchJob(jobId, controller.signal);
            } catch {
              if (controller.signal.aborted || generation !== pollGeneration) {
                return;
              }
              await sleepFn(pollIntervalMs, controller.signal);
              continue;
            }
            if (controller.signal.aborted || generation !== pollGeneration) {
              return;
            }
            if (!response.ok) {
              if (
                response.status === 401 ||
                response.status === 403 ||
                response.status === 409
              ) {
                abortedBySessionBoundary = true;
                dirtyRefresh = false;
                break;
              }
              if (response.status === 400 || response.status === 404) {
                break;
              }
              await sleepFn(pollIntervalMs, controller.signal);
              continue;
            }
            const status = String(response.job?.status ?? "")
              .trim()
              .toLowerCase();
            if (
              status === "complete" ||
              status === "completed" ||
              status === "failed"
            ) {
              break;
            }
            await sleepFn(pollIntervalMs, controller.signal);
          }
        }

        if (
          abortedBySessionBoundary ||
          controller.signal.aborted ||
          generation !== pollGeneration
        ) {
          return;
        }
        if (activeMutationCount > 0) {
          // A newer inline edit is still in flight; keep dirtyRefresh armed for its commit/cancel.
          return;
        }
        if (dirtyRefresh) {
          dirtyRefresh = false;
          await options.refreshDiscover();
        }
      } catch {
        // Swallow refresh rejections so background polling never triggers unhandled rejections.
      } finally {
        cycleDone = true;
        if (pollAbortController === controller) {
          pollAbortController = null;
          activeJobId = null;
        }
        if (activeTaskGeneration === generation) {
          activeTask = null;
        }
        resolveGateIfSettled();
      }
    })();

    if (!cycleDone) {
      activeTask = task;
    }
    return task;
  }

  function trackJob(jobId: string | null | undefined): Promise<void> {
    dirtyRefresh = true;
    ensureGate();
    const generation = ++pollGeneration;
    const normalized =
      typeof jobId === "string" && jobId.trim().length > 0
        ? jobId.trim()
        : null;
    return runCycle(generation, normalized);
  }

  function beginMutation(): ScoreJobMutationHandle {
    activeMutationCount += 1;
    ensureGate();
    let settled = false;
    return {
      commit(jobId) {
        if (settled) return;
        settled = true;
        activeMutationCount = Math.max(0, activeMutationCount - 1);
        void trackJob(jobId);
      },
      cancel() {
        if (settled) return;
        settled = true;
        activeMutationCount = Math.max(0, activeMutationCount - 1);
        if (activeMutationCount === 0 && activeTask === null && dirtyRefresh) {
          void trackJob(null);
        } else {
          resolveGateIfSettled();
        }
      },
    };
  }

  function needsDiscoverRefresh(): boolean {
    return activeMutationCount > 0 || activeTask !== null || dirtyRefresh;
  }

  function flushDiscoverRefresh(): Promise<void> {
    if (!needsDiscoverRefresh()) return Promise.resolve();
    if (activeMutationCount === 0 && activeTask === null && dirtyRefresh) {
      return trackJob(null);
    }
    return gatePromise ?? Promise.resolve();
  }

  function getActiveJobId(): string | null {
    return activeJobId;
  }

  function reset(): void {
    pollGeneration += 1;
    activeMutationCount = 0;
    dirtyRefresh = false;
    activeJobId = null;
    pollAbortController?.abort();
    pollAbortController = null;
    activeTask = null;
    activeTaskGeneration = 0;
    const resolve = gateResolve;
    gatePromise = null;
    gateResolve = null;
    resolve?.();
  }

  return {
    beginMutation,
    trackJob,
    needsDiscoverRefresh,
    flushDiscoverRefresh,
    getActiveJobId,
    reset,
  };
}
