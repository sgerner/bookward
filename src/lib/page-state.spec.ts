import { describe, expect, it, vi } from "vitest";
import {
  READING_HISTORY_SCORE_BATCH_SIZE,
  appendPagedBooks,
  applyReadingHistoryScores,
  buildRecommendationsSearchParams,
  buildViewUrl,
  createUrlNavigationController,
  fetchRecommendationsPage,
  isSameNavigationUrl,
  mergeLoadedBooks,
  readUrlViewState,
  reconcileBookMutation,
  reconcilePagedBooks,
  runPagedRecommendationsRequest,
  runReadingHistoryScoreBatches,
  sortReadingHistory,
  type DecisionFilter,
  type ReadingHistoryScorePatch,
  type UrlViewState,
  type View,
} from "./page-state";

type TestBook = {
  id: number;
  title: string;
  status: string;
};

const book = (id: number, status = "recommended"): TestBook => ({
  id,
  title: `Book ${id}`,
  status,
});

describe("URL view state helpers", () => {
  it("synchronizes view, History sub-filter, and digest mode from URL search params", () => {
    expect(readUrlViewState(new URL("http://bookward.test/"))).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=decisions&filter=read"),
      ),
    ).toEqual({
      view: "decisions",
      decisionFilter: "read",
      digestMode: false,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=decisions&filter=maybe_later"),
      ),
    ).toEqual({
      view: "decisions",
      decisionFilter: "maybe_later",
      digestMode: false,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=discover&digest=1"),
      ),
    ).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
    });
  });

  it("drops stale digest_period mode when server digest review was not found", () => {
    const staleUrl = new URL(
      "http://bookward.test/?view=discover&digest=1&digest_period=2026-W01",
    );
    expect(readUrlViewState(staleUrl, false)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
    });
    expect(readUrlViewState(staleUrl, true)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
    });
  });

  it("builds canonical URLs for home, tabs, History sub-filters, and digest review", () => {
    const start = new URL(
      "http://bookward.test/?view=decisions&filter=read",
    );
    const home = buildViewUrl(start, { view: "discover" });
    expect(home.pathname + home.search).toBe("/");

    const readHistory = buildViewUrl(new URL("http://bookward.test/"), {
      view: "decisions",
      decisionFilter: "read",
    });
    expect(readHistory.pathname + readHistory.search).toBe(
      "/?view=decisions&filter=read",
    );

    const allHistory = buildViewUrl(readHistory, {
      view: "decisions",
      decisionFilter: "all",
    });
    expect(allHistory.pathname + allHistory.search).toBe("/?view=decisions");

    const digest = buildViewUrl(
      new URL("http://bookward.test/?digest_period=2026-W40"),
      {
        view: "discover",
        digestMode: true,
        clearDigestPeriod: false,
      },
    );
    expect(digest.pathname + digest.search).toBe(
      "/?digest_period=2026-W40&view=discover",
    );
  });

  it("detects identical navigation URLs so active tabs do not push duplicate history entries", () => {
    const current = new URL("http://bookward.test/?view=saved");
    const duplicate = buildViewUrl(current, { view: "saved" });
    expect(isSameNavigationUrl(current, duplicate)).toBe(true);

    const next = buildViewUrl(current, {
      view: "decisions",
      decisionFilter: "read",
    });
    expect(isSameNavigationUrl(current, next)).toBe(false);
  });

  it("traverses multi-step tab and History sub-filter pushState history across Browser Back and Forward popstate without loops", () => {
    const historyStack: URL[] = [new URL("http://bookward.test/")];
    let historyIndex = 0;
    let pushCount = 0;
    let popCount = 0;
    let scrollCount = 0;
    let readingHistoryLoads = 0;
    let readingHistoryState: "idle" | "ready" = "idle";
    const evaluatedViews: View[] = [];
    let state: UrlViewState = readUrlViewState(historyStack[0]);

    const runReactiveEffects = () => {
      // Mirrors +page.svelte's reactive $effect on (page.shallow?.url ?? page.url)
      // and the automatic Read-history loader $effect when state === "idle".
      controller.syncFromUrl(new URL(historyStack[historyIndex].href));
      if (
        state.view === "decisions" &&
        state.decisionFilter === "read" &&
        readingHistoryState === "idle"
      ) {
        readingHistoryLoads += 1;
        readingHistoryState = "ready";
      }
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(historyStack[historyIndex].href),
      pushUrl: (nextUrl) => {
        pushCount += 1;
        historyStack.splice(historyIndex + 1);
        historyStack.push(new URL(nextUrl.href));
        historyIndex = historyStack.length - 1;
        // SvelteKit shallow pushState updates page.shallow.url, triggering syncFromUrl.
        runReactiveEffects();
      },
      scrollToTop: () => {
        scrollCount += 1;
      },
      onViewEvaluated: (view) => {
        evaluatedViews.push(view);
      },
      onRequestReadingHistoryLoad: () => {
        if (readingHistoryState === "idle") {
          readingHistoryLoads += 1;
          readingHistoryState = "ready";
        }
      },
    });

    const browserStep = (delta: -1 | 1) => {
      const targetIndex = historyIndex + delta;
      expect(targetIndex).toBeGreaterThanOrEqual(0);
      expect(targetIndex).toBeLessThan(historyStack.length);
      historyIndex = targetIndex;
      popCount += 1;
      // Mirrors both window popstate listener and SvelteKit page.shallow $effect firing.
      controller.syncFromUrl(new URL(historyStack[historyIndex].href));
      runReactiveEffects();
    };

    // Initial mount sync does not push history or scroll.
    runReactiveEffects();
    expect(pushCount).toBe(0);
    expect(scrollCount).toBe(0);

    // Clicking already-active Discover tab is a no-op.
    controller.go("discover");
    expect(pushCount).toBe(0);
    expect(historyStack).toHaveLength(1);

    // 8-step forward click sequence across tabs, History sub-filters, and Home.
    controller.go("saved");
    controller.go("saved"); // duplicate active tab click
    controller.go("decisions");
    controller.selectDecisionFilter("maybe_later");
    controller.selectDecisionFilter("maybe_later"); // duplicate active sub-filter click
    controller.selectDecisionFilter("rejected");
    controller.selectDecisionFilter("read");
    controller.go("sources");
    controller.go("settings");
    controller.goHome();

    const expectedTrail: Array<{
      path: string;
      view: View;
      filter: DecisionFilter;
    }> = [
      { path: "/", view: "discover", filter: "all" },
      { path: "/?view=saved", view: "saved", filter: "all" },
      { path: "/?view=decisions", view: "decisions", filter: "all" },
      {
        path: "/?view=decisions&filter=maybe_later",
        view: "decisions",
        filter: "maybe_later",
      },
      {
        path: "/?view=decisions&filter=rejected",
        view: "decisions",
        filter: "rejected",
      },
      {
        path: "/?view=decisions&filter=read",
        view: "decisions",
        filter: "read",
      },
      { path: "/?view=sources", view: "sources", filter: "all" },
      { path: "/?view=settings", view: "settings", filter: "all" },
      { path: "/", view: "discover", filter: "all" },
    ];

    expect(pushCount).toBe(8);
    expect(historyStack).toHaveLength(9);
    expect(
      historyStack.map((entry) => entry.pathname + entry.search),
    ).toEqual(expectedTrail.map((entry) => entry.path));
    // Sub-filter switches within History do not reset scroll; 5 view changes do.
    expect(scrollCount).toBe(5);
    expect(readingHistoryLoads).toBe(1);
    expect(evaluatedViews.length).toBeGreaterThan(0);

    // Simulate a read-history invalidation (e.g. Mark Read or import) before Back traversal.
    readingHistoryState = "idle";

    // Traverse all 8 steps Backward via popstate: zero pushState calls, constant history length.
    for (let index = expectedTrail.length - 2; index >= 0; index -= 1) {
      browserStep(-1);
      const expected = expectedTrail[index];
      expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
        expected.path,
      );
      expect(state).toEqual({
        view: expected.view,
        decisionFilter: expected.filter,
        digestMode: false,
      });
    }
    expect(pushCount).toBe(8);
    expect(historyStack).toHaveLength(9);
    expect(readingHistoryLoads).toBe(2);

    // Traverse all 8 steps Forward via popstate: zero pushState calls, exact restoration.
    for (let index = 1; index < expectedTrail.length; index += 1) {
      browserStep(1);
      const expected = expectedTrail[index];
      expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
        expected.path,
      );
      expect(state).toEqual({
        view: expected.view,
        decisionFilter: expected.filter,
        digestMode: false,
      });
    }
    expect(popCount).toBe(16);
    expect(pushCount).toBe(8);
    expect(historyStack).toHaveLength(9);
  });

  it("clears digest selection when navigating away from Discover and restores digestMode on Browser Back", () => {
    const historyStack: URL[] = [
      new URL("http://bookward.test/?view=discover&digest=1&digest_period=2026-W40"),
    ];
    let historyIndex = 0;
    let digestExitedCount = 0;
    let state: UrlViewState = readUrlViewState(historyStack[0], true);

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => true,
      getCurrentLocationUrl: () => new URL(historyStack[historyIndex].href),
      pushUrl: (nextUrl) => {
        historyStack.splice(historyIndex + 1);
        historyStack.push(new URL(nextUrl.href));
        historyIndex = historyStack.length - 1;
      },
      onExitDigestMode: () => {
        digestExitedCount += 1;
      },
    });

    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
    });

    controller.go("saved");
    expect(digestExitedCount).toBe(1);
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
      "/?view=saved",
    );
    expect(state).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
    });

    // Browser Back restores digestMode from ?view=discover&digest=1&digest_period=2026-W40.
    historyIndex -= 1;
    controller.syncFromUrl(historyStack[historyIndex]);
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
    });
  });
});

