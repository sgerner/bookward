<script lang="ts">
  import { onDestroy, untrack } from "svelte";
  import { ArrowRight, BookOpen, ChevronDown, RefreshCw } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import LabeledSelect from "#lib/components/LabeledSelect.svelte";
  import StarRating from "#lib/components/StarRating.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import { payloadErrorMessage } from "#lib/client-errors.js";
  import { formatReadingHistoryStatus } from "#lib/live-status.js";
  import {
    applyReadingHistoryScores,
    READING_HISTORY_SCORE_BATCH_SIZE,
    runReadingHistoryScoreBatches,
    sortReadingHistory,
    type ReadingHistoryScorePatch,
    type ReadingHistorySort,
  } from "#lib/page-state.js";
  import { applyRatingOverrides } from "#lib/reading-history-ratings.js";
  import { formatReadingSourceLabel } from "#lib/reading-sources.js";
  import {
    getOrCreateReadingHistoryCacheEntry,
    getSharedRatingSession,
    markCachedReadingHistoryRating,
  } from "./shared-rating-session.js";
  import type { ReadingHistoryItem } from "./types.js";

  let {
    cacheKey,
    sessionKey,
    serverHistory,
    decisionsSearch,
    visibleCount = $bindable(30),
    statusMessage = $bindable(""),
    immediate = $bindable(false),
    todayIsoDate,
    profileHeaders,
    announceActionSuccess,
    announceActionError,
  }: {
    cacheKey: object;
    sessionKey: object;
    serverHistory: unknown;
    decisionsSearch: string;
    visibleCount?: number;
    statusMessage?: string;
    immediate?: boolean;
    todayIsoDate: string;
    profileHeaders: Record<string, string>;
    announceActionSuccess: (message: string) => void;
    announceActionError: (message: string) => void;
  } = $props();

  const initialCache = untrack(() =>
    getOrCreateReadingHistoryCacheEntry(cacheKey),
  );
  let activeCacheKey: object = untrack(() => cacheKey);

  let readingHistory = $state<ReadingHistoryItem[]>(initialCache.items);
  let readingHistoryState = $state<"idle" | "loading" | "ready" | "error">(
    initialCache.state === "loading" ? "idle" : initialCache.state,
  );
  let readingHistoryError = $state(initialCache.error);
  let readingHistoryScoreState = $state<"idle" | "loading" | "ready" | "error">(
    initialCache.scoreState === "loading" ? "idle" : initialCache.scoreState,
  );
  let readingHistoryScoreError = $state(initialCache.scoreError);
  let readingHistoryScoreOffset = initialCache.scoreOffset;
  let readingHistoryScoreTask: Promise<void> | null = null;
  let readingHistoryGeneration = 0;
  let readingHistoryScoreRefreshQueued = false;
  let bufferedReadingHistoryScores = $state(
    new Map<number, ReadingHistoryScorePatch>(initialCache.bufferedScores),
  );
  let readingHistoryRatingFilter = $state<"all" | "rated" | "unrated">("all");
  let readingHistorySourceFilter = $state("all");
  let readingHistorySort = $state<ReadingHistorySort>("recent");
  let expandedReadingDetails = $state<number[]>([]);
  let readDateDrafts = $state<Record<number, string>>({});
  let pendingReadDateIds = $state(new Set<number>());

  const ratingSession = untrack(() => getSharedRatingSession(sessionKey));
  let historyRatingOverrides = $state<Record<number, number | null>>(
    ratingSession.getOverrides(),
  );
  let pendingRatingIds = $state(ratingSession.getPendingIds());

  function syncCacheSnapshot() {
    const entry = getOrCreateReadingHistoryCacheEntry(activeCacheKey);
    entry.items = readingHistory;
    entry.state = readingHistoryState === "loading" ? "idle" : readingHistoryState;
    entry.error = readingHistoryError;
    entry.scoreState =
      readingHistoryScoreState === "loading" ? "idle" : readingHistoryScoreState;
    entry.scoreError = readingHistoryScoreError;
    entry.scoreOffset = readingHistoryScoreOffset;
    entry.bufferedScores = new Map(bufferedReadingHistoryScores);
  }

  $effect(() => {
    ratingSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
    });
  });

  $effect(() => {
    ratingSession.reconcileHistoryIfChanged(serverHistory);
  });

  const unsubscribeState = ratingSession.subscribeState(
    ({ overrides, pendingIds }) => {
      historyRatingOverrides = overrides;
      pendingRatingIds = pendingIds;
    },
  );
  const unsubscribeItem = ratingSession.subscribeItemRating((id, rating) => {
    readingHistory = readingHistory.map((entry) =>
      entry.id === id ? { ...entry, rating } : entry,
    );
    markCachedReadingHistoryRating(activeCacheKey, id, rating);
  });
  const unsubscribeScoreRefresh = ratingSession.subscribeScoreRefresh(() => {
    void refreshReadingHistoryScores();
  });

  onDestroy(() => {
    readingHistoryGeneration += 1;
    readingHistoryScoreTask = null;
    readingHistoryScoreRefreshQueued = false;
    syncCacheSnapshot();
    unsubscribeState();
    unsubscribeItem();
    unsubscribeScoreRefresh();
  });

  function readingSourceLabel(source: string) {
    return formatReadingSourceLabel(source);
  }

  function toDateInputValue(value: string | null): string {
    if (!value) return "";
    const match = value.trim().replace(/\//g, "-").match(/^(\d{4}-\d{2}-\d{2})/);
    return match ? match[1] : "";
  }

  function formatHistoryDate(value: string | null) {
    if (!value) return "Not provided";
    const date = new Date(value);
    return Number.isNaN(date.valueOf())
      ? value
      : date.toLocaleDateString(undefined, {
          year: "numeric",
          month: "short",
          day: "numeric",
        });
  }

  function toggleReadingDetails(id: number) {
    expandedReadingDetails = expandedReadingDetails.includes(id)
      ? expandedReadingDetails.filter((itemId) => itemId !== id)
      : [...expandedReadingDetails, id];
  }

  const synchronizedReadingHistory = $derived(
    applyRatingOverrides(readingHistory, historyRatingOverrides),
  );

  const filteredReadingHistory = $derived.by(() => {
    const query = decisionsSearch.trim().toLowerCase();
    const matchesRating = (item: ReadingHistoryItem) => {
      if (readingHistoryRatingFilter === "rated")
        return item.rating !== null && item.rating > 0;
      if (readingHistoryRatingFilter === "unrated")
        return item.rating === null || item.rating <= 0;
      return true;
    };
    const matchesSearch = (item: ReadingHistoryItem) =>
      !query ||
      `${item.title} ${item.author} ${item.source}`.toLowerCase().includes(query);
    const matching = synchronizedReadingHistory.filter(
      (item) =>
        matchesSearch(item) &&
        matchesRating(item) &&
        (readingHistorySourceFilter === "all" ||
          item.source === readingHistorySourceFilter),
    );
    return sortReadingHistory(
      matching,
      readingHistorySort,
      readingHistoryScoreState === "idle" ||
        readingHistoryScoreState === "loading",
    );
  });

  const readingHistorySources = $derived(
    [...new Set(readingHistory.map((item) => item.source).filter(Boolean))].sort(
      (left, right) =>
        readingSourceLabel(left).localeCompare(readingSourceLabel(right)),
    ),
  );

  const visibleReadingHistory = $derived(
    filteredReadingHistory.slice(0, visibleCount),
  );

  const scoredReadingHistoryCount = $derived(
    readingHistory.filter(
      (item) =>
        item.algorithm_score !== null || bufferedReadingHistoryScores.has(item.id),
    ).length,
  );

  const computedStatusMessage = $derived(
    formatReadingHistoryStatus({
      state: readingHistoryState,
      visibleCount: visibleReadingHistory.length,
      matchedCount: filteredReadingHistory.length,
      hasActiveFilter: Boolean(
        decisionsSearch.trim() ||
          readingHistoryRatingFilter !== "all" ||
          readingHistorySourceFilter !== "all",
      ),
    }),
  );

  $effect(() => {
    statusMessage = computedStatusMessage;
  });

  async function loadReadingHistory() {
    if (readingHistoryState === "loading" || readingHistoryState === "ready")
      return;
    const generation = ++readingHistoryGeneration;
    readingHistoryScoreTask = null;
    readingHistoryState = "loading";
    immediate = true;
    readingHistoryError = "";
    readingHistoryScoreState = "idle";
    readingHistoryScoreError = "";
    readingHistoryScoreOffset = 0;
    bufferedReadingHistoryScores = new Map();
    try {
      const response = await fetch("/api/reading-history", {
        headers: profileHeaders,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: ReadingHistoryItem[];
        message?: string;
        detail?: string;
      };
      if (generation !== readingHistoryGeneration) return;
      if (!response.ok || !Array.isArray(payload.items)) {
        throw new Error(
          payloadErrorMessage(payload, "Reading history could not be loaded."),
        );
      }
      readingHistory = payload.items;
      immediate = true;
      readingHistoryState = "ready";
      syncCacheSnapshot();
      void loadReadingHistoryScores(payload.items.length, generation);
    } catch (error) {
      if (generation !== readingHistoryGeneration) return;
      readingHistoryError =
        error instanceof Error
          ? error.message
          : "Reading history could not be loaded.";
      readingHistoryState = "error";
      syncCacheSnapshot();
    }
  }

  function loadReadingHistoryScores(
    total: number,
    generation = readingHistoryGeneration,
  ) {
    if (readingHistoryScoreTask) return readingHistoryScoreTask;
    const batchSize = READING_HISTORY_SCORE_BATCH_SIZE;
    if (total === 0 || readingHistoryScoreOffset >= total) {
      if (bufferedReadingHistoryScores.size > 0) {
        readingHistory = applyReadingHistoryScores(
          readingHistory,
          bufferedReadingHistoryScores,
        );
        bufferedReadingHistoryScores = new Map();
      }
      readingHistoryScoreState = "ready";
      syncCacheSnapshot();
      return Promise.resolve();
    }
    readingHistoryScoreState = "loading";
    readingHistoryScoreError = "";
    let finished = false;
    let task: Promise<void> | null = null;
    const run = async () => {
      try {
        const outcome = await runReadingHistoryScoreBatches({
          total,
          startOffset: readingHistoryScoreOffset,
          initialBuffer: bufferedReadingHistoryScores,
          batchSize,
          isCurrent: () => generation === readingHistoryGeneration,
          fetchBatch: async (offset, limit) => {
            const response = await fetch(
              `/api/reading-history/scores?offset=${offset}&limit=${limit}`,
              { headers: profileHeaders },
            );
            const payload = (await response.json().catch(() => ({}))) as {
              scores?: ReadingHistoryScorePatch[];
              message?: string;
              detail?: string;
            };
            return {
              ok: response.ok,
              status: response.status,
              scores: payload.scores,
              message: response.ok
                ? payload.message
                : payloadErrorMessage(
                    payload,
                    "Reading history scores could not be loaded.",
                  ),
            };
          },
          onBatch: ({ nextOffset, buffered }) => {
            bufferedReadingHistoryScores = buffered;
            readingHistoryScoreOffset = nextOffset;
            syncCacheSnapshot();
          },
        });
        if (outcome.status === "stale") return;
        if (outcome.status === "error") {
          readingHistoryScoreOffset = outcome.nextOffset;
          bufferedReadingHistoryScores = outcome.buffered;
          readingHistoryScoreError = outcome.message;
          readingHistoryScoreState = "error";
          syncCacheSnapshot();
          return;
        }
        readingHistoryScoreOffset = outcome.nextOffset;
        readingHistory = applyReadingHistoryScores(
          readingHistory,
          outcome.buffered,
        );
        bufferedReadingHistoryScores = new Map();
        readingHistoryScoreState = "ready";
        syncCacheSnapshot();
      } catch (error) {
        if (generation !== readingHistoryGeneration) return;
        readingHistoryScoreError =
          error instanceof Error
            ? error.message
            : "Reading history scores could not be loaded.";
        readingHistoryScoreState = "error";
        syncCacheSnapshot();
      } finally {
        finished = true;
        if (task && readingHistoryScoreTask === task) {
          readingHistoryScoreTask = null;
        }
      }
    };
    task = run();
    if (!finished) {
      readingHistoryScoreTask = task;
    }
    return task;
  }

  async function refreshReadingHistoryScores() {
    if (readingHistoryState !== "ready") return;
    const generation = readingHistoryGeneration;
    if (readingHistoryScoreTask) {
      if (readingHistoryScoreRefreshQueued) return;
      readingHistoryScoreRefreshQueued = true;
      try {
        await readingHistoryScoreTask;
      } finally {
        readingHistoryScoreRefreshQueued = false;
      }
      if (
        generation !== readingHistoryGeneration ||
        readingHistoryState !== "ready"
      )
        return;
    }
    readingHistoryScoreOffset = 0;
    bufferedReadingHistoryScores = new Map();
    await loadReadingHistoryScores(readingHistory.length, generation);
  }

  async function saveReadHistoryDate(
    item: ReadingHistoryItem,
    explicitReadAt?: string | null,
  ) {
    if (pendingReadDateIds.has(item.id)) return;
    const rawDraft =
      explicitReadAt !== undefined
        ? explicitReadAt
        : (readDateDrafts[item.id] ?? toDateInputValue(item.read_at)).trim();
    const nextReadAt = rawDraft === null || rawDraft === "" ? null : rawDraft;
    if (nextReadAt !== null) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(nextReadAt)) {
        announceActionError("Enter a valid completion date (YYYY-MM-DD).");
        return;
      }
      if (nextReadAt > todayIsoDate) {
        announceActionError("Completion date cannot be in the future.");
        return;
      }
    }
    const snapshot = { ...item };
    const nextPending = new Set(pendingReadDateIds);
    nextPending.add(item.id);
    pendingReadDateIds = nextPending;
    readingHistory = readingHistory.map((entry) =>
      entry.id === item.id ? { ...entry, read_at: nextReadAt } : entry,
    );
    syncCacheSnapshot();
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: { "content-type": "application/json", ...profileHeaders },
        body: JSON.stringify({ read_at: nextReadAt }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: Partial<ReadingHistoryItem> & { id: number };
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Completion date could not be saved."),
        );
      }
      const committed = payload.item;
      readingHistory = readingHistory.map((entry) =>
        entry.id === item.id
          ? {
              ...entry,
              read_at:
                committed && "read_at" in committed
                  ? (committed.read_at ?? null)
                  : nextReadAt,
              ...(committed?.source ? { source: committed.source } : {}),
            }
          : entry,
      );
      syncCacheSnapshot();
      const nextDrafts = { ...readDateDrafts };
      delete nextDrafts[item.id];
      readDateDrafts = nextDrafts;
      announceActionSuccess(
        nextReadAt === null
          ? `Cleared completion date for "${item.title}".`
          : `Updated completion date for "${item.title}" to ${nextReadAt}.`,
      );
      void refreshReadingHistoryScores();
    } catch (error) {
      readingHistory = readingHistory.map((entry) =>
        entry.id === item.id ? snapshot : entry,
      );
      syncCacheSnapshot();
      announceActionError(
        error instanceof Error
          ? error.message
          : "Completion date could not be saved. Your change was reverted.",
      );
    } finally {
      const donePending = new Set(pendingReadDateIds);
      donePending.delete(item.id);
      pendingReadDateIds = donePending;
    }
  }

  $effect(() => {
    const nextCacheKey = cacheKey;
    if (nextCacheKey !== activeCacheKey) {
      activeCacheKey = nextCacheKey;
      readingHistoryGeneration += 1;
      readingHistoryScoreTask = null;
      readingHistoryScoreRefreshQueued = false;
      const entry = getOrCreateReadingHistoryCacheEntry(nextCacheKey);
      readingHistory = entry.items;
      readingHistoryState = entry.state === "loading" ? "idle" : entry.state;
      readingHistoryError = entry.error;
      readingHistoryScoreState =
        entry.scoreState === "loading" ? "idle" : entry.scoreState;
      readingHistoryScoreError = entry.scoreError;
      readingHistoryScoreOffset = entry.scoreOffset;
      bufferedReadingHistoryScores = new Map(entry.bufferedScores);
    }

    if (readingHistoryState === "idle") {
      void loadReadingHistory();
      return;
    }

    if (readingHistoryState === "ready") {
      const entry = getOrCreateReadingHistoryCacheEntry(activeCacheKey);
      if (entry.needsScoreRefresh) {
        entry.needsScoreRefresh = false;
        void refreshReadingHistoryScores();
      } else if (readingHistoryScoreState === "idle") {
        void loadReadingHistoryScores(readingHistory.length);
      }
    }
  });
