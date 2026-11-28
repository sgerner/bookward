import { describe, expect, it } from "vitest";
import {
  READING_HISTORY_SCORE_BATCH_SIZE,
  applyReadingHistoryScores,
  buildViewUrl,
  countActiveCycleReadingHistoryScores,
  createScoreJobFenceController,
  createUrlNavigationController,
  isSameNavigationUrl,
  mergeLoadedBooks,
  readUrlViewState,
  reconcileBookMutation,
  reconcilePagedBooks,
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

  it("applies each 200-book batch immediately, sorts partial batches accurately on error, and counts only active-cycle scores", async () => {
    let readingHistory = Array.from({ length: 260 }, (_, idx) => ({
      id: idx + 1,
      title: `Book ${String(idx + 1).padStart(3, "0")}`,
      rating: 4,
      read_at: `2026-01-${String(30 - (idx % 28)).padStart(2, "0")}`,
      created_at: "2026-01-01T00:00:00Z",
      algorithm_score: null as number | null,
      algorithm_explanation: [] as string[],
      metadata_confidence: null as number | null,
    }));

    let scoreOffset = 0;
    let activeCycleScores = new Map<number, ReadingHistoryScorePatch>();
    let failSecondBatch = true;

    const firstRun = await runReadingHistoryScoreBatches({
      total: readingHistory.length,
      startOffset: scoreOffset,
      initialBuffer: activeCycleScores,
      fetchBatch: async (offset, limit) => {
        if (offset === 200 && failSecondBatch) {
          failSecondBatch = false;
          return { ok: false, status: 502, message: "Upstream score timeout." };
        }
        const count = Math.min(limit, readingHistory.length - offset);
        return {
          ok: true,
          status: 200,
          scores: Array.from({ length: count }, (_, idx) => {
            const id = offset + idx + 1;
            return {
              id,
              algorithm_score: id === 5 ? 99.4 : id === 2 ? 88.1 : 60 + (id % 20),
              algorithm_explanation: [`Reason ${id}`],
              metadata_confidence: 1,
            };
          }),
        };
      },
      onBatch: ({ nextOffset, batch, buffered }) => {
        const batchMap = new Map(batch.map((patch) => [patch.id, patch]));
        readingHistory = applyReadingHistoryScores(readingHistory, batchMap);
        activeCycleScores = buffered;
        scoreOffset = nextOffset;
      },
    });

    // Even though batch 2 failed, batch 1 (200 books) is already applied to readingHistory!
    expect(firstRun.status).toBe("error");
    expect(scoreOffset).toBe(200);
    expect(
      countActiveCycleReadingHistoryScores(readingHistory, activeCycleScores),
    ).toBe(200);
    expect(readingHistory.find((item) => item.id === 5)?.algorithm_score).toBe(99.4);
    expect(readingHistory.find((item) => item.id === 205)?.algorithm_score).toBeNull();

    // Partial sort puts scored batch-1 items first by score_high while keeping unscored 201..260 in chronological order
    const partialSorted = sortReadingHistory(
      readingHistory,
      "score_high",
      true,
      new Set(activeCycleScores.keys()),
    );
    expect(partialSorted[0].id).toBe(5);
    expect(partialSorted[1].id).toBe(2);
    const tailIds = partialSorted.slice(200).map((item) => item.id);
    const expectedChronologicalTail = sortReadingHistory(
      readingHistory.slice(200),
      "recent",
      true,
    ).map((item) => item.id);
    expect(tailIds).toEqual(expectedChronologicalTail);

    // Retry scoring resumes from offset 200 and finishes remaining 60 books
    const retryRun = await runReadingHistoryScoreBatches({
      total: readingHistory.length,
      startOffset: scoreOffset,
      initialBuffer: activeCycleScores,
      fetchBatch: async (offset, limit) => {
        const count = Math.min(limit, readingHistory.length - offset);
        return {
          ok: true,
          status: 200,
          scores: Array.from({ length: count }, (_, idx) => {
            const id = offset + idx + 1;
            return {
              id,
              algorithm_score: id === 250 ? 99.9 : 55,
              algorithm_explanation: [`Reason ${id}`],
              metadata_confidence: 1,
            };
          }),
        };
      },
      onBatch: ({ nextOffset, batch, buffered }) => {
        const batchMap = new Map(batch.map((patch) => [patch.id, patch]));
        readingHistory = applyReadingHistoryScores(readingHistory, batchMap);
        activeCycleScores = buffered;
        scoreOffset = nextOffset;
      },
    });
    expect(retryRun.status).toBe("ready");
    expect(
      countActiveCycleReadingHistoryScores(readingHistory, activeCycleScores),
    ).toBe(260);
    expect(
      sortReadingHistory(readingHistory, "score_high", false)[0].id,
    ).toBe(250);

    // Post-edit refresh resets activeCycleScores; if batch 1 fails, active-cycle count is 0 (not stale 260!)
    scoreOffset = 0;
    activeCycleScores = new Map();
    const failedPostEditRefresh = await runReadingHistoryScoreBatches({
      total: readingHistory.length,
      startOffset: scoreOffset,
      initialBuffer: activeCycleScores,
      fetchBatch: async () => ({
        ok: false,
        status: 503,
        message: "Engine busy.",
      }),
    });
    expect(failedPostEditRefresh.status).toBe("error");
    expect(
      countActiveCycleReadingHistoryScores(readingHistory, activeCycleScores),
    ).toBe(0);
  });
});