describe("paged card reconciliation past item 24", () => {
  it("preserves loaded Discover items past position 24 when curating a single card", () => {
    const initialServerBooks = Array.from({ length: 24 }, (_, idx) =>
      book(idx + 1, "recommended"),
    );
    const pagedDiscoverBooks = Array.from({ length: 8 }, (_, idx) =>
      book(idx + 25, "recommended"),
    );

    // Reader shortlists item #3; server overview shifts item #25 into the 24-item slice.
    const refreshedServerBooks = [
      ...initialServerBooks.filter((item) => item.id !== 3),
      book(25, "recommended"),
    ];
    const reconciled = reconcileBookMutation({
      serverBooks: refreshedServerBooks,
      serverDecisions: [],
      additionalDiscoverBooks: pagedDiscoverBooks,
      additionalDecisionBooks: [],
      id: 3,
      nextStatus: "saved",
      snapshot: book(3, "recommended"),
    });

    expect(reconciled.additionalDiscoverBooks.map((item) => item.id)).toEqual([
      26, 27, 28, 29, 30, 31, 32,
    ]);

    const merged = mergeLoadedBooks(
      refreshedServerBooks,
      [],
      reconciled.additionalDiscoverBooks,
      reconciled.additionalDecisionBooks,
    );
    expect(
      merged
        .filter((item) => item.status === "recommended")
        .map((item) => item.id),
    ).toEqual([
      1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21,
      22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32,
    ]);
  });

  it("moves a paged card past item 24 across Discover, History, Undo, and Mark Read without resetting pagination", () => {
    const serverBooks = Array.from({ length: 24 }, (_, idx) =>
      book(idx + 1, "recommended"),
    );
    const serverDecisions = Array.from({ length: 24 }, (_, idx) =>
      book(101 + idx, "rejected"),
    );
    const additionalDiscover = [
      book(25, "recommended"),
      book(26, "recommended"),
      book(27, "recommended"),
    ];
    const additionalDecisions = [
      book(125, "rejected"),
      book(126, "maybe_later"),
    ];

    // Pass on paged Discover item #26: removed from Discover page 2, preserved #25 and #27.
    const afterPass = reconcileBookMutation({
      serverBooks,
      serverDecisions,
      additionalDiscoverBooks: additionalDiscover,
      additionalDecisionBooks: additionalDecisions,
      id: 26,
      nextStatus: "rejected",
      snapshot: book(26, "recommended"),
    });
    expect(afterPass.additionalDiscoverBooks.map((item) => item.id)).toEqual([
      25, 27,
    ]);
    expect(afterPass.additionalDecisionBooks.map((item) => item.id)).toEqual([
      125, 126, 26,
    ]);

    // Undo restores item #26 back to its exact index (1) in additionalDiscoverBooks.
    const afterUndo = reconcileBookMutation({
      serverBooks,
      serverDecisions,
      additionalDiscoverBooks: afterPass.additionalDiscoverBooks,
      additionalDecisionBooks: afterPass.additionalDecisionBooks,
      id: 26,
      nextStatus: "recommended",
      snapshot: book(26, "recommended"),
      restoreDiscoverIndex: 1,
    });
    expect(afterUndo.additionalDiscoverBooks.map((item) => item.id)).toEqual([
      25, 26, 27,
    ]);
    expect(afterUndo.additionalDecisionBooks.map((item) => item.id)).toEqual([
      125, 126,
    ]);

    // Mark Read on paged History item #126 removes only #126 while keeping #125 and Discover items.
    const afterMarkRead = reconcileBookMutation({
      serverBooks,
      serverDecisions,
      additionalDiscoverBooks: afterUndo.additionalDiscoverBooks,
      additionalDecisionBooks: afterUndo.additionalDecisionBooks,
      id: 126,
      nextStatus: "read",
      snapshot: book(126, "maybe_later"),
    });
    expect(
      afterMarkRead.additionalDiscoverBooks.map((item) => item.id),
    ).toEqual([25, 26, 27]);
    expect(
      afterMarkRead.additionalDecisionBooks.map((item) => item.id),
    ).toEqual([125]);
  });

  it("deduplicates merged books by id before effects run when server slices shift", () => {
    const serverBooks = [book(1, "recommended"), book(25, "recommended")];
    const additionalDiscover = [book(25, "recommended"), book(26, "recommended")];
    const merged = mergeLoadedBooks(
      serverBooks,
      [],
      additionalDiscover,
      [],
      { 26: "saved" },
    );
    expect(merged).toEqual([
      book(1, "recommended"),
      book(25, "recommended"),
      book(26, "saved"),
    ]);

    const reconciled = reconcilePagedBooks(
      serverBooks,
      [],
      additionalDiscover,
      [],
    );
    expect(reconciled.additionalDiscoverBooks).toEqual([
      book(26, "recommended"),
    ]);
  });
});