</script>

<section
  aria-label="Read books"
  aria-busy={readingHistoryState === "idle" || readingHistoryState === "loading"}
  class="min-w-0"
>
  {#if readingHistoryState === "ready"}
    <div class="mb-5 grid gap-3 sm:grid-cols-3" role="group" aria-label="Filter and sort read books">
      <LabeledSelect
        class="block text-sm font-medium text-surface-800-200"
        selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
        label="Rating"
        srLabel="for read books"
        bind:value={readingHistoryRatingFilter}
        onchange={() => (immediate = false)}
      >
        <option value="all">Any rating</option>
        <option value="rated">Rated</option>
        <option value="unrated">Unrated</option>
      </LabeledSelect>
      <LabeledSelect
        class="block text-sm font-medium text-surface-800-200"
        selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
        label="Source"
        srLabel="for read books"
        bind:value={readingHistorySourceFilter}
        onchange={() => (immediate = false)}
      >
        <option value="all">All sources</option>
        {#each readingHistorySources as source (source)}
          <option value={source}>{readingSourceLabel(source)}</option>
        {/each}
      </LabeledSelect>
      <LabeledSelect
        class="block text-sm font-medium text-surface-800-200"
        selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
        label="Sort by"
        srLabel="for read books"
        bind:value={readingHistorySort}
      >
        <option value="recent">Most recently read</option>
        <option value="oldest">Oldest read</option>
        <option value="score_high">Highest Bookward score</option>
        <option value="score_low">Lowest Bookward score</option>
        <option value="rating_high">Highest rating</option>
        <option value="title">Title A–Z</option>
      </LabeledSelect>
    </div>
  {/if}
  {#if readingHistoryScoreState === "loading"}
    <p class="mb-4 text-sm text-surface-700-300">
      Calculating Bookward scores for {scoredReadingHistoryCount} of {readingHistory.length} read books…
    </p>
  {:else if readingHistoryScoreState === "error"}
    <div class="mb-4 flex flex-wrap items-center gap-3">
      <InlineAlert
        tone="warning"
        size="sm"
        message={`${readingHistoryScoreError} Scores loaded for ${scoredReadingHistoryCount} of ${readingHistory.length} books.`}
      />
      <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => void loadReadingHistoryScores(readingHistory.length)}>Retry scoring</button>
    </div>
  {/if}
  {#if readingHistoryState === "idle" || readingHistoryState === "loading"}
    <div class="card flex min-h-48 items-center justify-center gap-3 preset-tonal-surface p-8 text-sm text-surface-700-300" aria-busy="true"><RefreshCw size={17} class="animate-spin" />Loading your read books…</div>
  {:else if readingHistoryState === "error"}
    <div class="card flex min-h-48 flex-col items-center justify-center gap-3 preset-tonal-surface p-8 text-center">
      <InlineAlert message={readingHistoryError} />
      <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => void loadReadingHistory()}><RefreshCw size={14} /> Try again</button>
    </div>
  {:else if readingHistoryState === "ready" && filteredReadingHistory.length > 0}
    <p class="mb-3 text-xs text-surface-700-300">Showing {visibleReadingHistory.length} of {filteredReadingHistory.length} books</p>
    <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {#each visibleReadingHistory as item (item.id)}
        <article class="card min-w-0 preset-tonal-success p-4">
          <div class="flex flex-wrap items-start gap-3">
            <span class="grid size-9 shrink-0 place-items-center preset-tonal-primary"><BookOpen size={16} /></span>
            <div class="min-w-0 flex-1 basis-[8rem]">
              <h2 class="text-reflow font-semibold leading-5 text-surface-950-50">{item.title}</h2>
              <p class="text-reflow mt-1 text-sm text-surface-700-300">{item.author}</p>
              <p class="mt-2 text-xs text-surface-700-300">Bookward score <span class="font-semibold text-surface-950-50">{item.algorithm_score === null ? readingHistoryScoreState === "loading" ? "Calculating…" : "Unavailable" : `${item.algorithm_score.toFixed(1)} / 100`}</span></p>
            </div>
            <div class="ml-auto flex shrink-0 flex-col items-end gap-2">
              <span class="badge badge-sm preset-tonal-success">Read</span>
              {#if item.rating !== null && item.rating > 0}
                <StarRatingBadge rating={item.rating} />
              {:else}
                <span class="badge preset-tonal-surface">Unrated</span>
              {/if}
            </div>
          </div>
          <div class="mt-3 flex flex-col gap-2 border-t border-surface-300-700/40 pt-3">
            <StarRating
              value={item.rating}
              label={`Rating for ${item.title}`}
              busy={pendingRatingIds.has(item.id)}
              groupKey={`history-${item.id}`}
              onchange={(nextRating, trigger, clearedViaButton) =>
                void ratingSession.controller.update(item, nextRating, "history", trigger, clearedViaButton)}
            />
            <div class="flex flex-wrap items-center gap-1.5">
              <label class="sr-only" for={`read-date-${item.id}`}>Completion date for {item.title}</label>
              <input
                id={`read-date-${item.id}`}
                class="input min-h-9 w-auto min-w-[9.5rem] flex-1 px-2.5 py-1 text-xs preset-tonal-surface"
                type="date"
                max={todayIsoDate}
                value={readDateDrafts[item.id] ?? toDateInputValue(item.read_at)}
                disabled={pendingReadDateIds.has(item.id)}
                oninput={(event) =>
                  (readDateDrafts = {
                    ...readDateDrafts,
                    [item.id]: (event.currentTarget as HTMLInputElement).value,
                  })}
              />
              <button
                type="button"
                class="btn btn-xs btn-reflow min-h-9 preset-tonal-secondary"
                aria-label={`Save completion date for ${item.title}`}
                disabled={pendingReadDateIds.has(item.id)}
                onclick={() => void saveReadHistoryDate(item)}
              >Save date</button>
              {#if item.read_at}
                <button
                  type="button"
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                  aria-label={`Clear completion date for ${item.title}`}
                  disabled={pendingReadDateIds.has(item.id)}
                  onclick={() => void saveReadHistoryDate(item, null)}
                >Clear date</button>
              {/if}
            </div>
            {#if item.source === "goodreads_rss"}
              <p class="text-[11px] leading-4 text-surface-600-400">
                Synced from Goodreads RSS — future feed syncs may overwrite changes if Goodreads differs.
              </p>
            {/if}
          </div>
          <details
            class="group/details mt-3 border-t border-surface-300-700/40 pt-2"
            open={expandedReadingDetails.includes(item.id)}
            ontoggle={(event) => {
              const open = (event.currentTarget as HTMLDetailsElement).open;
              const isExpanded = expandedReadingDetails.includes(item.id);
              if (open !== isExpanded) toggleReadingDetails(item.id);
            }}
          >
            <summary
              class="flex min-h-9 cursor-pointer list-none items-center gap-2 text-left text-sm font-medium text-primary-600-400 [&::-webkit-details-marker]:hidden"
              aria-label={`Reading details for ${item.title} by ${item.author}`}
            >
              <span>Reading details</span>
              <ChevronDown size={15} aria-hidden="true" class="ml-auto transition group-open/details:rotate-180" />
            </summary>
            <div class="pt-2">
              <dl class="grid gap-2 text-xs">
                <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Imported from</dt><dd class="text-right text-surface-800-200">{readingSourceLabel(item.source)}</dd></div>
                <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Read date</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.read_at)}</dd></div>
                <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Added to Bookward</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.created_at)}</dd></div>
              </dl>
              <div class="mt-3 border-t border-surface-300-700/40 pt-3 text-xs leading-5">
                {#if item.algorithm_score !== null}
                  <p class="font-semibold text-surface-950-50">Current profile score: {item.algorithm_score.toFixed(1)} / 100</p>
                  <p class="mt-1 text-surface-700-300">This relative score compares the book with your other rated reads, excluding this title to avoid a self-match. It is not a probability or star rating.</p>
                  {#if item.algorithm_explanation.length}
                    <ul class="mt-2 list-disc space-y-1 pl-4 text-surface-700-300">
                      {#each item.algorithm_explanation as reason (reason)}<li>{reason}</li>{/each}
                    </ul>
                  {:else}
                    <p class="mt-2 text-surface-700-300">There are not yet other rated reads to compare with this title.</p>
                  {/if}
                {:else}
                  <p class="text-surface-700-300">Bookward could not calculate a current profile score. Try again later.</p>
                {/if}
                {#if item.rank_score !== null}
                  <p class="mt-3 border-t border-surface-300-700/40 pt-3 font-semibold text-surface-950-50">Score when Bookward last recommended it: {item.rank_score.toFixed(1)} / 100</p>
                {:else}
                  <p class="mt-3 border-t border-surface-300-700/40 pt-3 text-surface-700-300">Bookward had not previously recommended this title.</p>
                {/if}
              </div>
            </div>
          </details>
        </article>
      {/each}
    </div>
    {#if visibleReadingHistory.length < filteredReadingHistory.length}
      <div class="mt-5 flex justify-center"><button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => { immediate = true; visibleCount += 30; }}><ArrowRight size={14} /> Load more books</button></div>
    {/if}
  {:else}
    <div class="card flex min-h-64 flex-col items-center justify-center gap-3 border-dashed preset-tonal-surface p-8 text-center">
      <span class="grid size-12 place-items-center rounded-full preset-tonal-primary"><BookOpen size={22} /></span>
      <div>
        <h2 class="font-semibold text-surface-950-50">{decisionsSearch || readingHistoryRatingFilter !== "all" || readingHistorySourceFilter !== "all" ? "No read books match these filters" : "No read books yet"}</h2>
        <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">{decisionsSearch || readingHistoryRatingFilter !== "all" || readingHistorySourceFilter !== "all" ? "Change the search, rating, or source filter to see more books." : "Import a Goodreads or StoryGraph CSV, or a Goodreads read-shelf feed, in Settings to see your reading history here."}</p>
      </div>
    </div>
  {/if}
</section>