describe("score-job-fenced Discover synchronization", () => {
  it("supersedes older polls on rapid edits and refreshes Discover once when the latest job finishes", async () => {
    const polledJobs: string[] = [];
    const abortedSignals: string[] = [];
    let refreshCount = 0;
    const jobStates = new Map<string, string[]>([
      ["job-1", ["queued", "running", "complete"]],
      ["job-2", ["queued", "running", "complete"]],
      ["job-3", ["queued", "running", "complete"]],
    ]);

    const fence = createScoreJobFenceController({
      pollIntervalMs: 5,
      sleep: (_ms, signal) =>
        new Promise((resolve) => {
          const timer = setTimeout(resolve, 5);
          signal.addEventListener(
            "abort",
            () => {
              clearTimeout(timer);
              abortedSignals.push("sleep-aborted");
              resolve();
            },
            { once: true },
          );
        }),
      fetchJob: async (jobId, signal) => {
        polledJobs.push(jobId);
        signal.addEventListener("abort", () => abortedSignals.push(jobId), {
          once: true,
        });
        const queue = jobStates.get(jobId) ?? ["complete"];
        const nextStatus = queue.length > 1 ? queue.shift()! : queue[0];
        return {
          ok: true,
          status: 200,
          job: { id: jobId, kind: "score", status: nextStatus },
        };
      },
      refreshDiscover: async () => {
        refreshCount += 1;
      },
    });

    // Three rapid consecutive edits: job-1 and job-2 are superseded by job-3
    const p1 = fence.trackJob("job-1");
    await Promise.resolve();
    const p2 = fence.trackJob("job-2");
    await Promise.resolve();
    const p3 = fence.trackJob("job-3");

    await Promise.all([p1, p2, p3]);

    expect(refreshCount).toBe(1);
    expect(fence.needsDiscoverRefresh()).toBe(false);
    expect(polledJobs.filter((id) => id === "job-3").length).toBeGreaterThanOrEqual(3);
    expect(abortedSignals.length).toBeGreaterThan(0);
  });

  it("reloads Discover from rank 1 when loadMoreDiscover runs before a post-edit refresh finishes and paginates with zero duplicates or skipped promotions", async () => {
    // Pre-edit catalog: IDs 1..32; user already paged to 16 visible items
    let serverCatalog = Array.from({ length: 32 }, (_, idx) =>
      book(idx + 1, "recommended"),
    );
    let dataBooks = serverCatalog.slice(0, 24);
    let additionalDiscoverBooks: TestBook[] = [];
    let discoverVisibleCount = 16;
    let unfilteredDiscoverOffset = 24;
    let filteredDiscoverBooks = serverCatalog.slice(0, 8);
    let filteredDiscoverOffset = 8;

    let jobComplete = false;
    const fence = createScoreJobFenceController({
      pollIntervalMs: 5,
      fetchJob: async (jobId) => ({
        ok: true,
        status: 200,
        job: {
          id: jobId,
          kind: "score",
          status: jobComplete ? "complete" : "running",
        },
      }),
      refreshDiscover: async () => {
        // Mirrors +page.svelte refreshDiscoverAfterScoreJob()
        additionalDiscoverBooks = [];
        discoverVisibleCount = 8;
        filteredDiscoverBooks = [];
        filteredDiscoverOffset = 0;
        dataBooks = serverCatalog.slice(0, 24);
        unfilteredDiscoverOffset = dataBooks.length;
        filteredDiscoverBooks = serverCatalog.slice(0, 8);
        filteredDiscoverOffset = filteredDiscoverBooks.length;
      },
    });

    // Inline edit promotes book #30 and #29 to ranks 1 and 2 on the server while score job runs
    const mutation = fence.beginMutation();
    expect(fence.needsDiscoverRefresh()).toBe(true);
    mutation.commit("job-score-promote");

    // Reader clicks "Load more" BEFORE the score job finishes:
    const loadMoreWhilePending = (async () => {
      if (fence.needsDiscoverRefresh()) {
        await fence.flushDiscoverRefresh();
        return;
      }
      discoverVisibleCount += 8;
    })();

    // Background worker finishes rescoring: #30 and #29 jump to ranks 1 and 2!
    serverCatalog = [
      book(30, "recommended"),
      book(29, "recommended"),
      ...Array.from({ length: 30 }, (_, idx) => idx + 1)
        .filter((id) => id !== 30 && id !== 29)
        .map((id) => book(id, "recommended")),
      book(31, "recommended"),
      book(32, "recommended"),
    ];
    jobComplete = true;

    await loadMoreWhilePending;

    // Discover reloaded from rank 1 (offset 0) instead of revealing stale items 17..24!
    expect(discoverVisibleCount).toBe(8);
    expect(dataBooks.slice(0, 8).map((item) => item.id)).toEqual([
      30, 29, 1, 2, 3, 4, 5, 6,
    ]);
    expect(filteredDiscoverBooks.map((item) => item.id)).toEqual([
      30, 29, 1, 2, 3, 4, 5, 6,
    ]);

    // Subsequent pagination across pages 2, 3, and 4 returns zero duplicates and skips zero promoted matches
    discoverVisibleCount = 16;
    discoverVisibleCount = 24;
    const page4Fetch = serverCatalog.slice(unfilteredDiscoverOffset, unfilteredDiscoverOffset + 8);
    const existingIds = new Set([...dataBooks, ...additionalDiscoverBooks].map((b) => b.id));
    additionalDiscoverBooks = [
      ...additionalDiscoverBooks,
      ...page4Fetch.filter((b) => !existingIds.has(b.id)),
    ];
    unfilteredDiscoverOffset += page4Fetch.length;
    discoverVisibleCount = 32;

    const fullUnfilteredFeed = [...dataBooks, ...additionalDiscoverBooks].map(
      (item) => item.id,
    );
    expect(fullUnfilteredFeed).toHaveLength(32);
    expect(new Set(fullUnfilteredFeed).size).toBe(32);
    expect(fullUnfilteredFeed).toEqual(serverCatalog.map((item) => item.id));
  });
});