describe("batched reading-history score buffering and sorting", () => {
  it("uses a bounded 200-row score batch size", () => {
    expect(READING_HISTORY_SCORE_BATCH_SIZE).toBe(200);
  });

  it("keeps stable chronological order while scores are buffered, then reorders once when scores commit", () => {
    const initialItems = [
      {
        id: 1,
        title: "Zulu",
        rating: 4,
        read_at: "2026-03-01",
        created_at: "2026-03-01T00:00:00Z",
        algorithm_score: null,
        algorithm_explanation: [] as string[],
        metadata_confidence: null,
      },
      {
        id: 2,
        title: "Alpha",
        rating: 5,
        read_at: "2026-02-01",
        created_at: "2026-02-01T00:00:00Z",
        algorithm_score: null,
        algorithm_explanation: [] as string[],
        metadata_confidence: null,
      },
      {
        id: 3,
        title: "Middle",
        rating: 3,
        read_at: "2026-01-01",
        created_at: "2026-01-01T00:00:00Z",
        algorithm_score: null,
        algorithm_explanation: [] as string[],
        metadata_confidence: null,
      },
    ];

    // While batches are still in flight (scoresPending=true), score_high preserves chronological order
    // instead of reshuffling cards alphabetically first.
    expect(
      sortReadingHistory(initialItems, "score_high", true).map((item) => item.id),
    ).toEqual([1, 2, 3]);

    // Buffer two batches into a Map before applying to readingHistory in a single pass.
    const buffered = new Map<number, ReadingHistoryScorePatch>();
    buffered.set(1, {
      id: 1,
      algorithm_score: 68.5,
      algorithm_explanation: ["Solid match"],
      metadata_confidence: 1,
    });
    buffered.set(2, {
      id: 2,
      algorithm_score: 94.2,
      algorithm_explanation: ["Top match"],
      metadata_confidence: 1,
    });
    buffered.set(3, {
      id: 3,
      algorithm_score: 81.0,
      algorithm_explanation: ["Good match"],
      metadata_confidence: 0.9,
    });

    const scored = applyReadingHistoryScores(initialItems, buffered);
    expect(
      sortReadingHistory(scored, "score_high", false).map((item) => item.id),
    ).toEqual([2, 3, 1]);
    expect(
      sortReadingHistory(scored, "score_low", false).map((item) => item.id),
    ).toEqual([1, 3, 2]);
  });

  it("preserves readingHistoryScoreOffset and buffered scores on partial batch failure, then retries from the failed offset", async () => {
    const requestedRanges: Array<[number, number]> = [];
    let failSecondBatchOnce = true;

    const makePatch = (id: number): ReadingHistoryScorePatch => ({
      id,
      algorithm_score: 50 + (id % 40),
      algorithm_explanation: [`Score for ${id}`],
      metadata_confidence: 1,
    });

    let readingHistoryScoreOffset = 0;
    let bufferedReadingHistoryScores = new Map<
      number,
      ReadingHistoryScorePatch
    >();

    const firstAttempt = await runReadingHistoryScoreBatches({
      total: 430,
      startOffset: readingHistoryScoreOffset,
      initialBuffer: bufferedReadingHistoryScores,
      fetchBatch: async (offset, limit) => {
        requestedRanges.push([offset, limit]);
        if (offset === 200 && failSecondBatchOnce) {
          failSecondBatchOnce = false;
          return {
            ok: false,
            status: 502,
            message: "Second batch timed out.",
          };
        }
        const count = Math.min(limit, 430 - offset);
        return {
          ok: true,
          status: 200,
          scores: Array.from({ length: count }, (_, idx) =>
            makePatch(offset + idx + 1),
          ),
        };
      },
      onBatch: ({ nextOffset, buffered }) => {
        readingHistoryScoreOffset = nextOffset;
        bufferedReadingHistoryScores = buffered;
      },
    });

    expect(firstAttempt.status).toBe("error");
    if (firstAttempt.status !== "error") throw new Error("Expected error");
    expect(firstAttempt.message).toBe("Second batch timed out.");
    expect(readingHistoryScoreOffset).toBe(200);
    expect(bufferedReadingHistoryScores.size).toBe(200);
    expect(requestedRanges).toEqual([
      [0, 200],
      [200, 200],
    ]);

    // Retrying resumes from readingHistoryScoreOffset (200) without re-fetching offset 0.
    const retryAttempt = await runReadingHistoryScoreBatches({
      total: 430,
      startOffset: readingHistoryScoreOffset,
      initialBuffer: bufferedReadingHistoryScores,
      fetchBatch: async (offset, limit) => {
        requestedRanges.push([offset, limit]);
        const count = Math.min(limit, 430 - offset);
        return {
          ok: true,
          status: 200,
          scores: Array.from({ length: count }, (_, idx) =>
            makePatch(offset + idx + 1),
          ),
        };
      },
      onBatch: ({ nextOffset, buffered }) => {
        readingHistoryScoreOffset = nextOffset;
        bufferedReadingHistoryScores = buffered;
      },
    });

    expect(retryAttempt.status).toBe("ready");
    if (retryAttempt.status !== "ready") throw new Error("Expected ready");
    expect(readingHistoryScoreOffset).toBe(600);
    expect(retryAttempt.buffered.size).toBe(430);
    expect(requestedRanges).toEqual([
      [0, 200],
      [200, 200],
      [200, 200],
      [400, 200],
    ]);
  });

  it("steps down from 200-row batches to 20-row batches if the server enforces the legacy 20-row limit", async () => {
    const requestedRanges: Array<[number, number]> = [];
    const outcome = await runReadingHistoryScoreBatches({
      total: 35,
      startOffset: 0,
      initialBuffer: new Map(),
      fetchBatch: async (offset, limit) => {
        requestedRanges.push([offset, limit]);
        if (limit > 20) {
          return {
            ok: false,
            status: 400,
            message: "Invalid reading history score range.",
          };
        }
        const count = Math.min(limit, 35 - offset);
        return {
          ok: true,
          status: 200,
          scores: Array.from({ length: count }, (_, idx) => ({
            id: offset + idx + 1,
            algorithm_score: 75,
            algorithm_explanation: [],
            metadata_confidence: 1,
          })),
        };
      },
    });

    expect(outcome.status).toBe("ready");
    if (outcome.status !== "ready") throw new Error("Expected ready");
    expect(outcome.buffered.size).toBe(35);
    expect(requestedRanges).toEqual([
      [0, 200],
      [0, 20],
      [20, 20],
    ]);
  });

  it("keeps dated reads ahead of undated past reads under recent, oldest, and pending score sorts", () => {
    const items = [
      {
        id: 10,
        title: "Undated Newer Import",
        rating: null,
        read_at: null,
        created_at: "2026-06-01T12:00:00Z",
        algorithm_score: null,
      },
      {
        id: 11,
        title: "Dated Older Read",
        rating: 4,
        read_at: "2024-02-10",
        created_at: "2026-01-01T00:00:00Z",
        algorithm_score: null,
      },
      {
        id: 12,
        title: "Dated Newer Read",
        rating: 5,
        read_at: "2025-09-15",
        created_at: "2026-01-02T00:00:00Z",
        algorithm_score: null,
      },
      {
        id: 13,
        title: "Undated Older Import",
        rating: 3,
        read_at: "",
        created_at: "2026-05-01T12:00:00Z",
        algorithm_score: null,
      },
    ];

    expect(sortReadingHistory(items, "recent").map((item) => item.id)).toEqual([
      12,
      11,
      10,
      13,
    ]);
    expect(sortReadingHistory(items, "oldest").map((item) => item.id)).toEqual([
      11,
      12,
      13,
      10,
    ]);
    expect(
      sortReadingHistory(items, "score_high", true).map((item) => item.id),
    ).toEqual([12, 11, 10, 13]);
  });
});

describe("paged recommendation fetch, abort, and deduplication helpers", () => {
  type TrackedTestBook = TestBook & {
    recommendation_run_id: string;
  };

  const trackedBook = (
    id: number,
    status = "recommended",
    runId = "run-abcd1234",
  ): TrackedTestBook => ({
    id,
    title: `Book ${id}`,
    status,
    recommendation_run_id: runId,
  });

  it("builds URLSearchParams with status, limit, offset, and optional trimmed search and genre", () => {
    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 0,
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=0");

    expect(
      buildRecommendationsSearchParams({
        status: "decisions",
        limit: 24,
        offset: 24,
        search: "   ",
        genre: "",
      }).toString(),
    ).toBe("status=decisions&limit=24&offset=24");

    expect(
      buildRecommendationsSearchParams({
        status: "maybe_later",
        limit: 24,
        offset: 48,
        search: "  solarpunk  ",
        genre: " Science Fiction ",
      }).toString(),
    ).toBe(
      "status=maybe_later&limit=24&offset=48&search=solarpunk&genre=Science+Fiction",
    );
  });

  it("forwards profileHeaders and AbortSignal, normalizes has_more, and retains recommendation_run_id", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      Response.json({
        items: [
          trackedBook(11, "recommended", "run-discover-001"),
          trackedBook(12, "recommended", ""),
        ],
        has_more: true,
      }),
    );

    const firstPage = await fetchRecommendationsPage<TrackedTestBook>({
      query: {
        status: "recommended",
        limit: 8,
        offset: 0,
        search: "quasar",
        genre: "Mystery",
      },
      headers: { "x-bookward-profile": "profile-42" },
      signal: controller.signal,
      fetchFn: fetchMock,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&search=quasar&genre=Mystery",
      {
        headers: { "x-bookward-profile": "profile-42" },
        signal: controller.signal,
      },
    );
    expect(firstPage).toEqual({
      items: [
        {
          id: 11,
          title: "Book 11",
          status: "recommended",
          recommendation_run_id: "run-discover-001",
        },
        {
          id: 12,
          title: "Book 12",
          status: "recommended",
          recommendation_run_id: "",
        },
      ],
      hasMore: true,
    });

    fetchMock.mockResolvedValueOnce(
      Response.json({
        items: [trackedBook(13, "rejected", "")],
        has_more: "yes",
      }),
    );
    const nonBooleanHasMore = await fetchRecommendationsPage<TrackedTestBook>({
      query: { status: "rejected", limit: 24, offset: 0 },
      fetchFn: fetchMock,
    });
    expect(nonBooleanHasMore.hasMore).toBe(false);
  });

  it("parses message, detail, malformed items, and non-JSON error fallbacks via payloadErrorMessage", async () => {
    const fetchMock = vi.fn<typeof fetch>();

    fetchMock.mockResolvedValueOnce(
      Response.json(
        { message: "  Choose a valid recommendation page.  " },
        { status: 400 },
      ),
    );
    await expect(
      fetchRecommendationsPage({
        query: { status: "recommended", limit: 8, offset: 0 },
        fetchFn: fetchMock,
      }),
    ).rejects.toThrow("Choose a valid recommendation page.");

    fetchMock.mockResolvedValueOnce(
      Response.json({ detail: "  Engine unavailable  " }, { status: 503 }),
    );
    await expect(
      fetchRecommendationsPage({
        query: { status: "decisions", limit: 24, offset: 0 },
        fallbackError: "Past decisions could not be loaded.",
        fetchFn: fetchMock,
      }),
    ).rejects.toThrow("Engine unavailable");

    fetchMock.mockResolvedValueOnce(
      Response.json({ items: "invalid", has_more: false }, { status: 200 }),
    );
    await expect(
      fetchRecommendationsPage({
        query: { status: "recommended", limit: 8, offset: 0 },
        fallbackError: "Recommendations could not be loaded.",
        fetchFn: fetchMock,
      }),
    ).rejects.toThrow("Recommendations could not be loaded.");

    fetchMock.mockResolvedValueOnce(
      new Response("Bad Gateway", {
        status: 502,
        headers: { "content-type": "text/plain" },
      }),
    );
    await expect(
      fetchRecommendationsPage({
        query: { status: "rejected", limit: 24, offset: 24 },
        fallbackError: "Past decisions could not be loaded.",
        fetchFn: fetchMock,
      }),
    ).rejects.toThrow("Past decisions could not be loaded.");
  });

  it("deduplicates incoming IDs against server and client slices while advancing offset by payload.items.length", () => {
    const serverSlice = [
      trackedBook(1, "recommended", "run-initial"),
      trackedBook(2, "recommended", "run-initial"),
    ];
    const currentPaged = [trackedBook(25, "recommended", "run-page-2")];
    const incomingPayloadItems = [
      trackedBook(2, "recommended", "run-page-3"),
      trackedBook(25, "recommended", "run-page-3"),
      trackedBook(26, "recommended", "run-page-3"),
      trackedBook(26, "recommended", "run-duplicate"),
      trackedBook(27, "recommended", "run-page-3"),
    ];

    const appended = appendPagedBooks({
      current: currentPaged,
      incoming: incomingPayloadItems,
      offset: 24,
      exclude: serverSlice,
    });

    expect(appended.nextOffset).toBe(29);
    expect(appended.items).toEqual([
      trackedBook(25, "recommended", "run-page-2"),
      trackedBook(26, "recommended", "run-page-3"),
      trackedBook(27, "recommended", "run-page-3"),
    ]);
  });

  it("aborts superseded AbortControllers, keeps loading active until the latest request finishes, and suppresses stale responses", async () => {
    let activeController: AbortController | null = null;
    let loading = false;
    let errorMessage = "prior error";
    const committedKeys: string[] = [];
    const errorCallbacks: string[] = [];

    let resolveFirst!: (value: Response) => void;
    let resolveSecond!: (value: Response) => void;

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveSecond = resolve;
          }),
      );

    const firstTask = runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "recommended", limit: 8, offset: 0, search: "du" },
      headers: { "x-bookward-profile": "reader-1" },
      fetchFn: fetchMock,
      getController: () => activeController,
      setController: (next) => {
        activeController = next;
      },
      setLoading: (next) => {
        loading = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
      onSuccess: () => {
        committedKeys.push("du");
      },
      onError: (msg) => {
        errorCallbacks.push(msg);
      },
    });

    const firstController = activeController as AbortController | null;
    expect(firstController).not.toBeNull();
    expect(firstController?.signal.aborted).toBe(false);
    expect(loading).toBe(true);
    expect(errorMessage).toBe("");

    // Supersede with a newer filter query before the first request resolves.
    const secondTask = runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "recommended", limit: 8, offset: 0, search: "dune" },
      headers: { "x-bookward-profile": "reader-1" },
      fetchFn: fetchMock,
      getController: () => activeController,
      setController: (next) => {
        activeController = next;
      },
      setLoading: (next) => {
        loading = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
      onSuccess: () => {
        committedKeys.push("dune");
      },
      onError: (msg) => {
        errorCallbacks.push(msg);
      },
    });

    expect(firstController?.signal.aborted).toBe(true);
    expect(activeController).not.toBe(firstController);

    // Even if the superseded response resolves, it is ignored and does not clear loading.
    resolveFirst(
      Response.json({
        items: [trackedBook(1, "recommended", "run-stale")],
        has_more: false,
      }),
    );
    expect(await firstTask).toEqual({ status: "aborted" });
    expect(loading).toBe(true);
    expect(activeController).not.toBeNull();
    expect(committedKeys).toEqual([]);

    resolveSecond(
      Response.json({
        items: [trackedBook(2, "recommended", "run-fresh")],
        has_more: true,
      }),
    );
    const secondOutcome = await secondTask;
    expect(secondOutcome).toEqual({
      status: "ready",
      items: [trackedBook(2, "recommended", "run-fresh")],
      hasMore: true,
    });
    expect(committedKeys).toEqual(["dune"]);
    expect(errorCallbacks).toEqual([]);
    expect(loading).toBe(false);
    expect(activeController).toBeNull();
  });

  it("suppresses AbortError rejections and stale load-more filter keys, while distinguishing initial vs load-more errors", async () => {
    let controller: AbortController | null = null;
    let loading = false;
    let errorMessage = "";
    const onError = vi.fn();

    // 1. Direct AbortError rejection is suppressed without setting error state.
    const abortError = new DOMException("The operation was aborted.", "AbortError");
    const abortedOutcome = await runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "recommended", limit: 8, offset: 8 },
      fetchFn: vi.fn<typeof fetch>().mockRejectedValueOnce(abortError),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
      setLoading: (next) => {
        loading = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
      onError,
    });
    expect(abortedOutcome).toEqual({ status: "aborted" });
    expect(errorMessage).toBe("");
    expect(onError).not.toHaveBeenCalled();
    expect(loading).toBe(false);
    expect(controller).toBeNull();

    // 2. Stale load-more key (active filter changed while request was in flight) does not commit.
    let activeKey = "decisions\u0000mystery\u0000";
    const expectedKey = activeKey;
    const onStaleSuccess = vi.fn();
    const staleOutcome = await runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "decisions", limit: 24, offset: 24, search: "mystery" },
      fetchFn: vi.fn<typeof fetch>().mockImplementationOnce(async () => {
        activeKey = "rejected\u0000mystery\u0000";
        return Response.json({
          items: [trackedBook(90, "rejected", "")],
          has_more: false,
        });
      }),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
      setLoading: (next) => {
        loading = next;
      },
      isCurrent: () => activeKey === expectedKey,
      onSuccess: onStaleSuccess,
    });
    expect(staleOutcome).toEqual({ status: "stale" });
    expect(onStaleSuccess).not.toHaveBeenCalled();
    expect(loading).toBe(false);
    expect(controller).toBeNull();

    // 3. Non-aborted error invokes setError and onError with the view-specific fallback.
    let loadedCards = [trackedBook(101, "rejected", "")];
    const errorOutcome = await runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "decisions", limit: 24, offset: 24 },
      fallbackError: "Past decisions could not be loaded.",
      fetchFn: vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({}, { status: 500 })),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
      setLoading: (next) => {
        loading = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
    });
    expect(errorOutcome).toEqual({
      status: "error",
      message: "Past decisions could not be loaded.",
    });
    expect(errorMessage).toBe("Past decisions could not be loaded.");
    expect(loadedCards).toEqual([trackedBook(101, "rejected", "")]);
    expect(loading).toBe(false);
    expect(controller).toBeNull();

    // Initial filter fetch passes onError to reset slices on non-aborted failure.
    await runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "decisions", limit: 24, offset: 0, search: "fail" },
      fallbackError: "Past decisions could not be loaded.",
      fetchFn: vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(
          Response.json({ message: "Database locked" }, { status: 503 }),
        ),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
      onError: () => {
        loadedCards = [];
      },
    });
    expect(errorMessage).toBe("Database locked");
    expect(loadedCards).toEqual([]);
  });
});
