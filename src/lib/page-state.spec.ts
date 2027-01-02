import { describe, expect, it, vi } from "vitest";
import {
  READING_HISTORY_SCORE_BATCH_SIZE,
  appendPagedBooks,
  applyBookStatusDeltas,
  applyCandidateEligibilityToBookSlices,
  applyMergedReadHistory,
  applyReadHistoryDelta,
  applyReadingHistoryScores,
  applySourceEnabledToBookSlices,
  buildActiveWorkspaceReloadUrl,
  buildDiscoverFilterKey,
  buildRecommendationsSearchParams,
  buildViewUrl,
  classifyBookReleaseStatus,
  clearReadingHistoryScores,
  collectShortlistBookIds,
  computeShortlistTotalCount,
  createReadingHistoryScoreController,
  createUrlNavigationController,
  fetchRecommendationsPage,
  isBookUpcomingRelease,
  isOneTimeSourceCompleted,
  isSameNavigationUrl,
  isScoreReadingHistorySort,
  isSeriesStarter,
  matchesBookReleaseStatus,
  normalizeHydratedSlices,
  parseBookPublicationYear,
  parseReadingHistoryScoreIds,
  readReleaseStatus,
  readUrlViewState,
  reconcilePagedBooks,
  reconcileUnknownBookDeltas,
  resolveNeededHydrationTarget,
  retainActiveUndoDetachedBooks,
  runPagedRecommendationsRequest,
  runReadingHistoryScoreIdBatches,
  shouldNavigateForWorkspaceReload,
  shouldRefillDrainedSlice,
  shouldReloadForSourceToggle,
  shouldResetReadingHistoryAfterAction,
  sortReadingHistory,
  splitOverviewBooks,
  type DecisionFilter,
  type ReadingHistoryScoreControllerState,
  type ReadingHistoryScorePatch,
  type ReadingHistorySort,
  type UrlViewState,
  type View,
} from "./page-state";
import {
  didCatalogAuditComplete,
  normalizeCatalogQuality,
  shouldPollCatalogAudit,
} from "./catalog-quality";
import {
  createDiscoverSessionController,
  reconcileDiscoverMutedAuthors,
} from "./discover-reconciliation";
import { buildMutedAuthorKeySet } from "./muted-authors";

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
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=decisions&filter=read"),
      ),
    ).toEqual({
      view: "decisions",
      decisionFilter: "read",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=decisions&filter=waiting"),
      ),
    ).toEqual({
      view: "decisions",
      decisionFilter: "waiting",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=discover&digest=1"),
      ),
    ).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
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
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });
    expect(readUrlViewState(staleUrl, true)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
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
      "/?digest_period=2026-W40&view=discover&digest=1",
    );
    expect(readUrlViewState(digest, true)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    const emptyPeriodUrl = new URL(
      "http://bookward.test/?view=discover&digest=1&digest_period=",
    );
    expect(readUrlViewState(emptyPeriodUrl, true)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });
  });

  it("round-trips shortlist mood and pace filters in URLs and strips them outside saved view", () => {
    const shortlistUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      moods: ["mysterious", "dark", "mysterious"],
      pace: "slow",
    });
    expect(shortlistUrl.pathname + shortlistUrl.search).toBe(
      "/?view=saved&mood=dark&mood=mysterious&pace=slow",
    );
    expect(readUrlViewState(shortlistUrl)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      moods: ["dark", "mysterious"],
      pace: "slow",
    });

    const clearedUrl = buildViewUrl(shortlistUrl, {
      view: "saved",
      moods: [],
      pace: "",
    });
    expect(clearedUrl.pathname + clearedUrl.search).toBe("/?view=saved");

    const switchedViewUrl = buildViewUrl(shortlistUrl, {
      view: "discover",
    });
    expect(switchedViewUrl.pathname + switchedViewUrl.search).toBe("/");

    const invalidParamsUrl = new URL(
      "http://bookward.test/?view=saved&mood=bogus&mood=Tense&pace=turbo",
    );
    expect(readUrlViewState(invalidParamsUrl)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      moods: ["tense"],
    });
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
    controller.selectDecisionFilter("waiting");
    controller.selectDecisionFilter("waiting"); // duplicate active sub-filter click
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
        path: "/?view=decisions&filter=waiting",
        view: "decisions",
        filter: "waiting",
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
        discoverSourceId: null,
        similarToRead: null,
        similarToCandidate: null,
        similarToList: null,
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
        discoverSourceId: null,
        similarToRead: null,
        similarToCandidate: null,
        similarToList: null,
      });
    }
    expect(popCount).toBe(16);
    expect(pushCount).toBe(8);
    expect(historyStack).toHaveLength(9);
  });

  it("preserves digest=1, digest_period, and selection across tabs and History filters until goHome exits digest mode", () => {
    const historyStack: URL[] = [
      new URL("http://bookward.test/?view=discover&digest=1&digest_period=2026-W40"),
    ];
    let historyIndex = 0;
    let digestExitedCount = 0;
    let selectedDigestIds = new Set<number>([101, 202]);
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
        selectedDigestIds = new Set();
      },
    });

    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    controller.go("saved");
    expect(digestExitedCount).toBe(0);
    expect([...selectedDigestIds]).toEqual([101, 202]);
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
      "/?view=saved&digest=1&digest_period=2026-W40",
    );
    expect(state).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });
    // Browser refresh on Shortlist preserves active digest review state.
    expect(readUrlViewState(historyStack[historyIndex], true)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    controller.go("decisions");
    controller.selectDecisionFilter("waiting");
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
      "/?view=decisions&digest=1&digest_period=2026-W40&filter=waiting",
    );
    expect(state).toEqual({
      view: "decisions",
      decisionFilter: "waiting",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    controller.go("settings");
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
      "/?view=settings&digest=1&digest_period=2026-W40",
    );

    controller.go("discover");
    expect(digestExitedCount).toBe(0);
    expect([...selectedDigestIds]).toEqual([101, 202]);
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
      "/?view=discover&digest=1&digest_period=2026-W40",
    );

    // Explicit goHome exits digest mode, clears selection, and deletes digest & digest_period.
    controller.goHome();
    expect(digestExitedCount).toBe(1);
    expect([...selectedDigestIds]).toEqual([]);
    expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe("/");
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    // Browser Back restores digestMode from ?view=discover&digest=1&digest_period=2026-W40.
    historyIndex -= 1;
    controller.syncFromUrl(historyStack[historyIndex]);
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: true,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });
  });

  it("reports viewChanged=false on same-view syncFromUrl and viewChanged=true only on actual view transitions", () => {
    const evaluations: Array<{
      view: View;
      viewChanged: boolean | undefined;
      source: string | undefined;
    }> = [];
    const readingHistoryRequests: Array<boolean | undefined> = [];
    let state: UrlViewState = {
      view: "sources",
      decisionFilter: "all",
      digestMode: false,
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL("http://bookward.test/?view=sources"),
      pushUrl: () => {},
      onViewEvaluated: (view, meta) => {
        evaluations.push({
          view,
          viewChanged: meta?.viewChanged,
          source: meta?.source,
        });
      },
      onRequestReadingHistoryLoad: (meta) => {
        readingHistoryRequests.push(meta?.clearError);
      },
    });

    // Initial mount / repeated URL sync on ?view=sources has viewChanged: false
    controller.syncFromUrl(new URL("http://bookward.test/?view=sources"));
    controller.syncFromUrl(new URL("http://bookward.test/?view=sources&foo=1"));
    expect(evaluations).toEqual([
      { view: "sources", viewChanged: false, source: "sync" },
      { view: "sources", viewChanged: false, source: "sync" },
    ]);

    // Navigating to settings sets viewChanged: true
    controller.go("settings");
    // Subsequent shallow URL sync after state updated to settings has viewChanged: false
    controller.syncFromUrl(new URL("http://bookward.test/?view=settings"));
    expect(evaluations.slice(2)).toEqual([
      { view: "settings", viewChanged: true, source: "navigate" },
      { view: "settings", viewChanged: false, source: "sync" },
    ]);

    // Navigating to History -> Read sets clearError: true; duplicate Read filter click sets clearError: false
    controller.go("decisions", "read");
    controller.selectDecisionFilter("read");
    expect(readingHistoryRequests).toEqual([true, false]);
  });
});

describe("paged card reconciliation past item 24", () => {
  it("deduplicates paged books by id via reconcilePagedBooks when server slices shift", () => {
    const serverBooks = [book(1, "recommended"), book(25, "recommended")];
    const additionalDiscover = [book(25, "recommended"), book(26, "recommended")];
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

  it("reconciles filtered Discover Librarr acquisitions via applyBookStatusDeltas", () => {
    const serverBooks = [book(1, "recommended")];
    const additionalDiscoverBooks = [
      book(25, "recommended"),
      book(26, "recommended"),
    ];
    const filteredDiscoverBooks = [
      book(1, "recommended"),
      book(25, "recommended"),
      book(99, "recommended"),
    ];

    const applied = applyBookStatusDeltas(
      {
        serverBooks,
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks,
        additionalDecisionBooks: [],
        filteredDiscoverBooks,
        queriedDecisionBooks: [],
        detachedBooks: new Map<number, TestBook>(),
      },
      [{ id: 99, status: "imported" }],
    );
    expect(
      applied.filteredDiscoverBooks
        .filter((item) => item.status === "recommended")
        .map((item) => item.id),
    ).toEqual([1, 25]);
    expect(applied.filteredDiscoverOffset).toBe(2);
    expect(applied.detachedBooks.get(99)).toEqual(book(99, "imported"));
  });

  it("patches saved_at on imported transitions via applyBookStatusDeltas without clobbering existing saved_at", () => {
    type SavedAtBook = TestBook & { saved_at?: string | null };
    const recommendedBook: SavedAtBook = { ...book(99, "recommended"), saved_at: null };
    const alreadySavedBook: SavedAtBook = {
      ...book(100, "saved"),
      saved_at: "2025-03-01T10:15:00Z",
    };

    const afterDirectImport = applyBookStatusDeltas<SavedAtBook>(
      {
        serverBooks: [recommendedBook],
        serverShortlistBooks: [alreadySavedBook],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map<number, SavedAtBook>(),
      },
      [
        { id: 99, status: "imported", saved_at: "2026-05-01T12:00:00Z" },
        { id: 100, status: "imported" },
      ],
    );

    expect(afterDirectImport.serverShortlistBooks.find((item) => item.id === 99)).toMatchObject({
      id: 99,
      status: "imported",
      saved_at: "2026-05-01T12:00:00Z",
    });
    expect(afterDirectImport.serverShortlistBooks.find((item) => item.id === 100)).toMatchObject({
      id: 100,
      status: "imported",
      saved_at: "2025-03-01T10:15:00Z",
    });
  });

  it("keeps dormant 'new' Shortlist removals out of Discover, History, and detached slices, then restores on Undo", () => {
    const afterRemove = applyBookStatusDeltas(
      {
        serverBooks: [book(1, "recommended")],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [book(1, "recommended")],
        queriedDecisionBooks: [book(200, "maybe_later")],
        detachedBooks: new Map<number, TestBook>([[42, book(42, "imported")]]),
      },
      [{ id: 42, status: "new" }],
      {
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: true,
      },
    );
    expect(afterRemove.detachedBooks.has(42)).toBe(false);
    expect(afterRemove.filteredDiscoverBooks).toEqual([book(1, "recommended")]);
    expect(afterRemove.queriedDecisionBooks).toEqual([book(200, "maybe_later")]);

    const afterUndo = applyBookStatusDeltas(
      afterRemove,
      [{ id: 42, status: "imported" }],
      {
        fallbackSnapshots: new Map([[42, book(42, "imported")]]),
      },
    );
    expect(afterUndo.detachedBooks.get(42)).toEqual(book(42, "imported"));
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

  it("sorts Lowest rating ascending with unrated books last and sorts Author A–Z with title tie-breaks without triggering score-sort mode", async () => {
    expect(isScoreReadingHistorySort("rating_low")).toBe(false);
    expect(isScoreReadingHistorySort("author")).toBe(false);

    const items = [
      {
        id: 1,
        title: "Unrated Zebra",
        author: "Octavia E. Butler",
        rating: null as number | null,
        read_at: "2026-04-01",
        created_at: "2026-04-01T00:00:00Z",
        algorithm_score: 70,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
      {
        id: 2,
        title: "Quarter Star",
        author: "Becky Chambers",
        rating: 0.25,
        read_at: "2026-03-01",
        created_at: "2026-03-01T00:00:00Z",
        algorithm_score: 65,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
      {
        id: 3,
        title: "Unrated Alpha",
        author: "Ann Leckie",
        rating: 0,
        read_at: "2026-02-01",
        created_at: "2026-02-01T00:00:00Z",
        algorithm_score: 60,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
      {
        id: 4,
        title: "Five Star",
        author: "Becky Chambers",
        rating: 5,
        read_at: "2026-01-15",
        created_at: "2026-01-15T00:00:00Z",
        algorithm_score: 92,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
      {
        id: 5,
        title: "Low Tie B",
        author: "Ursula K. Le Guin",
        rating: 1.5,
        read_at: "2026-01-10",
        created_at: "2026-01-10T00:00:00Z",
        algorithm_score: 75,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
      {
        id: 6,
        title: "Low Tie A",
        author: "Amal El-Mohtar",
        rating: 1.5,
        read_at: "2026-01-05",
        created_at: "2026-01-05T00:00:00Z",
        algorithm_score: 74,
        algorithm_explanation: [] as string[],
        metadata_confidence: 1,
      },
    ];

    expect(
      sortReadingHistory(items, "rating_low").map((item) => item.id),
    ).toEqual([2, 6, 5, 4, 3, 1]);

    expect(
      sortReadingHistory(items, "author").map((item) => item.id),
    ).toEqual([1, 4, 2, 6, 5, 3]);

    // Switching between non-score sorts (recent -> rating_low -> author) on already-scored visible items
    // issues zero network requests even if off-screen items remain unscored.
    let currentItems = [
      ...items,
      {
        id: 99,
        title: "Offscreen Unscored",
        author: "Zadie Smith",
        rating: 4,
        read_at: "2025-01-01",
        created_at: "2025-01-01T00:00:00Z",
        algorithm_score: null as number | null,
        algorithm_explanation: [] as string[],
        metadata_confidence: null as number | null,
      },
    ];
    let currentSort: "recent" | "rating_low" | "author" = "recent";
    const fetchBatch = vi.fn(async () => ({ ok: true, status: 200, scores: [] }));
    const controller = createReadingHistoryScoreController({
      getItems: () => currentItems,
      setItems: (next) => {
        currentItems = next;
      },
      getContext: () => ({
        isOpen: true,
        ready: true,
        sort: currentSort,
        visibleItems: items,
        matchingItems: currentItems,
      }),
      fetchBatch,
    });

    await controller.sync();
    currentSort = "rating_low";
    await controller.sync();
    currentSort = "author";
    await controller.sync();
    expect(fetchBatch).not.toHaveBeenCalled();
  });

  it("sorts Reading History titles without leading English articles and authors by surname with title filing tie-breaks", () => {
    const items = [
      {
        id: 1,
        title: "A Wizard of Earthsea",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-01-01",
        created_at: "2026-01-01T00:00:00Z",
        algorithm_score: 90,
      },
      {
        id: 2,
        title: "An Ember in the Ashes",
        author: "Sabaa Tahir",
        rating: 4,
        read_at: "2026-01-02",
        created_at: "2026-01-02T00:00:00Z",
        algorithm_score: 85,
      },
      {
        id: 3,
        title: "The Dispossessed",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-01-03",
        created_at: "2026-01-03T00:00:00Z",
        algorithm_score: 92,
      },
      {
        id: 4,
        title: "Foundation",
        author: "Isaac Asimov",
        rating: 4.5,
        read_at: "2026-01-04",
        created_at: "2026-01-04T00:00:00Z",
        algorithm_score: 88,
      },
      {
        id: 5,
        title: "Stride Toward Freedom",
        author: "Martin Luther King Jr.",
        rating: 5,
        read_at: "2026-01-05",
        created_at: "2026-01-05T00:00:00Z",
        algorithm_score: 89,
      },
      {
        id: 6,
        title: "The Republic",
        author: "Plato",
        rating: 4,
        read_at: "2026-01-06",
        created_at: "2026-01-06T00:00:00Z",
        algorithm_score: 84,
      },
      {
        id: 7,
        title: '"The" Anthology',
        author: undefined,
        rating: 3,
        read_at: "2026-01-07",
        created_at: "2026-01-07T00:00:00Z",
        algorithm_score: 70,
      },
    ];

    expect(sortReadingHistory(items, "title").map((item) => item.title)).toEqual([
      "The Dispossessed",
      "An Ember in the Ashes",
      "Foundation",
      "The Republic",
      "Stride Toward Freedom",
      '"The" Anthology',
      "A Wizard of Earthsea",
    ]);

    expect(sortReadingHistory(items, "author").map((item) => item.title)).toEqual([
      "Foundation",
      "Stride Toward Freedom",
      "The Dispossessed",
      "A Wizard of Earthsea",
      "The Republic",
      "An Ember in the Ashes",
      '"The" Anthology',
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

  it("sorts partial read dates by the start of their represented period", () => {
    const items = ["2024", "2024-06", "2024-06-15", "2024-05-31"].map(
      (read_at, index) => ({
        id: index + 1,
        title: `Read ${read_at}`,
        rating: null,
        read_at,
        created_at: "2026-01-01T00:00:00Z",
        algorithm_score: null,
      }),
    );

    expect(sortReadingHistory(items, "recent").map((item) => item.id)).toEqual([
      3,
      2,
      4,
      1,
    ]);
    expect(sortReadingHistory(items, "oldest").map((item) => item.id)).toEqual([
      1,
      4,
      2,
      3,
    ]);
  });

  it("clears Discover search and genre filters via onResetDiscoverFilters when goHome is invoked", () => {
    let state: UrlViewState = {
      view: "decisions",
      decisionFilter: "waiting",
      digestMode: false,
    };
    let currentUrl = new URL("http://bookward.test/?view=decisions&filter=waiting");
    let discoverSearch = "quasar";
    let discoverGenre = "Space Opera";
    let discoverVisibleCount = 16;
    let resetCalls = 0;

    const controller = createUrlNavigationController({
      getState: () => state,
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => currentUrl,
      pushUrl: (nextUrl) => {
        currentUrl = nextUrl;
      },
      onResetDiscoverFilters: () => {
        resetCalls += 1;
        discoverSearch = "";
        discoverGenre = "";
        discoverVisibleCount = 8;
      },
    });

    controller.goHome();
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(resetCalls).toBe(1);
    expect(discoverSearch).toBe("");
    expect(discoverGenre).toBe("");
    expect(discoverVisibleCount).toBe(8);

    // Invoking goHome while already on "/" also resets active client Discover filters.
    discoverSearch = "piranesi";
    discoverGenre = "Fantasy";
    discoverVisibleCount = 24;
    controller.goHome();
    expect(resetCalls).toBe(2);
    expect(discoverSearch).toBe("");
    expect(discoverGenre).toBe("");
    expect(discoverVisibleCount).toBe(8);
  });

  it("parses, serializes, and navigates Discover source deep links (?source=<id>)", () => {
    expect(readUrlViewState(new URL("http://bookward.test/?source=14"))).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: 14,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    // Non-positive, non-numeric, or non-discover source params are ignored.
    for (const raw of [
      "http://bookward.test/?source=0",
      "http://bookward.test/?source=-3",
      "http://bookward.test/?source=abc",
      "http://bookward.test/?view=sources&source=14",
      "http://bookward.test/?view=discover&digest=1&source=14",
    ]) {
      expect(readUrlViewState(new URL(raw)).discoverSourceId).toBeNull();
    }

    const scopedUrl = buildViewUrl(new URL("http://bookward.test/?view=sources"), {
      view: "discover",
      discoverSourceId: 14,
    });
    expect(scopedUrl.pathname + scopedUrl.search).toBe("/?source=14");

    const clearedUrl = buildViewUrl(scopedUrl, {
      view: "discover",
      discoverSourceId: null,
    });
    expect(clearedUrl.pathname + clearedUrl.search).toBe("/");

    // buildRecommendationsSearchParams forwards positive sourceId and omits null/invalid values.
    const paramsWithSource = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      sourceId: 14,
    });
    expect(paramsWithSource.get("source_id")).toBe("14");
    const paramsWithoutSource = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      sourceId: null,
    });
    expect(paramsWithoutSource.get("source_id")).toBeNull();

    // selectDiscoverSource navigates from Sources to /?source=<id> and clears back to /.
    let currentUrl = new URL("http://bookward.test/?view=sources");
    let state: UrlViewState = readUrlViewState(currentUrl);
    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => currentUrl,
      pushUrl: (nextUrl) => {
        currentUrl = nextUrl;
      },
    });

    controller.selectDiscoverSource(14);
    expect(currentUrl.pathname + currentUrl.search).toBe("/?source=14");
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: 14,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    controller.selectDiscoverSource(null);
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverSourceId).toBeNull();
  });

  it("resets stale Discover filters only when selectDiscoverSource navigates from another view", () => {
    let currentUrl = new URL("http://bookward.test/?view=sources");
    let state: UrlViewState = readUrlViewState(currentUrl);
    let discoverSearch = "orbital";
    let discoverGenre = "Space Opera";
    let resetCalls = 0;

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => currentUrl,
      pushUrl: (nextUrl) => {
        currentUrl = nextUrl;
      },
      onResetDiscoverFilters: () => {
        resetCalls += 1;
        discoverSearch = "";
        discoverGenre = "";
        state = { ...state, discoverSourceId: null };
      },
    });

    // Navigating from Sources into Discover clears stale search/genre while keeping the chosen source.
    controller.selectDiscoverSource(14);
    expect(resetCalls).toBe(1);
    expect(discoverSearch).toBe("");
    expect(discoverGenre).toBe("");
    expect(state).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: 14,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    // Changing Source while already on Discover preserves active search and genre filters.
    discoverSearch = "cosmos";
    discoverGenre = "Science Fiction";
    controller.selectDiscoverSource(22);
    expect(resetCalls).toBe(1);
    expect(discoverSearch).toBe("cosmos");
    expect(discoverGenre).toBe("Science Fiction");
    expect(state.discoverSourceId).toBe(22);
  });

  it("parses, serializes, and navigates Discover similar-books deep links and isolates Digest mode", async () => {
    expect(
      readUrlViewState(new URL("http://bookward.test/?similar_to_read=42")),
    ).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: 42,
      similarToCandidate: null,
      similarToList: null,
    });

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?similar_to_candidate=99"),
      ),
    ).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: 99,
      similarToList: null,
    });

    expect(
      readUrlViewState(new URL("http://bookward.test/?similar_to_list=7")),
    ).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: 7,
    });

    // Invalid, non-discover, digest-mode, or conflicting dual params are ignored.
    for (const raw of [
      "http://bookward.test/?similar_to_read=0",
      "http://bookward.test/?similar_to_candidate=-5",
      "http://bookward.test/?similar_to_list=0",
      "http://bookward.test/?view=saved&similar_to_read=42",
      "http://bookward.test/?view=saved&similar_to_list=7",
      "http://bookward.test/?view=discover&digest=1&similar_to_read=42",
      "http://bookward.test/?view=discover&digest=1&similar_to_list=7",
      "http://bookward.test/?similar_to_read=42&similar_to_list=7",
      "http://bookward.test/?similar_to_candidate=99&similar_to_list=7",
      "http://bookward.test/?not_similar_to_read=11",
      "http://bookward.test/?similar_to_read=42&not_similar_to_read=42",
    ]) {
      const parsed = readUrlViewState(new URL(raw));
      expect(parsed.similarToRead).toBeNull();
      expect(parsed.similarToCandidate).toBeNull();
      expect(parsed.similarToList).toBeNull();
    }

    // Multi-book positive and contrastive seeds parse, deduplicate, and round-trip cleanly
    const multiParsed = readUrlViewState(
      new URL(
        "http://bookward.test/?similar_to_read=42&similar_to_read=42&similar_to_candidate=99&not_similar_to_candidate=7",
      ),
    );
    expect(multiParsed.similarToRead).toBe(42);
    expect(multiParsed.similarToCandidate).toBe(99);
    expect(multiParsed.similarToReads).toEqual([42]);
    expect(multiParsed.similarToCandidates).toEqual([99]);
    expect(multiParsed.notSimilarToReads).toBeUndefined();
    expect(multiParsed.notSimilarToCandidates).toEqual([7]);

    const multiBuilt = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      similarToReads: [42, 42],
      similarToCandidates: [99],
      notSimilarToReads: [12],
      notSimilarToCandidates: [7],
    });
    expect(multiBuilt.searchParams.getAll("similar_to_read")).toEqual(["42"]);
    expect(multiBuilt.searchParams.getAll("similar_to_candidate")).toEqual(["99"]);
    expect(multiBuilt.searchParams.getAll("not_similar_to_read")).toEqual(["12"]);
    expect(multiBuilt.searchParams.getAll("not_similar_to_candidate")).toEqual(["7"]);

    const recParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      similarToReads: [42],
      similarToCandidates: [99],
      notSimilarToCandidates: [7],
    });
    expect(recParams.getAll("similar_to_read")).toEqual(["42"]);
    expect(recParams.getAll("similar_to_candidate")).toEqual(["99"]);
    expect(recParams.getAll("not_similar_to_candidate")).toEqual(["7"]);

    // Mutually exclusive with semantic search mode
    expect(
      readUrlViewState(
        new URL(
          "http://bookward.test/?q=cozy&search_mode=semantic&similar_to_list=7",
        ),
      ).searchMode,
    ).toBeUndefined();

    const readSimilarUrl = buildViewUrl(
      new URL("http://bookward.test/?view=decisions&filter=read"),
      {
        view: "discover",
        similarToRead: 42,
      },
    );
    expect(readSimilarUrl.pathname + readSimilarUrl.search).toBe(
      "/?similar_to_read=42",
    );

    const candSimilarUrl = buildViewUrl(readSimilarUrl, {
      view: "discover",
      similarToCandidate: 99,
    });
    expect(candSimilarUrl.pathname + candSimilarUrl.search).toBe(
      "/?similar_to_candidate=99",
    );

    const listSimilarUrl = buildViewUrl(candSimilarUrl, {
      view: "discover",
      similarToList: 7,
      searchMode: "semantic",
    });
    expect(listSimilarUrl.pathname + listSimilarUrl.search).toBe(
      "/?similar_to_list=7",
    );

    // Entering Digest mode strips similarity params.
    const digestFromSimilar = buildViewUrl(listSimilarUrl, {
      view: "discover",
      digestMode: true,
    });
    expect(digestFromSimilar.pathname + digestFromSimilar.search).toBe(
      "/?view=discover&digest=1",
    );

    const paramsRead = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      similarToRead: 42,
    });
    expect(paramsRead.get("similar_to_read")).toBe("42");
    expect(paramsRead.get("similar_to_candidate")).toBeNull();
    expect(paramsRead.get("similar_to_list")).toBeNull();

    const paramsCand = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      similarToCandidate: 99,
    });
    expect(paramsCand.get("similar_to_candidate")).toBe("99");
    expect(paramsCand.get("similar_to_read")).toBeNull();
    expect(paramsCand.get("similar_to_list")).toBeNull();

    const paramsList = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      similarToList: 7,
    });
    expect(paramsList.get("similar_to_list")).toBe("7");
    expect(paramsList.get("similar_to_read")).toBeNull();
    expect(paramsList.get("similar_to_candidate")).toBeNull();

    // selectDiscoverSimilar navigates from History to Discover, clears stale filters, and switches anchors.
    let currentUrl = new URL("http://bookward.test/?view=decisions&filter=read");
    let state: UrlViewState = readUrlViewState(currentUrl);
    let resetCalls = 0;
    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => currentUrl,
      pushUrl: (nextUrl) => {
        currentUrl = nextUrl;
      },
      onResetDiscoverFilters: () => {
        resetCalls += 1;
      },
    });

    controller.selectDiscoverSimilar({ entityType: "read", entityId: 42 });
    expect(resetCalls).toBe(1);
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?similar_to_read=42",
    );
    expect(state.view).toBe("discover");
    expect(state.similarToRead).toBe(42);
    expect(state.similarToCandidate).toBeNull();
    expect(state.similarToList).toBeNull();

    controller.selectDiscoverSimilar({ entityType: "candidate", entityId: 99 });
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?similar_to_candidate=99",
    );
    expect(state.similarToRead).toBeNull();
    expect(state.similarToCandidate).toBe(99);
    expect(state.similarToList).toBeNull();

    controller.selectDiscoverSimilar({ entityType: "list", entityId: 7 });
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?similar_to_list=7",
    );
    expect(state.similarToRead).toBeNull();
    expect(state.similarToCandidate).toBeNull();
    expect(state.similarToList).toBe(7);

    controller.selectDiscoverSimilar(null);
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.similarToRead).toBeNull();
    expect(state.similarToCandidate).toBeNull();
    expect(state.similarToList).toBeNull();

    // fetchRecommendationsPage preserves similar_anchor metadata from JSON response.
    const mockFetch = vi.fn(async () =>
      new Response(
        JSON.stringify({
          items: [book(7)],
          has_more: false,
          similar_anchor: {
            entity_type: "read",
            entity_id: 42,
            title: "Piranesi",
            author: "Susanna Clarke",
            cache_status: "cached",
          },
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const page = await fetchRecommendationsPage<TestBook>({
      query: { status: "recommended", limit: 8, offset: 0, similarToRead: 42 },
      fetchFn: mockFetch as unknown as typeof fetch,
    });
    expect(page.items).toHaveLength(1);
    expect(page.similarAnchor).toEqual({
      entity_type: "read",
      entity_id: 42,
      title: "Piranesi",
      author: "Susanna Clarke",
      cache_status: "cached",
    });
  });
});

describe("action state deltas across initial, paginated, and filtered slices", () => {
  type RankedBook = {
    id: number;
    title: string;
    status: string;
    score: number;
    source_id?: number | null;
    source_enabled?: boolean;
  };

  const rankedBook = (
    id: number,
    score: number,
    status = "recommended",
    sourceId: number | null = 1,
  ): RankedBook => ({
    id,
    title: `Book ${id}`,
    status,
    score,
    source_id: sourceId,
    source_enabled: true,
  });

  it("persists sequential triage and out-of-order undo across initial 24-card, paginated, filtered, and detached slices while preserving rank order", () => {
    let slices = {
      serverBooks: Array.from({ length: 24 }, (_, idx) =>
        rankedBook(idx + 1, 100 - idx, "recommended"),
      ),
      serverDecisions: [rankedBook(200, 40, "rejected")],
      digestReviewBooks: [
        rankedBook(3, 98, "recommended"),
        rankedBook(50, 75, "recommended"),
      ],
      additionalDiscoverBooks: [
        rankedBook(25, 74, "recommended"),
        rankedBook(26, 73, "recommended"),
        rankedBook(27, 72, "recommended"),
      ],
      additionalDecisionBooks: [rankedBook(201, 39, "maybe_later")],
      filteredDiscoverBooks: [
        rankedBook(5, 96, "recommended"),
        rankedBook(26, 73, "recommended"),
        rankedBook(88, 61, "recommended"),
      ],
      queriedDecisionBooks: [rankedBook(200, 40, "rejected")],
      detachedBooks: new Map<number, RankedBook>(),
    };

    // 1. Triage card #3 (initial slice + digest), #26 (paginated + filtered), and #88 (filtered-only).
    slices = applyBookStatusDeltas(
      slices,
      [
        { id: 3, status: "saved" },
        { id: 26, status: "rejected" },
        { id: 88, status: "saved" },
      ],
      {
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: true,
      },
    );

    // Filtered-only #88 is retained in detachedBooks so clearing filters keeps it on Shortlist!
    expect(slices.detachedBooks.get(88)?.status).toBe("saved");
    expect(slices.digestReviewBooks.find((b) => b.id === 3)?.status).toBe("saved");
    expect(slices.filteredDiscoverBooks.map((b) => [b.id, b.status])).toEqual([
      [5, "recommended"],
      [26, "rejected"],
      [88, "saved"],
    ]);
    // #26 moved into serverDecisions and queriedDecisionBooks while preserving its slot in additionalDiscoverBooks for Undo!
    expect(slices.serverDecisions[0]).toMatchObject({ id: 26, status: "rejected" });
    expect(slices.queriedDecisionBooks[0]).toMatchObject({ id: 26, status: "rejected" });

    // 2. Sequential pass on #2 and #4 from initial 24-card slice, then undo #26 and #2 out of order.
    slices = applyBookStatusDeltas(slices, [
      { id: 2, status: "maybe_later" },
      { id: 4, status: "rejected" },
    ]);
    slices = applyBookStatusDeltas(slices, [
      { id: 26, status: "recommended" },
      { id: 2, status: "recommended" },
    ]);

    const activeRecommendedIds = [
      ...slices.serverBooks,
      ...slices.additionalDiscoverBooks,
    ]
      .filter((b) => b.status === "recommended")
      .map((b) => b.id);

    // #2 is back between #1 and #5 (since #3 is saved and #4 is rejected), and #26 is back between #25 and #27!
    expect(activeRecommendedIds.slice(0, 5)).toEqual([1, 2, 5, 6, 7]);
    expect(activeRecommendedIds.slice(-3)).toEqual([25, 26, 27]);

    // 3. Mark Read on detached #88 removes it from detachedBooks and sets status="read".
    const afterRead = applyBookStatusDeltas(slices, [{ id: 88, status: "read" }]);
    expect(afterRead.detachedBooks.has(88)).toBe(false);
    expect(afterRead.filteredDiscoverBooks.find((b) => b.id === 88)?.status).toBe(
      "read",
    );
    expect(afterRead.unfilteredDiscoverOffset).toBe(activeRecommendedIds.length);
  });

  it("inserts an undone external History decision into serverBooks in score rank order", () => {
    const slices = {
      serverBooks: [
        rankedBook(1, 95, "recommended"),
        rankedBook(2, 85, "recommended"),
        rankedBook(3, 75, "recommended"),
      ],
      serverDecisions: [rankedBook(99, 88, "rejected")],
      digestReviewBooks: [],
      additionalDiscoverBooks: [],
      additionalDecisionBooks: [],
      filteredDiscoverBooks: [],
      queriedDecisionBooks: [],
      detachedBooks: new Map<number, RankedBook>(),
    };

    const next = applyBookStatusDeltas(slices, [
      { id: 99, status: "recommended" },
    ]);
    expect(next.serverBooks.map((b) => b.id)).toEqual([1, 99, 2, 3]);
  });

  it("patches source_enabled across all slices and detects candidate-owning source disables", () => {
    const slices = {
      serverBooks: [
        rankedBook(1, 95, "recommended", 10),
        rankedBook(2, 90, "recommended", null),
      ],
      serverDecisions: [rankedBook(3, 50, "rejected", 10)],
      digestReviewBooks: [],
      additionalDiscoverBooks: [],
      additionalDecisionBooks: [],
      filteredDiscoverBooks: [],
      queriedDecisionBooks: [],
      detachedBooks: new Map([[4, rankedBook(4, 80, "saved", 10)]]),
    };

    const patched = applySourceEnabledToBookSlices(slices, {
      id: 10,
      enabled: false,
    });
    expect(patched.serverBooks[0].source_enabled).toBe(false);
    expect(patched.serverBooks[1].source_enabled).toBe(true);
    expect(patched.serverDecisions[0].source_enabled).toBe(false);
    expect(patched.detachedBooks.get(4)?.source_enabled).toBe(false);

    // Non-owning source disable does not reload; owning source disable reloads.
    expect(
      shouldReloadForSourceToggle({
        reloadWorkspace: false,
        toggle: { id: 99, enabled: 0, demotedCandidates: 0, affectedRecommended: 0 },
        activeBooks: slices.serverBooks,
      }),
    ).toBe(false);
    expect(
      shouldReloadForSourceToggle({
        reloadWorkspace: false,
        toggle: { id: 10, enabled: 0, demotedCandidates: 0, affectedRecommended: 0 },
        activeBooks: slices.serverBooks,
      }),
    ).toBe(true);
    expect(
      shouldReloadForSourceToggle({
        reloadWorkspace: false,
        toggle: { id: 10, enabled: 1, demotedCandidates: 0, affectedRecommended: 5 },
        activeBooks: slices.serverBooks,
      }),
    ).toBe(false);
  });

  it("prepends new Mark Read entries to workspace history without double-counting existing rows", () => {
    const initial = [
      { id: 1, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-01" },
    ];
    const added = applyReadHistoryDelta({
      history: initial,
      readCount: 10,
      delta: {
        id: 2,
        candidate_id: 42,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-11-28",
      },
    });
    expect(added.readCount).toBe(11);
    expect(added.history.map((h) => h.id)).toEqual([2, 1]);

    const updatedExisting = applyReadHistoryDelta({
      history: added.history,
      readCount: added.readCount,
      delta: {
        id: 2,
        candidate_id: 42,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4,
        read_at: "2026-11-28",
        already_present: true,
      },
    });
    expect(updatedExisting.readCount).toBe(11);
    expect(updatedExisting.history[0].rating).toBe(4);

    const withMetadata = applyReadHistoryDelta({
      history: [
        {
          id: 1,
          title: "Dune",
          author: "Frank Herbert",
          additional_authors: "",
          isbn: null as string | null,
          rating: 5 as number | null,
          read_at: "2026-01-01" as string | null,
        },
      ],
      readCount: 1,
      delta: {
        id: 3,
        candidate_id: 77,
        title: "Good Omens",
        author: "Terry Pratchett",
        additional_authors: "Neil Gaiman",
        isbn: "9780060853983",
        rating: 4.5,
        read_at: "2026-11-29",
        source: "manual",
        created_at: "2026-11-29T10:00:00Z",
      },
    });
    expect(withMetadata.history[0]).toMatchObject({
      id: 3,
      title: "Good Omens",
      author: "Terry Pratchett",
      additional_authors: "Neil Gaiman",
      isbn: "9780060853983",
      rating: 4.5,
      read_at: "2026-11-29",
    });

    const addedWithTags = applyReadHistoryDelta({
      history: [
        {
          id: 1,
          title: "Dune",
          author: "Frank Herbert",
          rating: 5 as number | null,
          read_at: "2026-01-01" as string | null,
          tags: ["sci-fi"],
        },
      ],
      readCount: 1,
      delta: {
        id: 4,
        candidate_id: 88,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-11-30",
        tags: ["book-club", "owned"],
      },
    });
    expect(addedWithTags.history[0].tags).toEqual(["book-club", "owned"]);

    const updatedWithoutTags = applyReadHistoryDelta({
      history: addedWithTags.history,
      readCount: addedWithTags.readCount,
      delta: {
        id: 4,
        candidate_id: 88,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4.5,
        read_at: "2026-11-30",
        already_present: true,
      },
    });
    expect(updatedWithoutTags.history[0].tags).toEqual(["book-club", "owned"]);

    const updatedWithMergedTags = applyReadHistoryDelta({
      history: updatedWithoutTags.history,
      readCount: updatedWithoutTags.readCount,
      delta: {
        id: 4,
        candidate_id: 88,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4.5,
        read_at: "2026-11-30",
        tags: ["book-club", "owned", "reread"],
        already_present: true,
      },
    });
    expect(updatedWithMergedTags.history[0].tags).toEqual([
      "book-club",
      "owned",
      "reread",
    ]);

    const addedWithCountry = applyReadHistoryDelta({
      history: [
        {
          id: 1,
          title: "Dune",
          author: "Frank Herbert",
          rating: 5 as number | null,
          read_at: "2026-01-01" as string | null,
          country: "United States" as string | null,
        },
      ],
      readCount: 1,
      delta: {
        id: 5,
        candidate_id: 99,
        title: "The Memory Police",
        author: "Yoko Ogawa",
        rating: 5,
        read_at: "2026-12-01",
        country: "Japan",
      },
    });
    expect(addedWithCountry.history[0].country).toBe("Japan");

    const updatedWithoutCountry = applyReadHistoryDelta({
      history: addedWithCountry.history,
      readCount: addedWithCountry.readCount,
      delta: {
        id: 5,
        candidate_id: 99,
        title: "The Memory Police",
        author: "Yoko Ogawa",
        rating: 4.5,
        read_at: "2026-12-01",
        already_present: true,
      },
    });
    expect(updatedWithoutCountry.history[0].country).toBe("Japan");

    const updatedWithNullCountry = applyReadHistoryDelta({
      history: addedWithCountry.history,
      readCount: addedWithCountry.readCount,
      delta: {
        id: 5,
        candidate_id: 99,
        title: "The Memory Police",
        author: "Yoko Ogawa",
        rating: 4.5,
        read_at: "2026-12-01",
        country: null,
        already_present: true,
      },
    });
    expect(updatedWithNullCountry.history[0].country).toBe("Japan");

    const updatedWithNewCountry = applyReadHistoryDelta({
      history: addedWithCountry.history,
      readCount: addedWithCountry.readCount,
      delta: {
        id: 5,
        candidate_id: 99,
        title: "The Memory Police",
        author: "Yoko Ogawa",
        rating: 4.5,
        read_at: "2026-12-01",
        country: "United Kingdom",
        already_present: true,
      },
    });
    expect(updatedWithNewCountry.history[0].country).toBe("United Kingdom");
  });

  it("prunes absorbed reads, updates keeper metadata in place, handles missing keepers, and clamps readCount in applyMergedReadHistory", () => {
    const initial = [
      {
        id: 10,
        title: "The Name of the Wind",
        author: "Patrick Rothfuss",
        rating: 4 as number | null,
        read_at: "2026-02-10" as string | null,
        source: "manual",
        created_at: "2026-02-10T12:00:00Z",
      },
      {
        id: 11,
        title: "The Name of the Wind: 10th Anniversary Edition",
        author: "Patrick Rothfuss",
        rating: 5 as number | null,
        read_at: "2026-03-15" as string | null,
        source: "goodreads",
        created_at: "2026-03-15T12:00:00Z",
      },
      {
        id: 20,
        title: "Mistborn: The Final Empire",
        author: "Brandon Sanderson",
        rating: 5 as number | null,
        read_at: "2026-04-01" as string | null,
        source: "manual",
        created_at: "2026-04-01T12:00:00Z",
      },
    ];

    const merged = applyMergedReadHistory({
      history: initial,
      readCount: 12,
      merged: {
        id: 10,
        title: "The Name of the Wind (Updated)",
        author: "Patrick Rothfuss",
        rating: 5,
        read_at: "2026-03-15",
        source: "goodreads",
        created_at: "2026-02-01T00:00:00Z",
      },
      absorbedIds: [11],
    });
    expect(merged.readCount).toBe(11);
    expect(merged.history.map((h) => h.id)).toEqual([20, 10]);
    expect(merged.history[1]).toEqual({
      id: 10,
      title: "The Name of the Wind (Updated)",
      author: "Patrick Rothfuss",
      rating: 5,
      read_at: "2026-03-15",
      source: "goodreads",
      created_at: "2026-02-01T00:00:00Z",
    });

    // Reorders by date when keeper is not the first entry and deduplicates absorbedIds (ignoring keeper id)
    const middleKeeper = applyMergedReadHistory({
      history: initial,
      readCount: 5,
      merged: {
        id: 20,
        title: "Mistborn",
        author: "Brandon Sanderson",
        rating: 4.5,
        read_at: "2026-04-02",
        source: "manual",
        created_at: "2026-04-01T12:00:00Z",
      },
      absorbedIds: [20, 11, 11],
    });
    expect(middleKeeper.readCount).toBe(4);
    expect(middleKeeper.history.map((h) => h.id)).toEqual([20, 10]);
    expect(middleKeeper.history[0].title).toBe("Mistborn");
    expect(middleKeeper.history[0].rating).toBe(4.5);

    // Replaces absorbed rows with the keeper and clamps readCount at zero
    const missingKeeper = applyMergedReadHistory({
      history: initial,
      readCount: 1,
      merged: {
        id: 999,
        title: "Older Keeper Outside Recent Window",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2024-01-01",
        source: "manual",
        created_at: "2024-01-01T00:00:00Z",
      },
      absorbedIds: [10, 11],
    });
    expect(missingKeeper.readCount).toBe(0);
    expect(missingKeeper.history.map((h) => h.id)).toEqual([20, 999]);
  });

  it("restores a recent absorbed row when its keeper is outside the 12-row workspace window", () => {
    const initial = [
      {
        id: 99,
        title: "Recent absorbed read",
        author: "Author",
        rating: 4 as number | null,
        read_at: "2026-12-20" as string | null,
        created_at: "2026-12-20T12:00:00Z",
      },
      ...Array.from({ length: 11 }, (_, index) => {
        const day = String(19 - index).padStart(2, "0");
        return {
          id: index + 1,
          title: `Recent read ${index + 1}`,
          author: "Author",
          rating: null as number | null,
          read_at: `2026-12-${day}` as string | null,
          created_at: `2026-12-${day}T12:00:00Z`,
        };
      }),
    ];

    const merged = applyMergedReadHistory({
      history: initial,
      readCount: 20,
      merged: {
        id: 500,
        title: "Restored keeper",
        author: "Author",
        rating: 5,
        read_at: "2026-12-21",
        created_at: "2024-01-01T12:00:00Z",
      },
      absorbedIds: [99],
    });

    expect(merged.readCount).toBe(19);
    expect(merged.history).toHaveLength(12);
    expect(merged.history.map((item) => item.id)).toEqual([
      500,
      ...Array.from({ length: 11 }, (_, index) => index + 1),
    ]);
  });

  it("reorders the keeper when a merge changes its read date", () => {
    const merged = applyMergedReadHistory({
      history: [
        {
          id: 2,
          title: "Later before merge",
          author: "Author",
          rating: 4 as number | null,
          read_at: "2026-03-01" as string | null,
          created_at: "2026-03-01T12:00:00Z",
        },
        {
          id: 1,
          title: "Keeper",
          author: "Author",
          rating: 3 as number | null,
          read_at: "2026-02-01" as string | null,
          created_at: "2026-02-01T12:00:00Z",
        },
      ],
      readCount: 2,
      merged: {
        id: 1,
        title: "Keeper",
        author: "Author",
        rating: 5,
        read_at: "2026-04-01",
        created_at: "2026-02-01T12:00:00Z",
      },
      absorbedIds: [],
    });

    expect(merged.history.map((item) => item.id)).toEqual([1, 2]);
    expect(merged.history[0].read_at).toBe("2026-04-01");
  });

  it("polls catalog quality only on settings while audit is active and reloads once on completion", () => {
    const activeQuality = normalizeCatalogQuality({
      audit: { status: "running", active: true, remaining: 40, progress: 0.5 },
    });
    const completedQuality = normalizeCatalogQuality({
      audit: { status: "complete", active: false, remaining: 0, progress: 1 },
    });
    const failedQuality = normalizeCatalogQuality({
      audit: { status: "failed", active: false, remaining: 40, last_error: "Timeout" },
    });

    expect(shouldPollCatalogAudit("settings", activeQuality.audit)).toBe(true);
    expect(shouldPollCatalogAudit("discover", activeQuality.audit)).toBe(false);
    expect(shouldPollCatalogAudit("settings", completedQuality.audit)).toBe(false);

    expect(didCatalogAuditComplete(true, activeQuality.audit)).toBe(false);
    expect(didCatalogAuditComplete(true, completedQuality.audit)).toBe(true);
    expect(didCatalogAuditComplete(true, failedQuality.audit)).toBe(false);
    expect(didCatalogAuditComplete(false, completedQuality.audit)).toBe(false);
    expect(failedQuality.audit.can_retry).toBe(true);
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

    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 24,
        seedRunId: "  run-root-1234  ",
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=24&seed_run_id=run-root-1234");

    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 24,
        seedRunId: "short",
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=24");
  });

  it("forwards profileHeaders and AbortSignal, normalizes has_more, and retains recommendation_run_id", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      Response.json(
        {
          items: [
            trackedBook(11, "recommended", "run-discover-001"),
            trackedBook(12, "recommended", ""),
          ],
          has_more: true,
          recommendation_run_id: "run-discover-001",
        },
        {
          headers: { "x-bookward-recommendation-run": "run-discover-001" },
        },
      ),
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
      recommendationRunId: "run-discover-001",
    });

    fetchMock.mockResolvedValueOnce(
      Response.json({
        items: [trackedBook(13, "rejected", "")],
        has_more: "yes",
        recommendation_run_id: "",
      }),
    );
    const nonBooleanHasMore = await fetchRecommendationsPage<TrackedTestBook>({
      query: { status: "rejected", limit: 24, offset: 0 },
      fetchFn: fetchMock,
    });
    expect(nonBooleanHasMore.hasMore).toBe(false);
    expect(nonBooleanHasMore.recommendationRunId).toBe("");

    // Header fallback when body omits recommendation_run_id, and exact-limit terminal page (8 items for limit=8, has_more: false).
    fetchMock.mockResolvedValueOnce(
      Response.json(
        {
          items: Array.from({ length: 8 }, (_, idx) =>
            trackedBook(25 + idx, "recommended", "run-header-only"),
          ),
          has_more: false,
        },
        {
          headers: { "x-bookward-recommendation-run": "run-header-only" },
        },
      ),
    );
    const exactTerminalPage = await fetchRecommendationsPage<TrackedTestBook>({
      query: {
        status: "recommended",
        limit: 8,
        offset: 24,
        seedRunId: "run-discover-001",
      },
      fetchFn: fetchMock,
    });
    expect(exactTerminalPage.items).toHaveLength(8);
    expect(exactTerminalPage.hasMore).toBe(false);
    expect(exactTerminalPage.recommendationRunId).toBe("run-header-only");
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

    const refilled = appendPagedBooks({
      current: [
        trackedBook(25, "rejected", "run-page-1"),
        trackedBook(26, "recommended", "run-page-1"),
      ],
      incoming: [
        trackedBook(25, "recommended", "run-refill"),
        trackedBook(26, "recommended", "run-refill"),
        trackedBook(28, "recommended", "run-refill"),
      ],
      offset: 0,
    });
    expect(refilled.nextOffset).toBe(3);
    expect(refilled.items).toEqual([
      trackedBook(25, "recommended", "run-refill"),
      trackedBook(26, "recommended", "run-page-1"),
      trackedBook(28, "recommended", "run-refill"),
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
        recommendation_run_id: "run-fresh",
      }),
    );
    const secondOutcome = await secondTask;
    expect(secondOutcome).toEqual({
      status: "ready",
      items: [trackedBook(2, "recommended", "run-fresh")],
      hasMore: true,
      recommendationRunId: "run-fresh",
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

    // Offline network TypeError maps to view-specific fallback copy instead of raw "Failed to fetch".
    const offlineOutcome = await runPagedRecommendationsRequest<TrackedTestBook>({
      query: { status: "decisions", limit: 24, offset: 0 },
      fallbackError: "Past decisions could not be loaded.",
      fetchFn: vi
        .fn<typeof fetch>()
        .mockRejectedValueOnce(new TypeError("Failed to fetch")),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
      setError: (next) => {
        errorMessage = next;
      },
    });
    expect(offlineOutcome).toEqual({
      status: "error",
      message: "Past decisions could not be loaded.",
    });
    expect(errorMessage).toBe("Past decisions could not be loaded.");
  });

  it("serializes seed_run_id, reads recommendation headers, and clears recommendation_run_id on non-recommended deltas", async () => {
    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 24,
        seedRunId: "  run-session-42  ",
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=24&seed_run_id=run-session-42");

    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 24,
        offset: 0,
        seedRunId: "short",
      }).toString(),
    ).toBe("status=recommended&limit=24&offset=0");

    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 0,
        seedRunId: "run-session-42",
        search: "dune",
      }).toString(),
    ).toBe(
      "status=recommended&limit=8&offset=0&seed_run_id=run-session-42&search=dune",
    );

    let controller: AbortController | null = null;
    const outcome = await runPagedRecommendationsRequest<TrackedTestBook>({
      query: {
        status: "recommended",
        limit: 8,
        offset: 24,
        seedRunId: "run-session-42",
      },
      fetchFn: vi.fn<typeof fetch>().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            items: [trackedBook(25, "recommended", "run-session-42")],
          }),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-has-more": "false",
              "x-bookward-recommendation-run": "run-session-42",
            },
          },
        ),
      ),
      getController: () => controller,
      setController: (next) => {
        controller = next;
      },
    });
    expect(outcome).toEqual({
      status: "ready",
      items: [trackedBook(25, "recommended", "run-session-42")],
      hasMore: false,
      recommendationRunId: "run-session-42",
    });

    const applied = applyBookStatusDeltas(
      {
        serverBooks: [
          trackedBook(1, "recommended", "run-session-42"),
          trackedBook(2, "recommended", "run-session-42"),
        ],
        serverDecisions: [],
        digestReviewBooks: [trackedBook(1, "recommended", "run-session-42")],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 1, status: "saved" }],
    );
    expect(applied.serverBooks.find((b) => b.id === 1)?.recommendation_run_id).toBe(
      "run-session-42",
    );
    expect(applied.serverBooks.find((b) => b.id === 2)?.recommendation_run_id).toBe(
      "run-session-42",
    );
    expect(applied.unfilteredDiscoverOffset).toBe(1);
  });
});

describe("on-demand reading-history score controller and ID batching", () => {
  type MockReadItem = {
    id: number;
    title: string;
    author: string;
    rating: number | null;
    read_at: string | null;
    source: string;
    created_at: string;
    algorithm_score: number | null;
    algorithm_explanation: string[];
    metadata_confidence: number | null;
  };

  const makeReadItems = (count: number): MockReadItem[] =>
    Array.from({ length: count }, (_, idx) => {
      const id = count - idx;
      return {
        id,
        title: `Book ${String((idx * 37) % count).padStart(4, "0")}`,
        author: `Author ${idx % 19}`,
        rating: (idx % 5) + 1,
        read_at: `2026-01-${String((idx % 28) + 1).padStart(2, "0")}`,
        source: idx % 2 === 0 ? "goodreads_csv" : "manual",
        created_at: `2026-01-${String((idx % 28) + 1).padStart(2, "0")}T00:00:00Z`,
        algorithm_score: null,
        algorithm_explanation: [],
        metadata_confidence: null,
      };
    });

  const makeScorePatch = (
    id: number,
    scoreOffset = 0,
  ): ReadingHistoryScorePatch => ({
    id,
    algorithm_score: Number((((id * 17 + scoreOffset) % 89) + 10).toFixed(1)),
    algorithm_explanation: [`Affinity for ${id}`],
    metadata_confidence: 1,
  });

  it("parses 1..200 positive integer IDs, deduplicating in order and rejecting malformed inputs", () => {
    expect(parseReadingHistoryScoreIds(["12,4,12", "9", "4,21"])).toEqual({
      ok: true,
      ids: [12, 4, 9, 21],
    });
    const maxIds = Array.from({ length: 200 }, (_, idx) => idx + 1).join(",");
    expect(parseReadingHistoryScoreIds([maxIds])).toEqual({
      ok: true,
      ids: Array.from({ length: 200 }, (_, idx) => idx + 1),
    });

    for (const bad of [
      [],
      [""],
      ["0"],
      ["-3"],
      ["01"],
      ["2.5"],
      ["1,,2"],
      ["abc"],
      [Array.from({ length: 201 }, (_, idx) => idx + 1).join(",")],
    ]) {
      expect(parseReadingHistoryScoreIds(bad).ok).toBe(false);
    }
  });

  it("steps down ID batches from 200 to 20 when the server returns HTTP 400", async () => {
    const requestedBatches: number[][] = [];
    const targetIds = Array.from({ length: 45 }, (_, idx) => idx + 1);
    const outcome = await runReadingHistoryScoreIdBatches({
      ids: targetIds,
      fetchBatch: async (ids) => {
        requestedBatches.push([...ids]);
        if (ids.length > 20) {
          return {
            ok: false,
            status: 400,
            message: "Invalid reading history score IDs.",
          };
        }
        return {
          ok: true,
          status: 200,
          scores: ids.map((id) => makeScorePatch(id)),
        };
      },
    });

    expect(outcome.status).toBe("ready");
    if (outcome.status !== "ready") throw new Error("Expected ready");
    expect(outcome.buffered.size).toBe(45);
    expect(requestedBatches.map((batch) => batch.length)).toEqual([
      45, 20, 20, 5,
    ]);
  });

  it("fetches 30 visible IDs on open under recent sort, applies immediately without reordering, and fetches only newly visible IDs on Load more and filter changes", async () => {
    let items = makeReadItems(500);
    let isOpen = true;
    let ready = true;
    let sort: ReadingHistorySort = "recent";
    let visibleCount = 30;
    let query = "";
    let ratingFilter = "all";
    let sourceFilter = "all";
    const requestedBatches: number[][] = [];
    let scoreState: ReadingHistoryScoreControllerState = {
      state: "idle",
      error: "",
      scoredCount: 0,
      bufferedCount: 0,
      attemptedIds: new Set(),
    };

    const getMatching = () =>
      items.filter((item) => {
        if (query && !item.title.toLowerCase().includes(query.toLowerCase())) {
          return false;
        }
        if (ratingFilter !== "all" && String(item.rating) !== ratingFilter) {
          return false;
        }
        if (sourceFilter !== "all" && item.source !== sourceFilter) {
          return false;
        }
        return true;
      });

    const getSorted = () => {
      const scoresPending =
        (sort === "score_high" || sort === "score_low") &&
        scoreState.state === "loading";
      return sortReadingHistory(getMatching(), sort, scoresPending);
    };

    const getVisible = () => getSorted().slice(0, visibleCount);

    const controller = createReadingHistoryScoreController<MockReadItem>({
      getItems: () => items,
      setItems: (next) => {
        items = next;
      },
      getContext: () => ({
        isOpen,
        ready,
        sort,
        visibleItems: getVisible(),
        matchingItems: getMatching(),
      }),
      fetchBatch: async (ids) => {
        requestedBatches.push([...ids]);
        return {
          ok: true,
          status: 200,
          scores: ids.map((id) => makeScorePatch(id)),
        };
      },
      onStateChange: (next) => {
        scoreState = next;
      },
    });

    const initialRecentOrder = getVisible().map((item) => item.id);
    await controller.onHistoryLoaded(items);

    // 1 request for the 30 visible cards only; 470 off-screen cards remain unscored.
    expect(requestedBatches).toHaveLength(1);
    expect(requestedBatches[0]).toHaveLength(30);
    expect(requestedBatches[0]).toEqual(initialRecentOrder);
    expect(scoreState.scoredCount).toBe(30);
    expect(scoreState.bufferedCount).toBe(0);
    expect(getVisible().map((item) => item.id)).toEqual(initialRecentOrder);
    expect(getVisible().every((item) => item.algorithm_score !== null)).toBe(
      true,
    );
    expect(items.filter((item) => item.algorithm_score !== null)).toHaveLength(
      30,
    );

    // Clicking "Load more books" (+30) fetches only the newly revealed 30 IDs.
    visibleCount = 60;
    await controller.sync();
    expect(requestedBatches).toHaveLength(2);
    expect(requestedBatches[1]).toHaveLength(30);
    expect(
      requestedBatches[1].every((id) => !requestedBatches[0].includes(id)),
    ).toBe(true);
    expect(scoreState.scoredCount).toBe(60);

    // Changing rating/source/search filters or switching non-score sorts preserves positions and fetches only unscored visible cards.
    for (const nonScoreSort of [
      "oldest",
      "rating_high",
      "title",
    ] as ReadingHistorySort[]) {
      sort = nonScoreSort;
      visibleCount = 30;
      const orderBefore = getVisible().map((item) => item.id);
      await controller.sync();
      expect(getVisible().map((item) => item.id)).toEqual(orderBefore);
      expect(getVisible().every((item) => item.algorithm_score !== null)).toBe(
        true,
      );
    }

    sourceFilter = "manual";
    ratingFilter = "5";
    query = "Book";
    visibleCount = 30;
    const previouslyScoredIds = new Set(
      items.filter((item) => item.algorithm_score !== null).map((i) => i.id),
    );
    const expectedNewFilteredIds = getVisible()
      .filter((item) => !previouslyScoredIds.has(item.id))
      .map((item) => item.id);
    const batchCountBeforeFilter = requestedBatches.length;
    await controller.sync();
    if (expectedNewFilteredIds.length > 0) {
      expect(requestedBatches.at(-1)).toEqual(expectedNewFilteredIds);
      expect(requestedBatches).toHaveLength(batchCountBeforeFilter + 1);
    }
  });

  it("holds scoresPending across 200-ID batches under score_high/score_low, tracks O(1) progress, and reorders once on completion", async () => {
    let items = makeReadItems(500);
    let sort: ReadingHistorySort = "recent";
    let visibleCount = 30;
    let setItemsCount = 0;
    const requestedBatches: number[][] = [];
    const observedProgress: number[] = [];
    const observedVisibleOrdersDuringScoreSweep: number[][] = [];
    let scoreState: ReadingHistoryScoreControllerState = {
      state: "idle",
      error: "",
      scoredCount: 0,
      bufferedCount: 0,
      attemptedIds: new Set(),
    };

    const getSorted = () => {
      const scoresPending =
        (sort === "score_high" || sort === "score_low") &&
        scoreState.state === "loading";
      return sortReadingHistory(items, sort, scoresPending);
    };

    const controller = createReadingHistoryScoreController<MockReadItem>({
      getItems: () => items,
      setItems: (next) => {
        setItemsCount += 1;
        items = next;
      },
      getContext: () => ({
        isOpen: true,
        ready: true,
        sort,
        visibleItems: getSorted().slice(0, visibleCount),
        matchingItems: items,
      }),
      fetchBatch: async (ids) => {
        requestedBatches.push([...ids]);
        if (sort === "score_high") {
          observedVisibleOrdersDuringScoreSweep.push(
            getSorted()
              .slice(0, visibleCount)
              .map((item) => item.id),
          );
        }
        return {
          ok: true,
          status: 200,
          scores: ids.map((id) => makeScorePatch(id)),
        };
      },
      onStateChange: (next) => {
        scoreState = next;
        observedProgress.push(next.scoredCount);
      },
    });

    // Initial load under "recent" scores the first 30 visible cards.
    await controller.onHistoryLoaded(items);
    expect(requestedBatches.map((b) => b.length)).toEqual([30]);
    expect(scoreState.scoredCount).toBe(30);
    const baselineChronological30 = sortReadingHistory(items, "recent")
      .slice(0, 30)
      .map((item) => item.id);

    // Switch to score_high: 470 unscored items remain -> 200 + 200 + 70 batches.
    setItemsCount = 0;
    observedProgress.length = 0;
    sort = "score_high";
    await controller.sync();

    expect(requestedBatches.map((b) => b.length)).toEqual([30, 200, 200, 70]);
    // Progress increments in O(1) per batch: 30 (loading start) -> 230 -> 430 -> 500 -> 500 (ready).
    expect(observedProgress).toEqual([30, 230, 430, 500, 500]);
    // Buffered scores were committed to `items` in a single pass at completion!
    expect(setItemsCount).toBe(1);
    // During all three in-flight batches, cards remained in stable chronological order despite 30 items already having scores.
    for (const snapshot of observedVisibleOrdersDuringScoreSweep) {
      expect(snapshot).toEqual(baselineChronological30);
    }
    expect(scoreState.state).toBe("ready");

    const topSorted = getSorted();
    expect(topSorted[0].algorithm_score!).toBeGreaterThanOrEqual(
      topSorted[1].algorithm_score!,
    );

    // Switching to score_low when all matching items are already scored requires 0 extra network requests.
    sort = "score_low";
    await controller.sync();
    expect(requestedBatches.map((b) => b.length)).toEqual([30, 200, 200, 70]);
    const lowSorted = getSorted();
    expect(lowSorted[0].algorithm_score!).toBeLessThanOrEqual(
      lowSorted[1].algorithm_score!,
    );
  });

  it("sends zero score requests on rating edit while Reading History is closed, refreshes only visible cards when open, and ignores stale generations", async () => {
    let items = makeReadItems(120);
    let isOpen = true;
    let sort: ReadingHistorySort = "recent";
    let visibleCount = 30;
    let scoreVersion = 0;
    const requestedBatches: number[][] = [];

    let pendingResolve:
      | ((res: { ok: boolean; status: number; scores: ReadingHistoryScorePatch[] }) => void)
      | null = null;
    let holdNextBatch = false;

    const controller = createReadingHistoryScoreController<MockReadItem>({
      getItems: () => items,
      setItems: (next) => {
        items = next;
      },
      getContext: () => {
        const sorted = sortReadingHistory(items, sort, false);
        return {
          isOpen,
          ready: true,
          sort,
          visibleItems: sorted.slice(0, visibleCount),
          matchingItems: items,
        };
      },
      fetchBatch: async (ids) => {
        requestedBatches.push([...ids]);
        const currentVersion = scoreVersion;
        if (holdNextBatch) {
          holdNextBatch = false;
          return await new Promise((resolve) => {
            pendingResolve = resolve;
          });
        }
        return {
          ok: true,
          status: 200,
          scores: ids.map((id) => makeScorePatch(id, currentVersion * 7)),
        };
      },
    });

    // Open Reading History, score 30 visible cards, then load more so 60 are cached.
    await controller.onHistoryLoaded(items);
    visibleCount = 60;
    await controller.sync();
    expect(items.filter((item) => item.algorithm_score !== null)).toHaveLength(
      60,
    );

    // Close Reading History (e.g. navigate to Settings Recent reads) and edit a rating:
    // cached scores clear immediately and ZERO /api/reading-history/scores requests fire.
    isOpen = false;
    visibleCount = 30;
    requestedBatches.length = 0;
    scoreVersion += 1;
    await controller.invalidate();
    expect(requestedBatches).toHaveLength(0);
    expect(items.every((item) => item.algorithm_score === null)).toBe(true);

    // Reopening Reading History fetches only the 30 visible cards.
    isOpen = true;
    await controller.sync();
    expect(requestedBatches).toHaveLength(1);
    expect(requestedBatches[0]).toHaveLength(30);
    expect(items.filter((item) => item.algorithm_score !== null)).toHaveLength(
      30,
    );

    // Editing a rating while Reading History is open clears stale off-screen scores and refreshes only the 30 visible cards.
    const offscreenId = sortReadingHistory(items, sort, false)[80].id;
    items = applyReadingHistoryScores(
      items,
      new Map([[offscreenId, makeScorePatch(offscreenId)]]),
    );
    expect(
      items.find((item) => item.id === offscreenId)?.algorithm_score,
    ).not.toBeNull();
    scoreVersion += 1;
    await controller.invalidate();
    expect(requestedBatches).toHaveLength(2);
    expect(requestedBatches[1]).toHaveLength(30);
    expect(
      items.find((item) => item.id === offscreenId)?.algorithm_score,
    ).toBeNull();
    expect(items.filter((item) => item.algorithm_score !== null)).toHaveLength(
      30,
    );

    // Stale in-flight responses are ignored when invalidate() or reset() bumps generation.
    holdNextBatch = true;
    scoreVersion += 1;
    const staleSync = controller.invalidate();
    expect(pendingResolve).not.toBeNull();
    const resolveStale = pendingResolve!;
    pendingResolve = null;

    // Newer rating edit arrives before stale response resolves.
    scoreVersion += 1;
    const freshPromise = controller.invalidate();
    resolveStale({
      ok: true,
      status: 200,
      scores: items.slice(0, 30).map((item) => ({
        id: item.id,
        algorithm_score: 1.1,
        algorithm_explanation: ["Stale score"],
        metadata_confidence: 1,
      })),
    });
    await staleSync;
    await freshPromise;
    expect(items.some((item) => item.algorithm_score === 1.1)).toBe(false);
  });

  it("preserves partial progress on failed score batches and retries only remaining unscored IDs", async () => {
    let items = makeReadItems(450);
    const sort: ReadingHistorySort = "score_high";
    const requestedBatches: number[][] = [];
    let failSecondBatch = true;
    let scoreState: ReadingHistoryScoreControllerState = {
      state: "idle",
      error: "",
      scoredCount: 0,
      bufferedCount: 0,
      attemptedIds: new Set(),
    };

    const controller = createReadingHistoryScoreController<MockReadItem>({
      getItems: () => items,
      setItems: (next) => {
        items = next;
      },
      getContext: () => ({
        isOpen: true,
        ready: true,
        sort,
        visibleItems: items.slice(0, 30),
        matchingItems: items,
      }),
      fetchBatch: async (ids) => {
        requestedBatches.push([...ids]);
        if (requestedBatches.length === 2 && failSecondBatch) {
          failSecondBatch = false;
          return {
            ok: false,
            status: 502,
            message: "Upstream batch failed.",
          };
        }
        return {
          ok: true,
          status: 200,
          scores: ids.map((id) => makeScorePatch(id)),
        };
      },
      onStateChange: (next) => {
        scoreState = next;
      },
    });

    await controller.onHistoryLoaded(items);
    expect(scoreState.state).toBe("error");
    expect(scoreState.error).toBe("Upstream batch failed.");
    expect(scoreState.scoredCount).toBe(200);
    expect(requestedBatches.map((b) => b.length)).toEqual([200, 200]);

    // Retry scoring resumes from the remaining 250 unscored IDs without re-requesting the first 200.
    await controller.retry();
    expect(scoreState.state).toBe("ready");
    expect(scoreState.scoredCount).toBe(450);
    expect(requestedBatches.map((b) => b.length)).toEqual([200, 200, 200, 50]);
    expect(items.every((item) => item.algorithm_score !== null)).toBe(true);

    // Offline network TypeError in fetchBatch normalizes to fallback copy instead of "Failed to fetch".
    const offlineItems = makeReadItems(5);
    let offlineScoreState: ReadingHistoryScoreControllerState = {
      state: "idle",
      error: "",
      scoredCount: 0,
      bufferedCount: 0,
      attemptedIds: new Set(),
    };
    const offlineController = createReadingHistoryScoreController<MockReadItem>({
      getItems: () => offlineItems,
      setItems: () => {},
      getContext: () => ({
        isOpen: true,
        ready: true,
        sort: "recent",
        visibleItems: offlineItems,
        matchingItems: offlineItems,
      }),
      fetchBatch: async () => {
        throw new TypeError("Failed to fetch");
      },
      onStateChange: (next) => {
        offlineScoreState = next;
      },
    });
    await offlineController.onHistoryLoaded(offlineItems);
    expect(offlineScoreState.state).toBe("error");
    expect(offlineScoreState.error).toBe(
      "Reading history scores could not be loaded.",
    );
  });

  it("reuses one continuation contract across exact-full final pages, mixed pages, zero-exposure pages, and status transitions", async () => {
    // 1. Seed parameter validation
    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 8,
        seedRunId: " run-ssr-seed-001 ",
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=8&seed_run_id=run-ssr-seed-001");
    expect(
      buildRecommendationsSearchParams({
        status: "recommended",
        limit: 8,
        offset: 8,
        seedRunId: "short",
      }).toString(),
    ).toBe("status=recommended&limit=8&offset=8");
    expect(
      buildRecommendationsSearchParams({
        status: "maybe_later",
        limit: 24,
        offset: 0,
        seedRunId: "run-ssr-seed-001",
      }).toString(),
    ).toBe("status=maybe_later&limit=24&offset=0");

    // 2. Exact-full final page (8 items == limit=8 with has_more: false)
    const exactFullFinal = await fetchRecommendationsPage<{
      id: number;
      status: string;
      recommendation_run_id: string;
    }>({
      query: { status: "recommended", limit: 8, offset: 8, seedRunId: "run-ssr-seed-001" },
      fetchFn: async () =>
        new Response(
          JSON.stringify({
            items: Array.from({ length: 8 }, (_, idx) => ({
              id: 20 + idx,
              status: "recommended",
              recommendation_run_id: "run-final-003",
            })),
            has_more: false,
            recommendation_run_id: "run-final-003",
          }),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-has-more": "false",
              "x-bookward-recommendation-run": "run-final-003",
            },
          },
        ),
    });
    expect(exactFullFinal.items).toHaveLength(8);
    expect(exactFullFinal.hasMore).toBe(false);
    expect(exactFullFinal.recommendationRunId).toBe("run-final-003");

    // 2b. Header, raw array, and exact-limit fallback when boolean JSON has_more is omitted
    const headerOnlyFinal = await fetchRecommendationsPage<{
      id: number;
      status: string;
    }>({
      query: { status: "recommended", limit: 4, offset: 0 },
      fetchFn: async () =>
        new Response(
          JSON.stringify({
            items: Array.from({ length: 4 }, (_, idx) => ({
              id: 40 + idx,
              status: "recommended",
            })),
          }),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-has-more": "false",
            },
          },
        ),
    });
    expect(headerOnlyFinal.hasMore).toBe(false);

    const rawArrayNoRunArchive = await fetchRecommendationsPage<{
      id: number;
      status: string;
      recommendation_run_id: string;
    }>({
      query: {
        status: "maybe_later",
        limit: 4,
        offset: 0,
        seedRunId: "run-should-not-forward",
      },
      fetchFn: async (input) => {
        expect(String(input)).toBe(
          "/api/recommendations?status=maybe_later&limit=4&offset=0",
        );
        return new Response(
          JSON.stringify(
            Array.from({ length: 4 }, (_, idx) => ({
              id: 45 + idx,
              status: "maybe_later",
              recommendation_run_id: "run-stale-archive",
            })),
          ),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-recommendation-run": "run-stale-archive",
            },
          },
        );
      },
    });
    expect(rawArrayNoRunArchive.hasMore).toBe(true);
    expect(rawArrayNoRunArchive.recommendationRunId).toBe("");
    expect(
      rawArrayNoRunArchive.items.every(
        (item) => item.recommendation_run_id === "",
      ),
    ).toBe(true);

    const exactLimitFallbackFull = await fetchRecommendationsPage<{
      id: number;
      status: string;
    }>({
      query: { status: "decisions", limit: 4, offset: 0 },
      fetchFn: async () =>
        new Response(
          JSON.stringify({
            items: Array.from({ length: 4 }, (_, idx) => ({
              id: 50 + idx,
              status: "rejected",
            })),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
    });
    expect(exactLimitFallbackFull.hasMore).toBe(true);
    expect(exactLimitFallbackFull.recommendationRunId).toBe("");

    const exactLimitFallbackShort = await fetchRecommendationsPage<{
      id: number;
      status: string;
    }>({
      query: { status: "decisions", limit: 4, offset: 4 },
      fetchFn: async () =>
        new Response(
          JSON.stringify({
            items: Array.from({ length: 3 }, (_, idx) => ({
              id: 60 + idx,
              status: "rejected",
            })),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
    });
    expect(exactLimitFallbackShort.hasMore).toBe(false);

    // 3. Page with no new exposures (saved + imported items with has_more: true)
    const zeroExposurePage = await fetchRecommendationsPage<{
      id: number;
      status: string;
      recommendation_run_id: string;
    }>({
      query: { status: "all", limit: 8, offset: 8, seedRunId: "run-ssr-seed-001" },
      fetchFn: async () =>
        new Response(
          JSON.stringify({
            items: [
              { id: 31, status: "saved", recommendation_run_id: "" },
              { id: 32, status: "imported", recommendation_run_id: "" },
            ],
            has_more: true,
            recommendation_run_id: "run-stale-should-drop",
          }),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-has-more": "true",
              "x-bookward-recommendation-run": "run-stale-should-drop",
            },
          },
        ),
    });
    expect(zeroExposurePage.hasMore).toBe(true);
    expect(zeroExposurePage.recommendationRunId).toBe("");

    // 4. appendPagedBooks advances cursor across mixed and zero-exposure pages without overwriting existing card run IDs
    const afterMixed = appendPagedBooks({
      current: [{ id: 1, status: "recommended", recommendation_run_id: "run-ssr-001" }],
      incoming: [
        { id: 1, status: "recommended", recommendation_run_id: "run-mixed-002" },
        { id: 2, status: "recommended", recommendation_run_id: "run-mixed-002" },
        { id: 3, status: "saved", recommendation_run_id: "" },
      ],
      offset: 8,
    });
    expect(afterMixed.nextOffset).toBe(11);
    expect(afterMixed.items).toEqual([
      { id: 1, status: "recommended", recommendation_run_id: "run-ssr-001" },
      { id: 2, status: "recommended", recommendation_run_id: "run-mixed-002" },
      { id: 3, status: "saved", recommendation_run_id: "" },
    ]);

    const afterZeroExposure = appendPagedBooks({
      current: afterMixed.items,
      incoming: zeroExposurePage.items,
      offset: afterMixed.nextOffset,
    });
    expect(afterZeroExposure.nextOffset).toBe(13);

    // 5. Status transitions clear recommendation_run_id on non-recommended states and only restore from recommended undo snapshots
    const deferredSlice = applyBookStatusDeltas(
      {
        serverBooks: [{ id: 2, status: "recommended", recommendation_run_id: "run-mixed-002", score: 90 }],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 2, status: "maybe_later" }],
    );
    expect(deferredSlice.serverBooks[0].recommendation_run_id).toBe("");

    // Returning from History without a recommended undo snapshot keeps recommendation_run_id="" so later triage cannot blame an old slate
    const restoredFromHistory = applyBookStatusDeltas(
      {
        serverBooks: deferredSlice.serverBooks,
        serverDecisions: deferredSlice.serverDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 2, status: "recommended" }],
    );
    expect(restoredFromHistory.serverBooks[0].recommendation_run_id).toBe("");

    // Undoing a triage action with a recommended snapshot restores its original run_id
    const undoneToDiscover = applyBookStatusDeltas(
      {
        serverBooks: deferredSlice.serverBooks,
        serverDecisions: deferredSlice.serverDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 2, status: "recommended" }],
      {
        fallbackSnapshots: new Map([
          [2, { id: 2, status: "recommended", recommendation_run_id: "run-mixed-002", score: 90 }],
        ]),
      },
    );
    expect(undoneToDiscover.serverBooks[0].recommendation_run_id).toBe("run-mixed-002");
  });
});

describe("scoped overview hydration, shortlist delta counts, and active-view reload URLs", () => {
  it("normalizes hydration flags and resolves needed hydration targets per active view and filter", () => {
    expect(normalizeHydratedSlices(undefined)).toEqual({
      discover: true,
      saved: true,
      decisions: true,
      history: true,
    });
    const unhydrated = normalizeHydratedSlices({
      discover: false,
      saved: false,
      decisions: false,
      history: false,
    });
    expect(
      resolveNeededHydrationTarget({
        activeView: "discover",
        decisionFilter: "all",
        hydrated: unhydrated,
      }),
    ).toBe("discover");
    expect(
      resolveNeededHydrationTarget({
        activeView: "saved",
        decisionFilter: "all",
        hydrated: unhydrated,
      }),
    ).toBe("saved");
    expect(
      resolveNeededHydrationTarget({
        activeView: "decisions",
        decisionFilter: "all",
        hydrated: unhydrated,
      }),
    ).toBe("decisions");
    expect(
      resolveNeededHydrationTarget({
        activeView: "decisions",
        decisionFilter: "read",
        hydrated: unhydrated,
      }),
    ).toBeNull();
    expect(
      resolveNeededHydrationTarget({
        activeView: "settings",
        decisionFilter: "all",
        hydrated: unhydrated,
      }),
    ).toBe("settings");
    expect(
      resolveNeededHydrationTarget({
        activeView: "sources",
        decisionFilter: "all",
        hydrated: unhydrated,
      }),
    ).toBeNull();
    expect(
      resolveNeededHydrationTarget({
        activeView: "discover",
        decisionFilter: "all",
        hydrated: unhydrated,
        restoreFenced: true,
      }),
    ).toBeNull();
  });

  it("keeps shortlistTotalCount exact across optimistic and committed triage deltas before and after Shortlist hydration", () => {
    const split = splitOverviewBooks([
      book(1, "recommended"),
      book(2, "saved"),
      book(3, "imported"),
    ]);
    expect(split.discoverBooks.map((b) => b.id)).toEqual([1]);
    expect(split.shortlistBooks.map((b) => b.id)).toEqual([2, 3]);

    // Initial load on History (?view=decisions): 4 items shortlisted on server, Shortlist unhydrated.
    let discoverSlice: TestBook[] = [];
    let shortlistSlice: TestBook[] = [];
    let decisionSlice: TestBook[] = [
      book(10, "rejected"),
      book(11, "maybe_later"),
    ];
    let detached = new Map<number, TestBook>();
    const serverShortlistCount = 4;
    const baselineShortlistIds = collectShortlistBookIds([
      shortlistSlice,
      discoverSlice,
      decisionSlice,
    ]);
    expect(baselineShortlistIds.size).toBe(0);

    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount,
        baselineShortlistIds,
        effectiveBooks: decisionSlice,
      }),
    ).toBe(4);

    // Optimistic save of rejected book 10 from History -> badge becomes 5 immediately.
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount,
        baselineShortlistIds,
        effectiveBooks: [book(10, "saved"), book(11, "maybe_later")],
      }),
    ).toBe(5);

    // Committed save delta stores book 10 in serverShortlistBooks without double-counting.
    const afterSave = applyBookStatusDeltas(
      {
        serverBooks: discoverSlice,
        serverShortlistBooks: shortlistSlice,
        serverDecisions: decisionSlice,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: detached,
      },
      [{ id: 10, status: "saved" }],
    );
    discoverSlice = afterSave.serverBooks;
    shortlistSlice = afterSave.serverShortlistBooks;
    decisionSlice = afterSave.serverDecisions;
    detached = afterSave.detachedBooks;

    expect(shortlistSlice.map((b) => b.id)).toEqual([10]);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount,
        baselineShortlistIds,
        effectiveBooks: [...shortlistSlice, ...decisionSlice],
      }),
    ).toBe(5);

    // Undo restores book 10 back to rejected -> badge returns to 4.
    const afterUndo = applyBookStatusDeltas(
      {
        serverBooks: discoverSlice,
        serverShortlistBooks: shortlistSlice,
        serverDecisions: decisionSlice,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: detached,
      },
      [{ id: 10, status: "rejected" }],
    );
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount,
        baselineShortlistIds,
        effectiveBooks: [
          ...afterUndo.serverShortlistBooks,
          ...afterUndo.serverDecisions,
        ],
      }),
    ).toBe(4);

    // Once Shortlist hydrates with all 4 saved/imported books, count uses hydrated books directly.
    const hydratedBooks = [
      book(20, "saved"),
      book(21, "imported"),
      book(22, "saved"),
      book(23, "saved"),
    ];
    expect(
      computeShortlistTotalCount({
        hydratedSaved: true,
        serverShortlistCount: 4,
        baselineShortlistIds: collectShortlistBookIds([hydratedBooks]),
        effectiveBooks: hydratedBooks,
      }),
    ).toBe(4);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: true,
        serverShortlistCount: 4,
        baselineShortlistIds: collectShortlistBookIds([hydratedBooks]),
        effectiveBooks: [
          book(20, "read"),
          book(21, "imported"),
          book(22, "saved"),
          book(23, "saved"),
        ],
      }),
    ).toBe(3);
  });

  it("builds active-view reload URLs and navigates when shallow URL diverges from routed page.url", () => {
    const targetSettings = buildActiveWorkspaceReloadUrl({
      baseUrl: new URL("http://bookward.test/?view=settings"),
      activeView: "settings",
      decisionFilter: "all",
      decisionFilterHint: undefined,
      digestMode: false,
    } as never);
    expect(targetSettings.href).toBe("http://bookward.test/?view=settings");
    expect(
      shouldNavigateForWorkspaceReload({
        routedUrl: new URL("http://bookward.test/"),
        shallowUrl: new URL("http://bookward.test/?view=settings"),
        targetUrl: targetSettings,
      }),
    ).toBe(true);
    expect(
      shouldNavigateForWorkspaceReload({
        routedUrl: new URL("http://bookward.test/?view=settings"),
        shallowUrl: null,
        targetUrl: targetSettings,
      }),
    ).toBe(false);
  });

  it("refills drained slices only when committed items are zero, hasMore is true, loading is idle, and no load error exists", () => {
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        visibleCount: 0,
        hasMore: true,
        loading: false,
      }),
    ).toBe(true);

    // Non-zero committed items (e.g., optimistic override hid last card before server action committed) blocks refill.
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 1,
        visibleCount: 0,
        hasMore: true,
        loading: false,
      }),
    ).toBe(false);

    // Non-zero visible items (e.g., optimistic undo restored a card) or uncommitted overrides block refill.
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        visibleCount: 1,
        hasMore: true,
        loading: false,
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        visibleCount: 0,
        hasMore: true,
        loading: false,
        hasUncommittedOverrides: true,
      }),
    ).toBe(false);

    // Exhausted server pagination, active/pending loading, unhydrated slices, and non-empty load errors block refill.
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: false,
        loading: false,
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: true,
        loading: true,
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: true,
        loading: false,
        pending: true,
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: true,
        loading: false,
        hydrated: false,
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: true,
        loading: false,
        loadError: "Recommendations could not be loaded.",
      }),
    ).toBe(false);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: 0,
        hasMore: true,
        loading: false,
        loadError: "   ",
      }),
    ).toBe(true);

    // Draining Discover and History slices via applyBookStatusDeltas recomputes post-triage offsets to 0 before refill.
    const initialSlices = {
      serverBooks: [book(1, "recommended"), book(2, "recommended")],
      serverShortlistBooks: [] as TestBook[],
      serverDecisions: [book(10, "maybe_later")],
      digestReviewBooks: [] as TestBook[],
      additionalDiscoverBooks: [] as TestBook[],
      additionalDecisionBooks: [] as TestBook[],
      filteredDiscoverBooks: [book(2, "recommended")],
      queriedDecisionBooks: [book(10, "maybe_later")],
      detachedBooks: new Map<number, TestBook>(),
    };

    const afterFirstDiscoverTriage = applyBookStatusDeltas(
      initialSlices,
      [{ id: 1, status: "saved" }],
      { queriedDecisionApiStatus: "waiting", hasLoadedQueriedDecisions: true },
    );
    expect(afterFirstDiscoverTriage.unfilteredDiscoverOffset).toBe(1);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: afterFirstDiscoverTriage.unfilteredDiscoverOffset,
        hasMore: true,
        loading: false,
      }),
    ).toBe(false);

    const afterDrainingDiscover = applyBookStatusDeltas(
      afterFirstDiscoverTriage,
      [{ id: 2, status: "rejected" }],
      { queriedDecisionApiStatus: "waiting", hasLoadedQueriedDecisions: true },
    );
    expect(afterDrainingDiscover.unfilteredDiscoverOffset).toBe(0);
    expect(afterDrainingDiscover.filteredDiscoverOffset).toBe(0);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: afterDrainingDiscover.unfilteredDiscoverOffset,
        hasMore: true,
        loading: false,
      }),
    ).toBe(true);

    const afterDrainingMaybeLater = applyBookStatusDeltas(
      afterDrainingDiscover,
      [{ id: 10, status: "recommended" }],
      { queriedDecisionApiStatus: "waiting", hasLoadedQueriedDecisions: true },
    );
    expect(afterDrainingMaybeLater.queriedDecisionOffset).toBe(0);
    expect(
      shouldRefillDrainedSlice({
        loadedCount: afterDrainingMaybeLater.queriedDecisionOffset,
        hasMore: true,
        loading: false,
      }),
    ).toBe(true);
  });
});

it("clears cached reading history scores after embedding actions and preserves existing reset rules", () => {
  expect(shouldResetReadingHistoryAfterAction("embeddings", false)).toBe(true);
  expect(shouldResetReadingHistoryAfterAction("rebuild-embeddings", false)).toBe(true);
  expect(shouldResetReadingHistoryAfterAction("read-42", false)).toBe(true);
  expect(shouldResetReadingHistoryAfterAction("shortlist-read-7", false)).toBe(true);
  expect(shouldResetReadingHistoryAfterAction("goodreads-rss", true)).toBe(true);
  expect(shouldResetReadingHistoryAfterAction("goodreads-rss", false)).toBe(false);
  expect(shouldResetReadingHistoryAfterAction("save-42", true)).toBe(false);
});

it("patches candidate eligibility and source attribution across all loaded book slices while preserving unchanged books", () => {
  type EligibleBook = TestBook & {
    source_id?: number | null;
    source_name?: string | null;
    source_enabled?: boolean;
    source_filter_eligible?: boolean;
    quality_status?: string | null;
    explanation?: string[];
    reason?: string;
  };
  const untouched: EligibleBook = {
    ...book(1, "recommended"),
    source_id: 10,
    source_name: "Primary Feed",
    source_enabled: true,
    source_filter_eligible: true,
    quality_status: "accepted",
    explanation: ["From Primary Feed"],
    reason: "From Primary Feed",
  };
  const strasseBook: EligibleBook = {
    ...book(2, "rejected"),
    source_id: 11,
    source_name: "Berliner Literatur",
    source_enabled: true,
    source_filter_eligible: true,
    quality_status: "accepted",
    explanation: ["From Berliner Literatur", "Matches your reading taste"],
    reason: "From Berliner Literatur · Matches your reading taste",
  };
  const sharedShortlist: EligibleBook = {
    ...book(3, "saved"),
    source_id: 11,
    source_name: "Berliner Literatur",
    source_enabled: false,
    source_filter_eligible: false,
    quality_status: "accepted",
    explanation: ["From Berliner Literatur"],
    reason: "From Berliner Literatur",
  };

  const patched = applyCandidateEligibilityToBookSlices(
    {
      serverBooks: [untouched],
      serverShortlistBooks: [sharedShortlist],
      serverDecisions: [strasseBook],
      digestReviewBooks: [],
      additionalDiscoverBooks: [],
      additionalDecisionBooks: [strasseBook],
      filteredDiscoverBooks: [untouched],
      queriedDecisionBooks: [strasseBook],
      detachedBooks: new Map([[3, sharedShortlist]]),
    },
    [
      {
        id: 2,
        source_filter_eligible: false,
      },
      {
        id: 3,
        source_id: 12,
        source_name: "Zweite Quelle",
        source_enabled: true,
        source_filter_eligible: true,
        explanation: ["From Zweite Quelle"],
      },
    ],
  );

  expect(patched.serverBooks[0]).toBe(untouched);
  expect(patched.filteredDiscoverBooks[0]).toBe(untouched);
  expect(patched.serverDecisions[0].source_filter_eligible).toBe(false);
  expect(patched.additionalDecisionBooks[0].source_filter_eligible).toBe(false);
  expect(patched.queriedDecisionBooks[0].source_filter_eligible).toBe(false);
  expect(patched.serverShortlistBooks[0]).toMatchObject({
    id: 3,
    source_id: 12,
    source_name: "Zweite Quelle",
    source_enabled: true,
    source_filter_eligible: true,
    explanation: ["From Zweite Quelle"],
    reason: "From Zweite Quelle",
  });
  expect(patched.detachedBooks.get(3)).toMatchObject({
    source_id: 12,
    source_name: "Zweite Quelle",
    source_enabled: true,
    source_filter_eligible: true,
    reason: "From Zweite Quelle",
  });
});

describe("per-slice Undo recommendation_run_id restoration and cross-filter isolation", () => {
  type RunScopedBook = TestBook & {
    score: number;
    genres: string[];
    recommendation_run_id?: string;
  };

  const scopedBook = (
    id: number,
    status: string,
    score: number,
    genres: string[],
    runId = "",
  ): RunScopedBook => ({
    id,
    title: `Book ${id}`,
    status,
    score,
    genres,
    recommendation_run_id: status === "recommended" ? runId : "",
  });

  it("restores distinct unfiltered, filtered, and digest run IDs per slice and clears run IDs on non-recommended transitions", () => {
    const sliceRunIds = new Map([
      [
        10,
        {
          unfilteredRunId: "run-unfiltered-10",
          filteredRunId: "run-filtered-scifi",
          filteredKey: "::science fiction",
          digestRunId: "run-digest-w49",
        },
      ],
    ]);

    const restored = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [scopedBook(10, "rejected", 94, ["Science Fiction"])],
        serverShortlistBooks: [],
        serverDecisions: [scopedBook(10, "rejected", 94, ["Science Fiction"])],
        digestReviewBooks: [scopedBook(10, "rejected", 94, ["Science Fiction"])],
        additionalDiscoverBooks: [
          scopedBook(10, "rejected", 94, ["Science Fiction"]),
        ],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [
          scopedBook(10, "rejected", 94, ["Science Fiction"]),
        ],
        queriedDecisionBooks: [],
        detachedBooks: new Map([
          [10, scopedBook(10, "rejected", 94, ["Science Fiction"])],
        ]),
      },
      [{ id: 10, status: "recommended" }],
      {
        sliceRunIds,
        activeFilteredKey: "::science fiction",
        hasLoadedActiveFilter: true,
        activeFilterMatcher: (item) => item.genres.includes("Science Fiction"),
      },
    );

    expect(restored.serverBooks[0].recommendation_run_id).toBe(
      "run-unfiltered-10",
    );
    expect(restored.additionalDiscoverBooks[0].recommendation_run_id).toBe(
      "run-unfiltered-10",
    );
    expect(restored.filteredDiscoverBooks[0].recommendation_run_id).toBe(
      "run-filtered-scifi",
    );
    expect(restored.digestReviewBooks[0].recommendation_run_id).toBe(
      "run-digest-w49",
    );
    expect(restored.detachedBooks.get(10)?.recommendation_run_id).toBe("");

    const resaved = applyBookStatusDeltas<RunScopedBook>(
      restored,
      [{ id: 10, status: "saved" }],
      {
        sliceRunIds,
        activeFilteredKey: "::science fiction",
        hasLoadedActiveFilter: true,
      },
    );
    expect(resaved.serverBooks[0].recommendation_run_id).toBe("run-unfiltered-10");
    expect(resaved.filteredDiscoverBooks[0]).toMatchObject({
      id: 10,
      status: "saved",
      recommendation_run_id: "run-filtered-scifi",
    });
    expect(resaved.filteredDiscoverOffset).toBe(0);
    expect(resaved.digestReviewBooks[0].recommendation_run_id).toBe("run-digest-w49");
    expect(resaved.serverShortlistBooks[0].recommendation_run_id).toBe("run-unfiltered-10");
  });

  it("isolates run IDs and active-filter membership when Undoing after switching filters", () => {
    // 1. Triaged in Filter A (Science Fiction) -> switched to Unfiltered Discover -> Undo
    const filterAToUnfilteredRunIds = new Map([
      [
        21,
        {
          unfilteredRunId: "run-unfiltered-seed",
          filteredRunId: "run-filter-scifi",
          filteredKey: "::science fiction",
        },
      ],
      [
        22,
        {
          // Filtered-only card that had not been exposed in the unfiltered slice
          filteredRunId: "run-filter-scifi",
          filteredKey: "::science fiction",
        },
      ],
    ]);

    const undoneInUnfiltered = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [scopedBook(21, "saved", 93, ["Science Fiction", "Fantasy"])],
        serverShortlistBooks: [
          scopedBook(21, "saved", 93, ["Science Fiction", "Fantasy"]),
          scopedBook(22, "saved", 91, ["Science Fiction"]),
        ],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        { id: 21, status: "recommended" },
        { id: 22, status: "recommended" },
      ],
      {
        sliceRunIds: filterAToUnfilteredRunIds,
        activeFilteredKey: "::",
        hasLoadedActiveFilter: false,
      },
    );

    expect(
      undoneInUnfiltered.serverBooks.find((b) => b.id === 21)
        ?.recommendation_run_id,
    ).toBe("run-unfiltered-seed");
    expect(
      undoneInUnfiltered.serverBooks.find((b) => b.id === 22)
        ?.recommendation_run_id,
    ).toBe("");
    expect(undoneInUnfiltered.filteredDiscoverBooks).toEqual([]);

    // 2. Triaged in Filter A (Science Fiction) -> switched to Filter B (Fantasy) -> Undo
    const fantasyAnchor = scopedBook(
      30,
      "recommended",
      92,
      ["Fantasy"],
      "run-filter-fantasy",
    );
    const undoneInFilterB = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [
          scopedBook(21, "rejected", 95, ["Science Fiction", "Fantasy"]),
          scopedBook(22, "rejected", 94, ["Science Fiction"]),
        ],
        serverShortlistBooks: [],
        serverDecisions: [
          scopedBook(21, "rejected", 95, ["Science Fiction", "Fantasy"]),
          scopedBook(22, "rejected", 94, ["Science Fiction"]),
        ],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [fantasyAnchor],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        { id: 21, status: "recommended" },
        { id: 22, status: "recommended" },
      ],
      {
        sliceRunIds: filterAToUnfilteredRunIds,
        activeFilteredKey: "::fantasy",
        hasLoadedActiveFilter: true,
        activeFilterMatcher: (item) => item.genres.includes("Fantasy"),
      },
    );

    // Book 21 matches Fantasy and inserts in score order above Book 30 without leaking Filter A's run ID;
    // Book 22 (Science Fiction only) stays out of Filter B.
    expect(undoneInFilterB.filteredDiscoverBooks.map((b) => b.id)).toEqual([
      21,
      30,
    ]);
    expect(undoneInFilterB.filteredDiscoverBooks[0].recommendation_run_id).toBe(
      "",
    );
    expect(undoneInFilterB.filteredDiscoverBooks[1].recommendation_run_id).toBe(
      "run-filter-fantasy",
    );
    expect(
      undoneInFilterB.serverBooks.find((b) => b.id === 21)
        ?.recommendation_run_id,
    ).toBe("run-unfiltered-seed");
    expect(
      undoneInFilterB.serverBooks.find((b) => b.id === 22)
        ?.recommendation_run_id,
    ).toBe("");

    // 3. Triaged in Unfiltered -> switched to Filter A (Science Fiction) -> Undo
    const unfilteredToFilterARunIds = new Map([
      [
        40,
        {
          unfilteredRunId: "run-unfiltered-40",
        },
      ],
    ]);
    const scifiAnchor = scopedBook(
      41,
      "recommended",
      90,
      ["Science Fiction"],
      "run-filter-scifi-2",
    );
    const undoneInFilterA = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [scopedBook(40, "maybe_later", 96, ["Science Fiction"])],
        serverShortlistBooks: [],
        serverDecisions: [
          scopedBook(40, "maybe_later", 96, ["Science Fiction"]),
        ],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [scifiAnchor],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 40, status: "recommended" }],
      {
        sliceRunIds: unfilteredToFilterARunIds,
        activeFilteredKey: "::science fiction",
        hasLoadedActiveFilter: true,
        activeFilterMatcher: (item) => item.genres.includes("Science Fiction"),
      },
    );

    expect(undoneInFilterA.serverBooks[0].recommendation_run_id).toBe(
      "run-unfiltered-40",
    );
    expect(undoneInFilterA.filteredDiscoverBooks.map((b) => b.id)).toEqual([
      40,
      41,
    ]);
    expect(undoneInFilterA.filteredDiscoverBooks[0].recommendation_run_id).toBe(
      "",
    );
    expect(undoneInFilterA.filteredDiscoverBooks[1].recommendation_run_id).toBe(
      "run-filter-scifi-2",
    );
  });

  it("filters queriedDecisionBooks insertions and queriedDecisionOffset counts by active search and genre predicates", () => {
    const scifiQueried = Array.from({ length: 24 }, (_, idx) =>
      scopedBook(600 + idx + 1, "rejected", 80 - idx, ["Science Fiction"]),
    );
    const romanceSaved = scopedBook(701, "saved", 91, ["Romance"]);
    const scifiSaved = scopedBook(702, "saved", 92, ["Science Fiction"]);
    const scifiMaybeLater = scopedBook(703, "maybe_later", 88, ["Science Fiction"]);

    // Undoing a Romance shortlist action back to rejected while Past Decisions is filtered to Science Fiction + Passed
    const afterNonMatchingUndo = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [],
        serverShortlistBooks: [romanceSaved, scifiSaved],
        serverDecisions: [...scifiQueried],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [...scifiQueried],
        detachedBooks: new Map(),
      },
      [
        { id: 701, status: "rejected" },
        { id: 703, status: "maybe_later" },
      ],
      {
        fallbackSnapshots: new Map([[703, scifiMaybeLater]]),
        queriedDecisionApiStatus: "rejected",
        hasLoadedQueriedDecisions: true,
        queriedDecisionMatcher: (item) => item.genres.includes("Science Fiction"),
      },
    );

    expect(
      afterNonMatchingUndo.serverDecisions.some((item) => item.id === 701),
    ).toBe(true);
    expect(
      afterNonMatchingUndo.queriedDecisionBooks.some((item) => item.id === 701),
    ).toBe(false);
    expect(
      afterNonMatchingUndo.queriedDecisionBooks.some((item) => item.id === 703),
    ).toBe(false);
    expect(afterNonMatchingUndo.queriedDecisionOffset).toBe(24);

    // Undoing a matching Science Fiction book into rejected inserts it and increments queriedDecisionOffset
    const afterMatchingUndo = applyBookStatusDeltas<RunScopedBook>(
      {
        serverBooks: [],
        serverShortlistBooks: afterNonMatchingUndo.serverShortlistBooks ?? [],
        serverDecisions: afterNonMatchingUndo.serverDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: afterNonMatchingUndo.queriedDecisionBooks,
        detachedBooks: afterNonMatchingUndo.detachedBooks,
      },
      [{ id: 702, status: "rejected" }],
      {
        queriedDecisionApiStatus: "rejected",
        hasLoadedQueriedDecisions: true,
        queriedDecisionMatcher: (item) => item.genres.includes("Science Fiction"),
      },
    );

    expect(afterMatchingUndo.queriedDecisionBooks[0]?.id).toBe(702);
    expect(afterMatchingUndo.queriedDecisionOffset).toBe(25);
  });
});

describe("isOneTimeSourceCompleted", () => {
  it("classifies one-time source completion with deferred:* always incomplete", () => {
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:2",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:0",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:1",
      }),
    ).toBe(false);

    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "ok:5",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "empty:0",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "filtered:0",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "unverified:0",
      }),
    ).toBe(true);

    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "error:Timeout",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: null,
        last_status: null,
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: null,
        last_status: "filtered:0",
      }),
    ).toBe(false);
  });

  it("reconciles unknown DORMANT_CHECK_STATUS candidate shortlist deltas via fallbackSnapshots without polluting Discover", () => {
    const dormantBook: TestBook = book(909, "checked");
    const fallbackSnapshots = new Map<number, TestBook>([[909, dormantBook]]);
    const baselineShortlistIds = new Set<number>();

    // Unhydrated Shortlist with 11 existing server items; newly checked book 909 is absent from all slices.
    const afterShortlist = applyBookStatusDeltas(
      {
        serverBooks: [book(1, "recommended")],
        serverShortlistBooks: [],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 909, status: "saved" }],
      { fallbackSnapshots },
    );

    expect(afterShortlist.serverShortlistBooks.map((b) => [b.id, b.status])).toEqual([
      [909, "saved"],
    ]);
    expect(afterShortlist.serverBooks.map((b) => b.id)).toEqual([1]);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount: 11,
        baselineShortlistIds,
        effectiveBooks: [
          ...afterShortlist.serverBooks,
          ...afterShortlist.serverShortlistBooks,
        ],
      }),
    ).toBe(12);

    // Removing or undoing back to dormant "checked" removes it from shortlist count and never inserts into Discover.
    const afterUndo = applyBookStatusDeltas(
      {
        serverBooks: afterShortlist.serverBooks,
        serverShortlistBooks: afterShortlist.serverShortlistBooks,
        serverDecisions: afterShortlist.serverDecisions,
        digestReviewBooks: afterShortlist.digestReviewBooks,
        additionalDiscoverBooks: afterShortlist.additionalDiscoverBooks,
        additionalDecisionBooks: afterShortlist.additionalDecisionBooks,
        filteredDiscoverBooks: afterShortlist.filteredDiscoverBooks,
        queriedDecisionBooks: afterShortlist.queriedDecisionBooks,
        detachedBooks: afterShortlist.detachedBooks,
      },
      [{ id: 909, status: "checked" }],
    );

    expect(afterUndo.serverShortlistBooks.map((b) => [b.id, b.status])).toEqual([
      [909, "checked"],
    ]);
    expect(afterUndo.serverBooks.map((b) => b.id)).toEqual([1]);
    expect(afterUndo.detachedBooks.has(909)).toBe(false);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount: 11,
        baselineShortlistIds,
        effectiveBooks: [
          ...afterUndo.serverBooks,
          ...afterUndo.serverShortlistBooks,
        ],
      }),
    ).toBe(11);
  });
});

describe("preserve active undo caches across refreshes", () => {
  type TestBook = { id: number; status: string; title: string; score: number };

  it("retains active-banner detached books across Discover refresh and keeps unhydrated Shortlist count accurate on undo", () => {
    const shortlistedBook: TestBook = {
      id: 10,
      status: "saved",
      title: "The Dispossessed",
      score: 94,
    };
    const refreshedDiscover: TestBook[] = [
      { id: 11, status: "recommended", title: "Left Hand of Darkness", score: 91 },
    ];

    const retainedDetached = retainActiveUndoDetachedBooks({
      activeUndoBookIds: new Set([10]),
      previousBooks: [[shortlistedBook]],
      refreshedBooks: [refreshedDiscover],
      hydratedSaved: false,
      hydratedDecisions: false,
    });
    expect(retainedDetached.get(10)).toEqual(shortlistedBook);

    const baselineShortlistIds = collectShortlistBookIds([
      [],
      refreshedDiscover,
      [],
      [],
      [...retainedDetached.values()],
    ]);
    expect([...baselineShortlistIds]).toEqual([10]);

    // Before undo: serverShortlistCount=6 includes book 10; effectiveBooks includes book 10 via detachedBooks.
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount: 6,
        baselineShortlistIds,
        effectiveBooks: [...refreshedDiscover, ...retainedDetached.values()],
      }),
    ).toBe(6);

    // After undo: book 10 returns to Discover as recommended and Shortlist count drops to 5.
    const afterUndo = applyBookStatusDeltas(
      {
        serverBooks: refreshedDiscover,
        serverShortlistBooks: [],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: retainedDetached,
      },
      [{ id: 10, status: "recommended" }],
    );

    expect(afterUndo.unknownBookIds).toEqual([]);
    expect(afterUndo.serverBooks.map((book) => book.id)).toEqual([10, 11]);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount: 6,
        baselineShortlistIds,
        effectiveBooks: [
          ...afterUndo.serverBooks,
          ...afterUndo.detachedBooks.values(),
        ],
      }),
    ).toBe(5);
  });

  it("restores undone books across Shortlist and Past Decisions refreshes and prefers fresh slice records", () => {
    // Shortlist refresh after removing book 20 from shortlist (status -> recommended)
    const removedFromShortlist: TestBook = {
      id: 20,
      status: "recommended",
      title: "Piranesi",
      score: 90,
    };
    const refreshedShortlist: TestBook[] = [
      { id: 21, status: "saved", title: "Jonathan Strange", score: 88 },
    ];
    const retainedOnShortlist = retainActiveUndoDetachedBooks({
      activeUndoBookIds: new Set([20]),
      previousBooks: [[removedFromShortlist]],
      refreshedBooks: [refreshedShortlist],
      hydratedSaved: true,
      hydratedDecisions: false,
    });
    expect(retainedOnShortlist.get(20)).toEqual(removedFromShortlist);

    const restoredToShortlist = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: refreshedShortlist,
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: retainedOnShortlist,
      },
      [{ id: 20, status: "saved" }],
    );
    expect(restoredToShortlist.unknownBookIds).toEqual([]);
    expect(
      restoredToShortlist.serverShortlistBooks.map((book) => book.id),
    ).toEqual([20, 21]);
    expect(restoredToShortlist.detachedBooks.has(20)).toBe(false);

    // Past Decisions refresh after shortlisting rejected book 30 (saved slice unhydrated)
    const shortlistedFromDecisions: TestBook = {
      id: 30,
      status: "saved",
      title: "A Memory Called Empire",
      score: 86,
    };
    const refreshedDecisions: TestBook[] = [
      { id: 31, status: "rejected", title: "Other Book", score: 70 },
    ];
    const retainedOnDecisions = retainActiveUndoDetachedBooks({
      activeUndoBookIds: new Set([30]),
      previousBooks: [[shortlistedFromDecisions]],
      refreshedBooks: [refreshedDecisions],
      hydratedSaved: false,
      hydratedDecisions: true,
    });
    expect(retainedOnDecisions.get(30)).toEqual(shortlistedFromDecisions);
    const baselineDecisionsShortlist = collectShortlistBookIds([
      [],
      [],
      refreshedDecisions,
      [],
      [...retainedOnDecisions.values()],
    ]);
    const restoredToDecisions = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: [],
        serverDecisions: refreshedDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: retainedOnDecisions,
      },
      [{ id: 30, status: "rejected" }],
    );
    expect(restoredToDecisions.unknownBookIds).toEqual([]);
    expect(restoredToDecisions.serverDecisions.map((book) => book.id)).toEqual([
      30, 31,
    ]);
    expect(
      computeShortlistTotalCount({
        hydratedSaved: false,
        serverShortlistCount: 4,
        baselineShortlistIds: baselineDecisionsShortlist,
        effectiveBooks: [
          ...restoredToDecisions.serverDecisions,
          ...restoredToDecisions.detachedBooks.values(),
        ],
      }),
    ).toBe(3);

    // Edge case: prefer fresh refreshed slice record over retained detached entry
    const staleDetached: TestBook = {
      id: 40,
      status: "saved",
      title: "Old Title",
      score: 75,
    };
    const freshFromServer: TestBook = {
      id: 40,
      status: "saved",
      title: "Fresh Server Title",
      score: 82,
    };
    const retainedWhenFreshPresent = retainActiveUndoDetachedBooks({
      activeUndoBookIds: new Set([40]),
      previousBooks: [[staleDetached]],
      refreshedBooks: [[freshFromServer]],
      hydratedSaved: false,
      hydratedDecisions: false,
    });
    expect(retainedWhenFreshPresent.size).toBe(0);

    // Authoritative hydrated saved slice drops omitted shortlist books
    const retainedWhenHydratedSavedOmits = retainActiveUndoDetachedBooks({
      activeUndoBookIds: new Set([40]),
      previousBooks: [[staleDetached]],
      refreshedBooks: [refreshedShortlist],
      hydratedSaved: true,
      hydratedDecisions: false,
    });
    expect(retainedWhenHydratedSavedOmits.size).toBe(0);
  });

  it("reports unknownBookIds from applyBookStatusDeltas when targets are absent from slices and fallbackSnapshots", () => {
    const knownBook: TestBook = {
      id: 50,
      status: "saved",
      title: "Known Book",
      score: 80,
    };
    const fallbackBook: TestBook = {
      id: 51,
      status: "saved",
      title: "Fallback Book",
      score: 81,
    };

    const applied = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: [knownBook],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        { id: 50, status: "recommended" },
        { id: 51, status: "rejected" },
        { id: 999, status: "saved" },
        { id: 1000, status: "recommended" },
      ],
      {
        fallbackSnapshots: new Map([[51, fallbackBook]]),
      },
    );

    expect(applied.unknownBookIds).toEqual([999, 1000]);
    expect(applied.serverBooks.map((book) => book.id)).toEqual([50]);
    expect(applied.serverDecisions.map((book) => book.id)).toEqual([51]);
  });

  it("reconciles muted Discover slices, deduplicates shared IDs, clamps offsets, and preserves non-recommended items", () => {
    type AuthoredBook = {
      id: number;
      title: string;
      author: string;
      status: string;
    };
    const b1: AuthoredBook = {
      id: 1,
      title: "Life After Life",
      author: "Atkinson, Kate",
      status: "recommended",
    };
    const b2: AuthoredBook = {
      id: 2,
      title: "Transcription",
      author: "Kate Atkinson",
      status: "recommended",
    };
    const b3: AuthoredBook = {
      id: 3,
      title: "Piranesi",
      author: "Susanna Clarke",
      status: "recommended",
    };
    const savedMuted: AuthoredBook = {
      id: 4,
      title: "Saved Atkinson",
      author: "Kate Atkinson",
      status: "saved",
    };
    const mutedKeys = buildMutedAuthorKeySet([
      { key: "kate atkinson", name: "Kate Atkinson" },
    ]);

    // Book 2 appears in both workspaceDiscoverBooks and additionalDiscoverBooks,
    // so unfilteredDiscoverOffset decrements by 2 distinct removed recommended books (1 and 2), not 3.
    // Saved items remain untouched.
    const reconciled = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: [b1, b2, b3, savedMuted],
      additionalDiscoverBooks: [b2],
      filteredDiscoverBooks: [b1, b3],
      unfilteredDiscoverOffset: 3,
      filteredDiscoverOffset: 2,
      filteredDiscoverLoadedKey: "genre:fiction",
      mutedKeys,
    });

    expect(reconciled.didPrune).toBe(true);
    expect(reconciled.removedUnfilteredCount).toBe(2);
    expect(reconciled.removedFilteredCount).toBe(1);
    expect(reconciled.workspaceDiscoverBooks.map((b) => b.id)).toEqual([3, 4]);
    expect(reconciled.additionalDiscoverBooks).toEqual([]);
    expect(reconciled.filteredDiscoverBooks.map((b) => b.id)).toEqual([3]);
    expect(reconciled.unfilteredDiscoverOffset).toBe(1);
    expect(reconciled.filteredDiscoverOffset).toBe(1);

    // Clamps decremented offsets at 0 and leaves filteredDiscoverOffset unchanged when filteredDiscoverLoadedKey is empty.
    const clamped = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: [b1, b2],
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: [b1, b2],
      unfilteredDiscoverOffset: 1,
      filteredDiscoverOffset: 5,
      filteredDiscoverLoadedKey: "",
      mutedKeys,
    });
    expect(clamped.unfilteredDiscoverOffset).toBe(0);
    expect(clamped.filteredDiscoverOffset).toBe(5);
    expect(clamped.didPrune).toBe(true);
  });

  it("sends the decremented Discover offset on Load more after muting an author", async () => {
    type AuthoredBook = {
      id: number;
      title: string;
      author: string;
      status: string;
    };
    const state = {
      workspaceBooks: [
        { id: 1, title: "Life After Life", author: "Atkinson, Kate", status: "recommended" },
        { id: 2, title: "Piranesi", author: "Susanna Clarke", status: "recommended" },
      ] as AuthoredBook[],
      workspaceDecisions: [] as AuthoredBook[],
      workspaceDigestBooks: undefined as AuthoredBook[] | undefined,
      additionalDiscoverBooks: [
        { id: 3, title: "Transcription", author: "Kate Atkinson", status: "recommended" },
      ] as AuthoredBook[],
      additionalDecisionBooks: [] as AuthoredBook[],
      filteredDiscoverBooks: [] as AuthoredBook[],
      queriedDecisionBooks: [] as AuthoredBook[],
      detachedBooks: new Map<number, AuthoredBook>(),
      unfilteredDiscoverOffset: 3,
      unfilteredDiscoverHasMore: true,
      filteredDiscoverOffset: 0,
      filteredDiscoverHasMore: false,
      filteredDiscoverLoadedKey: "",
      discoverVisibleCount: 12,
      discoverViewCount: 1,
      activeRunIdOverride: "run-1" as string | null,
      discoverSessionInitializedOverride: true,
      discoverLoading: false,
      filteredDiscoverPending: false,
    };

    const mutedKeys = buildMutedAuthorKeySet([
      { key: "kate atkinson", name: "Kate Atkinson" },
    ]);
    const pruned = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: state.workspaceBooks,
      additionalDiscoverBooks: state.additionalDiscoverBooks,
      filteredDiscoverBooks: state.filteredDiscoverBooks,
      unfilteredDiscoverOffset: state.unfilteredDiscoverOffset,
      filteredDiscoverOffset: state.filteredDiscoverOffset,
      filteredDiscoverLoadedKey: state.filteredDiscoverLoadedKey,
      mutedKeys,
    });
    state.workspaceBooks = pruned.workspaceDiscoverBooks;
    state.additionalDiscoverBooks = pruned.additionalDiscoverBooks;
    state.unfilteredDiscoverOffset = pruned.unfilteredDiscoverOffset;
    state.discoverViewCount = state.workspaceBooks.length + state.additionalDiscoverBooks.length;

    expect(state.unfilteredDiscoverOffset).toBe(1);

    const requestedUrls: string[] = [];
    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requestedUrls.push(url);
      return new Response(
        JSON.stringify({
          items: [
            { id: 4, title: "The Goblin Emperor", author: "Katherine Addison", status: "recommended" },
          ],
          has_more: false,
          next_offset: 2,
          recommendation_run_id: "run-1",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    });

    const controller = createDiscoverSessionController<AuthoredBook>({
      pageSize: 12,
      fetchFn,
      getContext: () => ({
        profileId: "default",
        activeView: "discover",
        hasActiveFilter: false,
        activeFilterKey: "",
        search: "",
        genre: "",
        digestRequested: false,
        ssrRunId: "run-1",
      }),
      getSlices: () => state,
      applyState: (patch) => {
        Object.assign(state, patch);
      },
    });

    await controller.loadMore();
    expect(requestedUrls).toHaveLength(1);
    const params = new URL(requestedUrls[0], "http://localhost").searchParams;
    expect(params.get("offset")).toBe("1");
    expect(state.additionalDiscoverBooks.map((b) => b.id)).toEqual([4]);
  });
});

describe("genre exclusion URL state and query serialization", () => {
  it("parses, deduplicates, and round-trips repeated exclude_genre params for Discover and Shortlist", () => {
    const discoverUrl = new URL(
      "http://bookward.test/?exclude_genre=Romance&exclude_genre=%20romance%20&exclude_genre=Young+Adult&exclude_genre=",
    );
    expect(readUrlViewState(discoverUrl)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      excludeGenres: ["Romance", "Young Adult"],
    });

    const rebuiltDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      excludeGenres: ["Romance", "romance", "Young Adult", "  "],
    });
    expect(rebuiltDiscover.pathname + rebuiltDiscover.search).toBe(
      "/?exclude_genre=Romance&exclude_genre=Young+Adult",
    );

    const shortlistUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      excludeGenres: ["Horror", "Thriller"],
    });
    expect(shortlistUrl.pathname + shortlistUrl.search).toBe(
      "/?view=saved&exclude_genre=Horror&exclude_genre=Thriller",
    );
    expect(readUrlViewState(shortlistUrl)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      excludeGenres: ["Horror", "Thriller"],
    });

    // Digest mode and non-Discover/Shortlist views drop exclude_genre.
    const digestUrl = new URL(
      "http://bookward.test/?view=discover&digest=1&exclude_genre=Romance",
    );
    expect(readUrlViewState(digestUrl).excludeGenres).toBeUndefined();
    const decisionsUrl = buildViewUrl(shortlistUrl, {
      view: "decisions",
      decisionFilter: "rejected",
      excludeGenres: ["Horror"],
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );
  });

  it("parses, deduplicates, and round-trips repeated tag and exclude_tag params for Shortlist plus legacy single tag", () => {
    const multiUrl = new URL(
      "http://bookward.test/?view=saved&tag=france&tag=%20wwii%20&tag=FRANCE&exclude_tag=fiction&exclude_tag=wwii&exclude_tag=memoir",
    );
    const parsed = readUrlViewState(multiUrl);
    expect(parsed.tags).toEqual(["france", "wwii"]);
    expect(parsed.tag).toBe("france");
    expect(parsed.excludeTags).toEqual(["fiction", "memoir"]);

    const built = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      tags: ["france", "wwii", "FRANCE"],
      excludeTags: ["fiction", "wwii", "memoir"],
    });
    expect(built.pathname + built.search).toBe(
      "/?view=saved&tag=france&tag=wwii&exclude_tag=fiction&exclude_tag=memoir",
    );

    const legacySingle = readUrlViewState(
      new URL("http://bookward.test/?view=saved&tag=france"),
    );
    expect(legacySingle.tag).toBe("france");
    expect(legacySingle.tags).toEqual(["france"]);
    expect(legacySingle.excludeTags).toBeUndefined();

    // Non-Shortlist views drop tag and exclude_tag params
    const discoverUrl = buildViewUrl(built, {
      view: "discover",
      tags: ["france"],
      excludeTags: ["fiction"],
    });
    expect(discoverUrl.searchParams.getAll("tag")).toEqual([]);
    expect(discoverUrl.searchParams.getAll("exclude_tag")).toEqual([]);
  });

  it("serializes repeated exclude_genre values in buildRecommendationsSearchParams", () => {
    const params = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      genre: "Science Fiction",
      excludeGenres: ["Romance", "romance", "Young Adult", "   "],
    });
    expect(params.get("genre")).toBe("Science Fiction");
    expect(params.getAll("exclude_genre")).toEqual(["Romance", "Young Adult"]);
  });

  it("preserves per-view exclude_genre state across Discover and Shortlist navigation and clears Discover exclusions on goHome", () => {
    let currentUrl = new URL("http://bookward.test/?exclude_genre=Romance");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverExcludedGenres: ["Romance"],
      savedExcludedGenres: ["Horror"],
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&exclude_genre=Horror",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?exclude_genre=Romance",
    );

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverExcludedGenres).toEqual([]);
    expect(state.savedExcludedGenres).toEqual(["Horror"]);
  });

  it("reads, builds, and preserves publication year bounds across Discover and Shortlist URLs", () => {
    const discoverUrl = new URL(
      "http://bookward.test/?published_after=2020&published_before=2025",
    );
    expect(readUrlViewState(discoverUrl)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      publishedAfter: 2020,
      publishedBefore: 2025,
    });

    // Inverted bounds are ignored when reading URL state
    const invertedUrl = new URL(
      "http://bookward.test/?published_after=2025&published_before=2020",
    );
    expect(readUrlViewState(invertedUrl).publishedAfter).toBeUndefined();
    expect(readUrlViewState(invertedUrl).publishedBefore).toBeUndefined();

    // Shortlist URL round-trips publication year bounds
    const shortlistUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      publishedAfter: 1980,
      publishedBefore: 1999,
    });
    expect(shortlistUrl.pathname + shortlistUrl.search).toBe(
      "/?view=saved&published_after=1980&published_before=1999",
    );
    expect(readUrlViewState(shortlistUrl)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      publishedAfter: 1980,
      publishedBefore: 1999,
    });

    // Digest mode and non-Discover/Shortlist views drop publication year params
    const digestUrl = new URL(
      "http://bookward.test/?view=discover&digest=1&published_after=2020",
    );
    expect(readUrlViewState(digestUrl).publishedAfter).toBeUndefined();
    const decisionsUrl = buildViewUrl(shortlistUrl, {
      view: "decisions",
      decisionFilter: "rejected",
      publishedAfter: 1980,
      publishedBefore: 1999,
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );

    // Recommendation query serialization includes valid bounds
    const params = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 0,
      publishedAfter: 2024,
      publishedBefore: 2026,
    });
    expect(params.get("published_after")).toBe("2024");
    expect(params.get("published_before")).toBe("2026");

    // Per-view navigation preserves Discover vs Shortlist year bounds and goHome clears Discover
    let currentUrl = new URL("http://bookward.test/?published_after=2024");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverPublishedAfter: 2024,
      discoverPublishedBefore: null,
      savedPublishedAfter: 1980,
      savedPublishedBefore: 1999,
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&published_after=1980&published_before=1999",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?published_after=2024",
    );

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverPublishedAfter).toBeNull();
    expect(state.discoverPublishedBefore).toBeNull();
    expect(state.savedPublishedAfter).toBe(1980);
    expect(state.savedPublishedBefore).toBe(1999);
  });

  it("round-trips series query param for Discover and Shortlist and omits default all", () => {
    const startedDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      seriesMode: "started_series",
    });
    expect(startedDiscover.pathname + startedDiscover.search).toBe(
      "/?series=started_series",
    );
    expect(readUrlViewState(startedDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      seriesMode: "started_series",
    });

    const standaloneShortlist = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      seriesMode: "standalone",
    });
    expect(standaloneShortlist.pathname + standaloneShortlist.search).toBe(
      "/?view=saved&series=standalone",
    );
    expect(readUrlViewState(standaloneShortlist)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      seriesMode: "standalone",
    });

    const resetAll = buildViewUrl(startedDiscover, {
      view: "discover",
      seriesMode: "all",
    });
    expect(resetAll.pathname + resetAll.search).toBe("/");
    expect(readUrlViewState(resetAll).seriesMode).toBeUndefined();

    // Digest mode and non-Discover/Shortlist views drop series param.
    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=discover&digest=1&series=standalone"),
      ).seriesMode,
    ).toBeUndefined();
    const decisionsUrl = buildViewUrl(standaloneShortlist, {
      view: "decisions",
      decisionFilter: "rejected",
      seriesMode: "standalone",
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );
  });

  it("serializes series_mode in buildRecommendationsSearchParams only when non-default", () => {
    const startedParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      seriesMode: "started_series",
    });
    expect(startedParams.get("series_mode")).toBe("started_series");

    const starterParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      seriesMode: "series_starter",
    });
    expect(starterParams.get("series_mode")).toBe("series_starter");

    const defaultParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      seriesMode: "all",
    });
    expect(defaultParams.has("series_mode")).toBe(false);
  });

  it("reads, builds URLs for, and matches series_starter books (Book 1 only)", () => {
    const parsed = readUrlViewState(
      new URL("http://bookward.test/?series=series_starter"),
    );
    expect(parsed.seriesMode).toBe("series_starter");

    const built = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      seriesMode: "series_starter",
    });
    expect(built.pathname + built.search).toBe(
      "/?view=saved&series=series_starter",
    );

    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "The Locked Tomb",
        series_volume: "1",
      }),
    ).toBe(true);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "Witches",
        series_volume: "1",
        is_series_starter: false,
      }),
    ).toBe(false);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_volume: "2",
        is_series_starter: true,
      }),
    ).toBe(false);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "The Locked Tomb",
        series_volume: "1.0",
      }),
    ).toBe(true);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "The Locked Tomb",
        series_volume: "0.5",
      }),
    ).toBe(false);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "The Locked Tomb",
        series_volume: "1.5",
      }),
    ).toBe(false);
    expect(
      isSeriesStarter({
        is_standalone: false,
        series_name: "The Locked Tomb",
        series_volume: "2",
      }),
    ).toBe(false);
    expect(
      isSeriesStarter({
        is_standalone: true,
        series_name: null,
        series_volume: "1",
      }),
    ).toBe(false);
  });

  it("preserves per-view seriesMode across Discover and Shortlist navigation and clears Discover seriesMode on goHome", () => {
    let currentUrl = new URL("http://bookward.test/?series=started_series");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverSeriesMode: "started_series",
      savedSeriesMode: "standalone",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&series=standalone",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?series=started_series",
    );

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverSeriesMode).toBe("all");
    expect(state.savedSeriesMode).toBe("standalone");
  });

  it("round-trips author_familiarity query param for Discover and Shortlist and omits default all", () => {
    const readAuthorsDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      authorFamiliarity: "read_authors",
    });
    expect(readAuthorsDiscover.pathname + readAuthorsDiscover.search).toBe(
      "/?author_familiarity=read_authors",
    );
    expect(readUrlViewState(readAuthorsDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      authorFamiliarity: "read_authors",
    });

    const newAuthorsShortlist = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      authorFamiliarity: "new_authors",
    });
    expect(newAuthorsShortlist.pathname + newAuthorsShortlist.search).toBe(
      "/?view=saved&author_familiarity=new_authors",
    );
    expect(readUrlViewState(newAuthorsShortlist)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      authorFamiliarity: "new_authors",
    });

    const followedAuthorsDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      authorFamiliarity: "followed_authors",
    });
    expect(followedAuthorsDiscover.pathname + followedAuthorsDiscover.search).toBe(
      "/?author_familiarity=followed_authors",
    );
    expect(readUrlViewState(followedAuthorsDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      authorFamiliarity: "followed_authors",
    });

    const resetAll = buildViewUrl(readAuthorsDiscover, {
      view: "discover",
      authorFamiliarity: "all",
    });
    expect(resetAll.pathname + resetAll.search).toBe("/");
    expect(readUrlViewState(resetAll).authorFamiliarity).toBeUndefined();

    // Digest mode, invalid values, and non-Discover/Shortlist views drop author_familiarity.
    expect(
      readUrlViewState(
        new URL(
          "http://bookward.test/?view=discover&digest=1&author_familiarity=read_authors",
        ),
      ).authorFamiliarity,
    ).toBeUndefined();
    expect(
      readUrlViewState(
        new URL("http://bookward.test/?author_familiarity=favorites"),
      ).authorFamiliarity,
    ).toBeUndefined();
    const decisionsUrl = buildViewUrl(newAuthorsShortlist, {
      view: "decisions",
      decisionFilter: "rejected",
      authorFamiliarity: "new_authors",
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );
  });

  it("serializes author_familiarity in buildRecommendationsSearchParams only when non-default", () => {
    const readParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      authorFamiliarity: "read_authors",
    });
    expect(readParams.get("author_familiarity")).toBe("read_authors");

    const newParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 24,
      offset: 0,
      authorFamiliarity: "new_authors",
    });
    expect(newParams.get("author_familiarity")).toBe("new_authors");

    const defaultParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      authorFamiliarity: "all",
    });
    expect(defaultParams.has("author_familiarity")).toBe(false);
  });

  it("preserves per-view authorFamiliarity across Discover and Shortlist navigation and clears Discover authorFamiliarity on goHome", () => {
    let currentUrl = new URL(
      "http://bookward.test/?author_familiarity=read_authors",
    );
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverAuthorFamiliarity: "read_authors",
      savedAuthorFamiliarity: "new_authors",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&author_familiarity=new_authors",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?author_familiarity=read_authors",
    );

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverAuthorFamiliarity).toBe("all");
    expect(state.savedAuthorFamiliarity).toBe("new_authors");
  });

  it("round-trips country_familiarity query param for Discover and Shortlist and omits default all", () => {
    const newCountriesDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      countryFamiliarity: "new_countries",
    });
    expect(newCountriesDiscover.pathname + newCountriesDiscover.search).toBe(
      "/?country_familiarity=new_countries",
    );
    expect(readUrlViewState(newCountriesDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      countryFamiliarity: "new_countries",
    });

    const readCountriesShortlist = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      countryFamiliarity: "read_countries",
    });
    expect(readCountriesShortlist.pathname + readCountriesShortlist.search).toBe(
      "/?view=saved&country_familiarity=read_countries",
    );
    expect(readUrlViewState(readCountriesShortlist)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      countryFamiliarity: "read_countries",
    });

    const resetAll = buildViewUrl(newCountriesDiscover, {
      view: "discover",
      countryFamiliarity: "all",
    });
    expect(resetAll.pathname + resetAll.search).toBe("/");
    expect(readUrlViewState(resetAll).countryFamiliarity).toBeUndefined();

    expect(
      readUrlViewState(
        new URL(
          "http://bookward.test/?view=discover&digest=1&country_familiarity=new_countries",
        ),
      ).countryFamiliarity,
    ).toBeUndefined();
    expect(
      readUrlViewState(
        new URL("http://bookward.test/?country_familiarity=other"),
      ).countryFamiliarity,
    ).toBeUndefined();
    const decisionsUrl = buildViewUrl(readCountriesShortlist, {
      view: "decisions",
      decisionFilter: "rejected",
      countryFamiliarity: "new_countries",
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );
  });

  it("serializes country_familiarity in buildRecommendationsSearchParams only when non-default", () => {
    const newParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      countryFamiliarity: "new_countries",
    });
    expect(newParams.get("country_familiarity")).toBe("new_countries");

    const readParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 24,
      offset: 0,
      countryFamiliarity: "read_countries",
    });
    expect(readParams.get("country_familiarity")).toBe("read_countries");

    const defaultParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      countryFamiliarity: "all",
    });
    expect(defaultParams.has("country_familiarity")).toBe(false);
  });

  it("preserves per-view countryFamiliarity across Discover and Shortlist navigation and clears Discover countryFamiliarity on goHome", () => {
    let currentUrl = new URL(
      "http://bookward.test/?country_familiarity=new_countries",
    );
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverCountryFamiliarity: "new_countries",
      savedCountryFamiliarity: "read_countries",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&country_familiarity=read_countries",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?country_familiarity=new_countries",
    );

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverCountryFamiliarity).toBe("all");
    expect(state.savedCountryFamiliarity).toBe("read_countries");
  });

  it("round-trips length query param for Discover and Shortlist and drops invalid or out-of-scope values", () => {
    const shortDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      length: "short",
    });
    expect(shortDiscover.pathname + shortDiscover.search).toBe("/?length=short");
    expect(readUrlViewState(shortDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      length: "short",
    });

    const longShortlist = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      length: "long",
    });
    expect(longShortlist.pathname + longShortlist.search).toBe(
      "/?view=saved&length=long",
    );
    expect(readUrlViewState(longShortlist).length).toBe("long");

    const cleared = buildViewUrl(shortDiscover, { view: "discover", length: "" });
    expect(cleared.pathname + cleared.search).toBe("/");

    expect(
      readUrlViewState(new URL("http://bookward.test/?length=MEDIUM")).length,
    ).toBe("medium");
    expect(
      readUrlViewState(new URL("http://bookward.test/?length=huge")).length,
    ).toBeUndefined();
    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=discover&digest=1&length=short"),
      ).length,
    ).toBeUndefined();
    const decisionsUrl = buildViewUrl(longShortlist, {
      view: "decisions",
      decisionFilter: "rejected",
      length: "long",
    });
    expect(decisionsUrl.pathname + decisionsUrl.search).toBe(
      "/?view=decisions&filter=rejected",
    );

    const reloadUrl = buildActiveWorkspaceReloadUrl({
      baseUrl: new URL("http://bookward.test/?view=saved"),
      activeView: "saved",
      decisionFilter: "all",
      digestMode: false,
      length: "medium",
    });
    expect(reloadUrl.pathname + reloadUrl.search).toBe(
      "/?view=saved&length=medium",
    );
  });

  it("preserves per-view length across navigation, syncs it from the URL, and clears Discover length on goHome", () => {
    let currentUrl = new URL("http://bookward.test/?length=short");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverLength: "short",
      savedLength: "long",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&length=long",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe("/?length=short");

    controller.selectDiscoverSource(5);
    expect(currentUrl.searchParams.get("length")).toBe("short");

    controller.syncFromUrl(new URL("http://bookward.test/?length=medium"));
    expect(state.discoverLength).toBe("medium");
    expect(state.savedLength).toBe("long");

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverLength).toBe("");
    expect(state.savedLength).toBe("long");
  });

  it("classifies release status accurately across day, demo, month, year, and invalid dates", () => {
    const ref = new Date(2026, 5, 15); // 2026-06-15

    expect(classifyBookReleaseStatus("2026-06-14", "day", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2026-06-15", "day", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2026-06-16", "day", ref)).toBe("upcoming");
    expect(classifyBookReleaseStatus("2026-07-01", "demo", ref)).toBe("upcoming");
    expect(classifyBookReleaseStatus("2026-06-15", "demo", ref)).toBe("published");

    expect(classifyBookReleaseStatus("2026-05-01", "month", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2026-06-01", "month", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2026-07-01", "month", ref)).toBe("upcoming");
    expect(classifyBookReleaseStatus("2026-07", "month", ref)).toBe("upcoming");

    expect(classifyBookReleaseStatus("2026-01-01", "year", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2027-01-01", "year", ref)).toBe("upcoming");
    expect(classifyBookReleaseStatus("2026", "year", ref)).toBe("published");
    expect(classifyBookReleaseStatus("2027", "year", ref)).toBe("upcoming");

    expect(classifyBookReleaseStatus(null, "day", ref)).toBeNull();
    expect(classifyBookReleaseStatus("", "", ref)).toBeNull();
    expect(classifyBookReleaseStatus("TBA", "day", ref)).toBeNull();
    expect(classifyBookReleaseStatus("2026-02-30", "day", ref)).toBeNull();

    expect(isBookUpcomingRelease("2026-06-16", "day", ref)).toBe(true);
    expect(isBookUpcomingRelease("2026-06-15", "day", ref)).toBe(false);
    expect(isBookUpcomingRelease(null, "day", ref)).toBe(false);

    expect(matchesBookReleaseStatus(null, "", "all", ref)).toBe(true);
    expect(matchesBookReleaseStatus(null, "", "published", ref)).toBe(false);
    expect(matchesBookReleaseStatus(null, "", "upcoming", ref)).toBe(false);
    expect(matchesBookReleaseStatus("2026-09-01", "day", "upcoming", ref)).toBe(true);
    expect(matchesBookReleaseStatus("2026-09-01", "day", "published", ref)).toBe(false);
    expect(readReleaseStatus("UPCOMING")).toBe("upcoming");
    expect(readReleaseStatus("invalid")).toBe("all");
  });

  it("prefers firstPublicationYear and ignores source timestamps in publication year and release status helpers", () => {
    const ref = new Date(2026, 5, 15); // 2026-06-15

    // Reissued 1965 classic with 2024 edition release_date
    const classicYear = parseBookPublicationYear("2024-10-01", "day", 1965);
    expect(classicYear).toBe(1965);
    expect(classicYear !== null && classicYear >= 2020).toBe(false);
    expect(classicYear !== null && classicYear <= 1980).toBe(true);

    // 1937 classic with 2027 reissue edition date
    expect(classifyBookReleaseStatus("2027-03-15", "day", ref, 1937)).toBe("published");
    expect(isBookUpcomingRelease("2027-03-15", "day", ref, 1937)).toBe(false);
    expect(matchesBookReleaseStatus("2027-03-15", "day", "upcoming", ref, 1937)).toBe(false);
    expect(matchesBookReleaseStatus("2027-03-15", "day", "published", ref, 1937)).toBe(true);

    // Source/RSS timestamp with no verified first_publication_year
    expect(parseBookPublicationYear("2026-12-01", "source", null)).toBeNull();
    expect(classifyBookReleaseStatus("2026-12-01", "source", ref, null)).toBeNull();
    expect(isBookUpcomingRelease("2026-12-01", "source", ref, null)).toBe(false);
    expect(matchesBookReleaseStatus("2026-12-01", "source", "upcoming", ref, null)).toBe(false);
    expect(matchesBookReleaseStatus("2026-12-01", "source", "published", ref, null)).toBe(false);
    expect(matchesBookReleaseStatus("2026-12-01", "source", "all", ref, null)).toBe(true);

    // Source/RSS timestamp WITH verified first_publication_year uses the verified work year
    expect(parseBookPublicationYear("2026-12-01", "source", 1813)).toBe(1813);
    expect(classifyBookReleaseStatus("2026-12-01", "source", ref, 1813)).toBe("published");

    // Forthcoming book without first_publication_year still classifies as upcoming
    expect(parseBookPublicationYear("2027-03-15", "day", null)).toBe(2027);
    expect(classifyBookReleaseStatus("2027-03-15", "day", ref, null)).toBe("upcoming");
    expect(isBookUpcomingRelease("2027-03-15", "day", ref, null)).toBe(true);

    // Same-year first_publication_year refines only with non-source matching-year release_date
    expect(classifyBookReleaseStatus("2026-09-15", "day", ref, 2026)).toBe("upcoming");
    expect(classifyBookReleaseStatus("2026-03-15", "day", ref, 2026)).toBe("published");
    expect(classifyBookReleaseStatus("2026-09-15", "source", ref, 2026)).toBe("published");
    expect(classifyBookReleaseStatus("2027-03-15", "day", ref, 2026)).toBe("published");
    expect(classifyBookReleaseStatus(null, "day", ref, 2027)).toBe("upcoming");
  });

  it("round-trips release_status in URLs and buildRecommendationsSearchParams and preserves per-view state", () => {
    const upcomingDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      releaseStatus: "upcoming",
    });
    expect(upcomingDiscover.pathname + upcomingDiscover.search).toBe(
      "/?release_status=upcoming",
    );
    expect(readUrlViewState(upcomingDiscover)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      releaseStatus: "upcoming",
    });

    const publishedShortlist = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      releaseStatus: "published",
    });
    expect(publishedShortlist.pathname + publishedShortlist.search).toBe(
      "/?view=saved&release_status=published",
    );
    expect(readUrlViewState(publishedShortlist).releaseStatus).toBe("published");

    const resetAll = buildViewUrl(upcomingDiscover, {
      view: "discover",
      releaseStatus: "all",
    });
    expect(resetAll.pathname + resetAll.search).toBe("/");
    expect(readUrlViewState(resetAll).releaseStatus).toBeUndefined();

    expect(
      readUrlViewState(
        new URL("http://bookward.test/?view=discover&digest=1&release_status=upcoming"),
      ).releaseStatus,
    ).toBeUndefined();

    const upcomingParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      releaseStatus: "upcoming",
      publishedAfter: 2026,
      publishedBefore: 2026,
    });
    expect(upcomingParams.get("release_status")).toBe("upcoming");
    expect(upcomingParams.get("published_after")).toBe("2026");
    expect(upcomingParams.get("published_before")).toBe("2026");

    const defaultParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      releaseStatus: "all",
    });
    expect(defaultParams.has("release_status")).toBe(false);

    let currentUrl = new URL("http://bookward.test/?release_status=upcoming");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverReleaseStatus: "upcoming",
      savedReleaseStatus: "published",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?view=saved&release_status=published",
    );

    controller.go("discover");
    expect(currentUrl.pathname + currentUrl.search).toBe(
      "/?release_status=upcoming",
    );

    controller.syncFromUrl(new URL("http://bookward.test/?release_status=published"));
    expect(state.discoverReleaseStatus).toBe("published");
    expect(state.savedReleaseStatus).toBe("published");

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverReleaseStatus).toBe("all");
    expect(state.savedReleaseStatus).toBe("published");
  });
  it("synchronizes search text (q), included genre, and Shortlist sort in readUrlViewState, buildViewUrl, and createUrlNavigationController", () => {
    const discoverUrl = new URL(
      "http://bookward.test/?q=space+opera&genre=Sci-Fi&exclude_genre=Horror&published_after=2018&published_before=2025&source=5&length=short&series=standalone&sort=oldest_saved",
    );
    const discoverState = readUrlViewState(discoverUrl);
    expect(discoverState.searchQuery).toBe("space opera");
    expect(discoverState.genre).toBe("Sci-Fi");
    expect(discoverState.shortlistSort).toBeUndefined();
    expect(discoverState.discoverSourceId).toBe(5);
    expect(discoverState.excludeGenres).toEqual(["Horror"]);
    expect(discoverState.publishedAfter).toBe(2018);
    expect(discoverState.publishedBefore).toBe(2025);
    expect(discoverState.length).toBe("short");
    expect(discoverState.seriesMode).toBe("standalone");

    const savedUrl = new URL(
      "http://bookward.test/?view=saved&q=becky&genre=Sci-Fi&sort=oldest_saved&length=short&series=standalone",
    );
    const savedState = readUrlViewState(savedUrl);
    expect(savedState.view).toBe("saved");
    expect(savedState.searchQuery).toBe("becky");
    expect(savedState.genre).toBe("Sci-Fi");
    expect(savedState.shortlistSort).toBe("oldest_saved");

    const builtSaved = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      searchQuery: "  chambers ",
      genre: "Sci-Fi",
      shortlistSort: "oldest_saved",
      length: "short",
      seriesMode: "standalone",
    });
    expect(builtSaved.searchParams.get("view")).toBe("saved");
    expect(builtSaved.searchParams.get("q")).toBe("chambers");
    expect(builtSaved.searchParams.get("genre")).toBe("Sci-Fi");
    expect(builtSaved.searchParams.get("sort")).toBe("oldest_saved");

    const builtDefaultSort = buildViewUrl(builtSaved, {
      view: "saved",
      searchQuery: "",
      genre: "",
      shortlistSort: "score",
    });
    expect(builtDefaultSort.searchParams.has("q")).toBe(false);
    expect(builtDefaultSort.searchParams.has("genre")).toBe(false);
    expect(builtDefaultSort.searchParams.has("sort")).toBe(false);

    let currentUrl = new URL("http://bookward.test/?q=mars&genre=Sci-Fi");
    let state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      discoverSearch: "mars",
      savedSearch: "chambers",
      discoverGenre: "Sci-Fi",
      savedGenre: "Fantasy",
      shortlistSort: "oldest_saved",
    };

    const controller = createUrlNavigationController({
      getState: () => ({ ...state }),
      setState: (patch) => {
        state = { ...state, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () => new URL(currentUrl.href),
      pushUrl: (nextUrl) => {
        currentUrl = new URL(nextUrl.href);
      },
    });

    controller.go("saved");
    expect(currentUrl.searchParams.get("q")).toBe("chambers");
    expect(currentUrl.searchParams.get("genre")).toBe("Fantasy");
    expect(currentUrl.searchParams.get("sort")).toBe("oldest_saved");

    controller.go("discover");
    expect(currentUrl.searchParams.get("q")).toBe("mars");
    expect(currentUrl.searchParams.get("genre")).toBe("Sci-Fi");
    expect(currentUrl.searchParams.has("sort")).toBe(false);

    controller.syncFromUrl(
      new URL("http://bookward.test/?view=saved&q=piranesi&genre=Speculative&sort=shortest"),
    );
    expect(state.savedSearch).toBe("piranesi");
    expect(state.savedGenre).toBe("Speculative");
    expect(state.shortlistSort).toBe("shortest");

    controller.goHome();
    expect(currentUrl.pathname + currentUrl.search).toBe("/");
    expect(state.discoverSearch).toBe("");
    expect(state.discoverGenre).toBe("");
  });

  it("round-trips search_mode=semantic in URL state and recommendation query params and parses semantic_search metadata", async () => {
    const discoverSemanticUrl = new URL(
      "http://bookward.test/?q=atmospheric+gothic&search_mode=semantic",
    );
    expect(readUrlViewState(discoverSemanticUrl)).toMatchObject({
      view: "discover",
      searchQuery: "atmospheric gothic",
      searchMode: "semantic",
    });

    const shortlistSemanticUrl = new URL(
      "http://bookward.test/?view=saved&q=cozy+mystery&search_mode=semantic",
    );
    expect(readUrlViewState(shortlistSemanticUrl)).toMatchObject({
      view: "saved",
      searchQuery: "cozy mystery",
      searchMode: "semantic",
    });

    // Mutually exclusive with similar_to_read
    const conflictingUrl = new URL(
      "http://bookward.test/?q=space&search_mode=semantic&similar_to_read=42",
    );
    expect(readUrlViewState(conflictingUrl).searchMode).toBeUndefined();

    const built = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      searchQuery: "melancholy space opera",
      searchMode: "semantic",
    });
    expect(built.searchParams.get("q")).toBe("melancholy space opera");
    expect(built.searchParams.get("search_mode")).toBe("semantic");

    const builtLiteral = buildViewUrl(built, {
      view: "discover",
      searchQuery: "melancholy space opera",
      searchMode: "literal",
    });
    expect(builtLiteral.searchParams.has("search_mode")).toBe(false);

    const semanticParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 50,
      offset: 0,
      search: "quiet coastal mystery",
      searchMode: "semantic",
    });
    expect(semanticParams.get("status")).toBe("saved");
    expect(semanticParams.get("search")).toBe("quiet coastal mystery");
    expect(semanticParams.get("search_mode")).toBe("semantic");

    const literalParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 50,
      offset: 0,
      search: "quiet coastal mystery",
      searchMode: "literal",
    });
    expect(literalParams.has("search_mode")).toBe(false);

    const fallbackMeta = {
      requested_mode: "semantic" as const,
      effective_mode: "literal" as const,
      status: "fallback" as const,
      reason: "unsupported_backend" as const,
      backend: "local",
      model: "local-hash-256",
      cached: false,
    };
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [book(7, "saved")],
          has_more: false,
          semantic_search: fallbackMeta,
        }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Bookward-Semantic-Search": JSON.stringify(fallbackMeta),
          },
        },
      ),
    );
    const result = await fetchRecommendationsPage<TestBook>({
      query: {
        status: "saved",
        limit: 50,
        offset: 0,
        search: "quiet coastal mystery",
        searchMode: "semantic",
      },
      fetchFn: fetchMock,
    });
    expect(result.items).toEqual([book(7, "saved")]);
    expect(result.semanticSearch).toEqual(fallbackMeta);

    const missingEmbeddingsMeta = {
      requested_mode: "semantic" as const,
      effective_mode: "literal" as const,
      status: "fallback" as const,
      reason: "missing_embeddings" as const,
      backend: "fastembed",
      model: "BAAI/bge-small-en-v1.5",
      cached: false,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [book(8, "recommended")],
          has_more: false,
          semantic_search: missingEmbeddingsMeta,
        }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Bookward-Semantic-Search": JSON.stringify(missingEmbeddingsMeta),
          },
        },
      ),
    );
    const missingEmbeddingsResult = await fetchRecommendationsPage<TestBook>({
      query: {
        status: "recommended",
        limit: 50,
        offset: 0,
        search: "cozy space",
        searchMode: "semantic",
      },
      fetchFn: fetchMock,
    });
    expect(missingEmbeddingsResult.items).toEqual([book(8, "recommended")]);
    expect(missingEmbeddingsResult.semanticSearch).toEqual(missingEmbeddingsMeta);

    const partialSemanticMeta = {
      requested_mode: "semantic" as const,
      effective_mode: "semantic" as const,
      status: "active" as const,
      reason: null,
      backend: "ollama",
      model: "nomic-embed-text",
      cached: true,
      literal_candidates: 7,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [book(9, "saved")],
          has_more: false,
          semantic_search: partialSemanticMeta,
        }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Bookward-Semantic-Search": JSON.stringify(partialSemanticMeta),
          },
        },
      ),
    );
    const partialSemanticResult = await fetchRecommendationsPage<TestBook>({
      query: {
        status: "saved",
        limit: 50,
        offset: 0,
        search: "quiet coastal mystery",
        searchMode: "semantic",
      },
      fetchFn: fetchMock,
    });
    expect(partialSemanticResult.items).toEqual([book(9, "saved")]);
    expect(partialSemanticResult.semanticSearch).toEqual(partialSemanticMeta);

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [],
          has_more: false,
          semantic_search: { ...partialSemanticMeta, literal_candidates: 1.5 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    const invalidPartialCount = await fetchRecommendationsPage<TestBook>({
      query: {
        status: "saved",
        limit: 50,
        offset: 0,
        search: "quiet coastal mystery",
        searchMode: "semantic",
      },
      fetchFn: fetchMock,
    });
    expect(invalidPartialCount.semanticSearch).not.toHaveProperty(
      "literal_candidates",
    );
  });

  it("applies shortlist_position on restore/compaction and clears it when leaving the shortlist", () => {
    type RankedBook = TestBook & { shortlist_position?: number | null };
    const b1: RankedBook = { ...book(1, "saved"), shortlist_position: 1 };
    const b2: RankedBook = { ...book(2, "imported"), shortlist_position: 2 };
    const b3: RankedBook = { ...book(3, "saved"), shortlist_position: 3 };

    // Leaving shortlist clears shortlist_position to null even if delta omits shortlist_position
    const afterReject = applyBookStatusDeltas<RankedBook>(
      {
        serverBooks: [],
        serverShortlistBooks: [b1, b2, b3],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        { id: 1, status: "rejected" },
        { id: 2, status: "imported", shortlist_position: 1 },
        { id: 3, status: "saved", shortlist_position: 2 },
      ],
    );

    expect(
      afterReject.serverDecisions.find((item) => item.id === 1)?.shortlist_position,
    ).toBeNull();
    expect(
      afterReject.serverShortlistBooks.map((item) => [
        item.id,
        item.status,
        item.shortlist_position,
      ]),
    ).toEqual([
      [1, "rejected", null],
      [2, "imported", 1],
      [3, "saved", 2],
    ]);

    // Undo returning book 1 to shortlist restores explicit shortlist_position
    const afterUndo = applyBookStatusDeltas<RankedBook>(
      {
        serverBooks: afterReject.serverBooks,
        serverShortlistBooks: afterReject.serverShortlistBooks,
        serverDecisions: afterReject.serverDecisions,
        digestReviewBooks: afterReject.digestReviewBooks,
        additionalDiscoverBooks: afterReject.additionalDiscoverBooks,
        additionalDecisionBooks: afterReject.additionalDecisionBooks,
        filteredDiscoverBooks: afterReject.filteredDiscoverBooks,
        queriedDecisionBooks: afterReject.queriedDecisionBooks,
        detachedBooks: afterReject.detachedBooks,
      },
      [
        { id: 1, status: "saved", shortlist_position: 1 },
        { id: 2, status: "imported", shortlist_position: 2 },
        { id: 3, status: "saved", shortlist_position: 3 },
      ],
    );

    expect(
      afterUndo.serverShortlistBooks.map((item) => [
        item.id,
        item.status,
        item.shortlist_position,
      ]),
    ).toEqual([
      [1, "saved", 1],
      [2, "imported", 2],
      [3, "saved", 3],
    ]);
  });

  it("parses, serializes, and forwards Discover sort=release_asc while ignoring shortlist-only sorts", () => {
    const parsedDiscover = readUrlViewState(
      new URL("http://bookward.test/?release_status=upcoming&sort=release_asc"),
    );
    expect(parsedDiscover.view).toBe("discover");
    expect(parsedDiscover.releaseStatus).toBe("upcoming");
    expect(parsedDiscover.discoverSort).toBe("release_asc");

    const parsedInvalidDiscoverSort = readUrlViewState(
      new URL("http://bookward.test/?sort=oldest_saved"),
    );
    expect(parsedInvalidDiscoverSort.discoverSort).toBeUndefined();

    const builtDiscover = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      releaseStatus: "upcoming",
      discoverSort: "release_asc",
    });
    expect(builtDiscover.searchParams.get("release_status")).toBe("upcoming");
    expect(builtDiscover.searchParams.get("sort")).toBe("release_asc");

    const builtDefaultDiscover = buildViewUrl(builtDiscover, {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      releaseStatus: "upcoming",
      discoverSort: "score",
    });
    expect(builtDefaultDiscover.searchParams.has("sort")).toBe(false);

    const apiParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      releaseStatus: "upcoming",
      sort: "release_asc",
    });
    expect(apiParams.get("release_status")).toBe("upcoming");
    expect(apiParams.get("sort")).toBe("release_asc");

    const defaultApiParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      sort: "score",
    });
    expect(defaultApiParams.has("sort")).toBe(false);
  });

  it("parses, serializes, and forwards Discover sort=contrast and drops contrast when combined with similarity anchors", () => {
    const parsedContrast = readUrlViewState(
      new URL("http://bookward.test/?length=short&sort=contrast"),
    );
    expect(parsedContrast.view).toBe("discover");
    expect(parsedContrast.length).toBe("short");
    expect(parsedContrast.discoverSort).toBe("contrast");

    const parsedConflict = readUrlViewState(
      new URL("http://bookward.test/?similar_to_read=42&sort=contrast"),
    );
    expect(parsedConflict.similarToRead).toBe(42);
    expect(parsedConflict.discoverSort).toBeUndefined();

    const parsedShortlistContrast = readUrlViewState(
      new URL("http://bookward.test/?view=saved&sort=contrast"),
    );
    expect(parsedShortlistContrast.shortlistSort).toBeUndefined();

    const builtContrast = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSort: "contrast",
    });
    expect(builtContrast.searchParams.get("sort")).toBe("contrast");

    const apiParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      sort: "contrast",
    });
    expect(apiParams.get("sort")).toBe("contrast");
  });

  it("parses, serializes, and forwards Discover sort=neutral while ignoring it on Shortlist", () => {
    const parsedNeutral = readUrlViewState(
      new URL("http://bookward.test/?q=gift&sort=neutral"),
    );
    expect(parsedNeutral.view).toBe("discover");
    expect(parsedNeutral.searchQuery).toBe("gift");
    expect(parsedNeutral.discoverSort).toBe("neutral");

    const parsedShortlistNeutral = readUrlViewState(
      new URL("http://bookward.test/?view=saved&sort=neutral"),
    );
    expect(parsedShortlistNeutral.shortlistSort).toBeUndefined();

    const builtNeutral = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      searchQuery: "gift",
      discoverSort: "neutral",
    });
    expect(builtNeutral.searchParams.get("q")).toBe("gift");
    expect(builtNeutral.searchParams.get("sort")).toBe("neutral");

    const apiParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      search: "gift",
      sort: "neutral",
    });
    expect(apiParams.get("search")).toBe("gift");
    expect(apiParams.get("sort")).toBe("neutral");

    const neutralFilterKey = buildDiscoverFilterKey({
      search: "gift",
      sortKey: "neutral",
    });
    const defaultFilterKey = buildDiscoverFilterKey({
      search: "gift",
      sortKey: "",
    });
    expect(neutralFilterKey).not.toBe(defaultFilterKey);
  });

  it("preserves both searchMode=semantic and sort=release_asc across Discover filter keys, URLs, and paginated query params", () => {
    const literalReleaseKey = buildDiscoverFilterKey({
      search: "cozy space",
      searchMode: "literal",
      sortKey: "release_asc",
    });
    const semanticScoreKey = buildDiscoverFilterKey({
      search: "cozy space",
      searchMode: "semantic",
      sortKey: "",
    });
    const semanticReleaseKey = buildDiscoverFilterKey({
      search: "cozy space",
      searchMode: "semantic",
      sortKey: "release_asc",
    });
    expect(semanticReleaseKey).not.toBe(literalReleaseKey);
    expect(semanticReleaseKey).not.toBe(semanticScoreKey);

    const parsed = readUrlViewState(
      new URL(
        "http://bookward.test/?q=cozy+space&search_mode=semantic&sort=release_asc",
      ),
    );
    expect(parsed.view).toBe("discover");
    expect(parsed.searchQuery).toBe("cozy space");
    expect(parsed.searchMode).toBe("semantic");
    expect(parsed.discoverSort).toBe("release_asc");

    const built = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      searchQuery: "cozy space",
      searchMode: "semantic",
      discoverSort: "release_asc",
    });
    expect(built.searchParams.get("q")).toBe("cozy space");
    expect(built.searchParams.get("search_mode")).toBe("semantic");
    expect(built.searchParams.get("sort")).toBe("release_asc");

    const page2Params = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 8,
      offset: 8,
      search: "cozy space",
      searchMode: "semantic",
      sort: "release_asc",
    });
    expect(page2Params.get("search")).toBe("cozy space");
    expect(page2Params.get("search_mode")).toBe("semantic");
    expect(page2Params.get("sort")).toBe("release_asc");
    expect(page2Params.get("limit")).toBe("8");
    expect(page2Params.get("offset")).toBe("8");
  });

  it("includes ownedOnly and bookFormat in buildDiscoverFilterKey and buildRecommendationsSearchParams", () => {
    const baseKey = buildDiscoverFilterKey({
      search: "atmospheric mystery",
      searchMode: "semantic",
    });
    const ownedKey = buildDiscoverFilterKey({
      search: "atmospheric mystery",
      searchMode: "semantic",
      ownedOnly: true,
    });
    const audiobookKey = buildDiscoverFilterKey({
      search: "atmospheric mystery",
      searchMode: "semantic",
      bookFormat: "audiobook",
    });
    const ownedAudiobookKey = buildDiscoverFilterKey({
      search: "atmospheric mystery",
      searchMode: "semantic",
      ownedOnly: true,
      bookFormat: "audiobook",
    });
    const printKey = buildDiscoverFilterKey({
      search: "atmospheric mystery",
      searchMode: "semantic",
      ownedOnly: true,
      bookFormat: "print",
    });

    expect(ownedKey).not.toBe(baseKey);
    expect(audiobookKey).not.toBe(baseKey);
    expect(ownedAudiobookKey).not.toBe(ownedKey);
    expect(ownedAudiobookKey).not.toBe(audiobookKey);
    expect(printKey).not.toBe(ownedAudiobookKey);
    expect(
      buildDiscoverFilterKey({
        search: "atmospheric mystery",
        searchMode: "semantic",
        ownedOnly: false,
        bookFormat: "",
      }),
    ).toBe(baseKey);
    expect(
      buildDiscoverFilterKey({
        search: "atmospheric mystery",
        searchMode: "semantic",
        bookFormat: "AUDIOBOOK",
      }),
    ).toBe(audiobookKey);

    const filteredParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 24,
      offset: 24,
      search: "atmospheric mystery",
      searchMode: "semantic",
      ownedOnly: true,
      bookFormat: "audiobook",
    });
    expect(filteredParams.get("status")).toBe("saved");
    expect(filteredParams.get("limit")).toBe("24");
    expect(filteredParams.get("offset")).toBe("24");
    expect(filteredParams.get("search")).toBe("atmospheric mystery");
    expect(filteredParams.get("search_mode")).toBe("semantic");
    expect(filteredParams.get("owned_only")).toBe("true");
    expect(filteredParams.get("book_format")).toBe("audiobook");

    const defaultParams = buildRecommendationsSearchParams({
      status: "saved",
      limit: 24,
      offset: 0,
      search: "atmospheric mystery",
      searchMode: "semantic",
      ownedOnly: false,
      bookFormat: "invalid-format",
    });
    expect(defaultParams.has("owned_only")).toBe(false);
    expect(defaultParams.has("book_format")).toBe(false);
  });

  it("reconciles off-page Shortlist removals by decrementing workspaceShortlistCount when saved is unhydrated and invalidating saved when hydrated", () => {
    const applied = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: [],
        serverDecisions: [],
        digestReviewBooks: [],
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 201, status: "recommended" }],
    );
    expect(applied.unknownBookIds).toEqual([201]);

    // Unhydrated saved slice: decrements workspaceShortlistCount and invalidates hydrated discover.
    const unhydratedResult = reconcileUnknownBookDeltas({
      unknownBookIds: applied.unknownBookIds,
      updates: [{ id: 201, status: "recommended" }],
      previousStatuses: new Map([[201, "saved"]]),
      hydratedSlices: {
        discover: true,
        saved: false,
        decisions: true,
        history: false,
      },
      workspaceShortlistCount: 1,
      shortlistTotalCount: 1,
      reconcileShortlistAdditions: false,
    });
    expect(unhydratedResult.changed).toBe(true);
    expect(unhydratedResult.workspaceShortlistCount).toBe(0);
    expect(unhydratedResult.shouldResetBaselineShortlistIds).toBe(false);
    expect(unhydratedResult.hydratedSlices).toEqual({
      discover: false,
      saved: false,
      decisions: true,
      history: false,
    });
    expect(
      computeShortlistTotalCount({
        hydratedSaved: unhydratedResult.hydratedSlices.saved,
        serverShortlistCount: unhydratedResult.workspaceShortlistCount,
        baselineShortlistIds: new Set(),
        effectiveBooks: [],
      }),
    ).toBe(0);

    // Clamps at zero when workspaceShortlistCount is already 0.
    const clampedResult = reconcileUnknownBookDeltas({
      unknownBookIds: [201],
      updates: [{ id: 201, status: "new" }],
      previousStatuses: new Map([[201, "imported"]]),
      hydratedSlices: {
        discover: true,
        saved: false,
        decisions: true,
        history: false,
      },
      workspaceShortlistCount: 0,
      shortlistTotalCount: 0,
      reconcileShortlistAdditions: false,
    });
    expect(clampedResult.workspaceShortlistCount).toBe(0);
    expect(clampedResult.hydratedSlices.discover).toBe(true);
    expect(clampedResult.hydratedSlices.decisions).toBe(true);

    // Hydrated saved slice: invalidates hydratedSlices.saved and flags baseline reset.
    const hydratedResult = reconcileUnknownBookDeltas({
      unknownBookIds: [201],
      updates: [{ id: 201, status: "recommended" }],
      previousStatuses: new Map([[201, "saved"]]),
      hydratedSlices: {
        discover: true,
        saved: true,
        decisions: true,
        history: false,
      },
      workspaceShortlistCount: 3,
      shortlistTotalCount: 3,
      reconcileShortlistAdditions: false,
    });
    expect(hydratedResult.changed).toBe(true);
    expect(hydratedResult.hydratedSlices).toEqual({
      discover: false,
      saved: false,
      decisions: true,
      history: false,
    });
    expect(hydratedResult.workspaceShortlistCount).toBe(2);
    expect(hydratedResult.shouldResetBaselineShortlistIds).toBe(true);
  });

  it("invalidates discover and decisions slices for off-page Restore, Pass, Maybe later, and Shortlist transitions", () => {
    const allHydrated = {
      discover: true,
      saved: true,
      decisions: true,
      history: true,
    };

    // Off-page Restore from Past Decisions -> Discover invalidates both discover and decisions.
    const restored = reconcileUnknownBookDeltas({
      unknownBookIds: [401],
      updates: [{ id: 401, status: "recommended" }],
      previousStatuses: new Map([[401, "maybe_later"]]),
      hydratedSlices: allHydrated,
      workspaceShortlistCount: 2,
      shortlistTotalCount: 2,
      reconcileShortlistAdditions: false,
    });
    expect(restored.changed).toBe(true);
    expect(restored.hydratedSlices).toEqual({
      discover: false,
      saved: true,
      decisions: false,
      history: true,
    });
    expect(restored.workspaceShortlistCount).toBe(2);

    // Off-page Pass from Discover -> Past Decisions invalidates both discover and decisions.
    const passed = reconcileUnknownBookDeltas({
      unknownBookIds: [301],
      updates: [{ id: 301, status: "rejected" }],
      previousStatuses: new Map([[301, "recommended"]]),
      hydratedSlices: allHydrated,
      workspaceShortlistCount: 2,
      shortlistTotalCount: 2,
      reconcileShortlistAdditions: false,
    });
    expect(passed.changed).toBe(true);
    expect(passed.hydratedSlices).toEqual({
      discover: false,
      saved: true,
      decisions: false,
      history: true,
    });

    // Off-page Maybe later from Discover -> Past Decisions invalidates both discover and decisions.
    const deferred = reconcileUnknownBookDeltas({
      unknownBookIds: [301],
      updates: [{ id: 301, status: "maybe_later" }],
      previousStatuses: new Map([[301, "recommended"]]),
      hydratedSlices: allHydrated,
      workspaceShortlistCount: 2,
      shortlistTotalCount: 2,
      reconcileShortlistAdditions: false,
    });
    expect(deferred.changed).toBe(true);
    expect(deferred.hydratedSlices).toEqual({
      discover: false,
      saved: true,
      decisions: false,
      history: true,
    });

    // Off-page Shortlist from Past Decisions (dnf) invalidates decisions without double-counting additions when reconcileShortlistAdditions is false.
    const savedFromDnf = reconcileUnknownBookDeltas({
      unknownBookIds: [402],
      updates: [{ id: 402, status: "saved" }],
      previousStatuses: new Map([[402, "dnf"]]),
      hydratedSlices: allHydrated,
      workspaceShortlistCount: 2,
      shortlistTotalCount: 2,
      reconcileShortlistAdditions: false,
    });
    expect(savedFromDnf.changed).toBe(true);
    expect(savedFromDnf.hydratedSlices).toEqual({
      discover: true,
      saved: true,
      decisions: false,
      history: true,
    });
    expect(savedFromDnf.workspaceShortlistCount).toBe(2);

    // No-op when unknownBookIds is empty.
    const noop = reconcileUnknownBookDeltas({
      unknownBookIds: [],
      updates: [{ id: 301, status: "rejected" }],
      previousStatuses: new Map([[301, "recommended"]]),
      hydratedSlices: allHydrated,
      workspaceShortlistCount: 2,
      shortlistTotalCount: 2,
      reconcileShortlistAdditions: false,
    });
    expect(noop.changed).toBe(false);
    expect(noop.hydratedSlices).toBe(allHydrated);
  });

  it("strips check_isbn and check_q in buildViewUrl, navigation controller transitions, Back popstate, and workspace reloads while preserving initial deep-link resolution", () => {
    const isbnDeepLink = new URL(
      "http://bookward.test/?view=sources&check_isbn=9780441172719",
    );
    const bareQueryDeepLink = new URL("http://bookward.test/?check_q=Dune");
    const emptyParamsUrl = new URL(
      "http://bookward.test/?view=sources&check_isbn=&check_q=%20%20",
    );

    // Initial deep-link resolution remains unchanged.
    expect(readUrlViewState(isbnDeepLink).view).toBe("sources");
    expect(readUrlViewState(bareQueryDeepLink).view).toBe("sources");

    // buildViewUrl strips check_isbn and check_q for Discover and every other tab.
    for (const sourceUrl of [isbnDeepLink, bareQueryDeepLink, emptyParamsUrl]) {
      const discoverUrl = buildViewUrl(sourceUrl, { view: "discover" });
      expect(discoverUrl.pathname + discoverUrl.search).toBe("/");
      expect(discoverUrl.searchParams.has("check_isbn")).toBe(false);
      expect(discoverUrl.searchParams.has("check_q")).toBe(false);
      expect(readUrlViewState(discoverUrl).view).toBe("discover");

      for (const view of ["sources", "saved", "decisions", "settings"] as const) {
        const built = buildViewUrl(sourceUrl, { view });
        expect(built.searchParams.get("view")).toBe(view);
        expect(built.searchParams.has("check_isbn")).toBe(false);
        expect(built.searchParams.has("check_q")).toBe(false);
        expect(readUrlViewState(built).view).toBe(view);
      }
    }

    // Navigation controller: go("discover") and Back popstate stay on Discover.
    for (const initialUrl of [isbnDeepLink, bareQueryDeepLink]) {
      const historyStack: URL[] = [new URL(initialUrl.href)];
      let historyIndex = 0;
      let state: {
        view: View;
        decisionFilter: DecisionFilter;
        digestMode: boolean;
      } = {
        view: readUrlViewState(initialUrl).view,
        decisionFilter: "all",
        digestMode: false,
      };

      const controller = createUrlNavigationController({
        getState: () => ({ ...state }),
        setState: (patch) => {
          state = { ...state, ...patch };
        },
        getDigestReviewRequested: () => false,
        getCurrentLocationUrl: () => new URL(historyStack[historyIndex].href),
        pushUrl: (nextUrl) => {
          historyStack.splice(historyIndex + 1);
          historyStack.push(new URL(nextUrl.href));
          historyIndex = historyStack.length - 1;
          // Mirror SvelteKit shallow pushState $effect calling syncFromUrl.
          controller.syncFromUrl(new URL(historyStack[historyIndex].href));
        },
      });

      expect(state.view).toBe("sources");

      controller.go("discover");
      expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe("/");
      expect(historyStack[historyIndex].searchParams.has("check_isbn")).toBe(false);
      expect(historyStack[historyIndex].searchParams.has("check_q")).toBe(false);
      expect(state.view).toBe("discover");

      // Navigate forward to Shortlist, then press Back to Discover.
      controller.go("saved");
      expect(state.view).toBe("saved");
      expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe(
        "/?view=saved",
      );

      historyIndex -= 1;
      controller.syncFromUrl(new URL(historyStack[historyIndex].href));
      expect(historyStack[historyIndex].pathname + historyStack[historyIndex].search).toBe("/");
      expect(state.view).toBe("discover");
    }

    // Workspace reload URLs drop stale check_isbn and check_q for both Sources and Discover.
    const sourcesReload = buildActiveWorkspaceReloadUrl({
      baseUrl: isbnDeepLink,
      activeView: "sources",
      decisionFilter: "all",
      digestMode: false,
    });
    expect(sourcesReload.pathname + sourcesReload.search).toBe("/?view=sources");
    expect(sourcesReload.searchParams.has("check_isbn")).toBe(false);
    expect(sourcesReload.searchParams.has("check_q")).toBe(false);

    const discoverReload = buildActiveWorkspaceReloadUrl({
      baseUrl: bareQueryDeepLink,
      activeView: "discover",
      decisionFilter: "all",
      digestMode: false,
    });
    expect(discoverReload.pathname + discoverReload.search).toBe("/");
    expect(discoverReload.searchParams.has("check_isbn")).toBe(false);
    expect(discoverReload.searchParams.has("check_q")).toBe(false);
    expect(readUrlViewState(discoverReload).view).toBe("discover");
  });
});

describe("award filter URL state", () => {
  it("survives a workspace reload and is restored by history navigation", () => {
    const url = buildActiveWorkspaceReloadUrl({
      baseUrl: new URL("http://bookward.test/"),
      activeView: "discover",
      decisionFilter: "all",
      digestMode: false,
      award: "Booker",
      honorLevel: "winner",
    });
    expect(url.searchParams.get("award")).toBe("Booker");
    expect(url.searchParams.get("honor_level")).toBe("winner");

    const patches: Record<string, unknown> = {};
    const controller = createUrlNavigationController({
      getState: () => ({
        view: "discover",
        decisionFilter: "all",
        digestMode: false,
        discoverSourceId: null,
        similarToRead: null,
        discoverAward: "",
        discoverHonorLevel: "",
      }),
      setState: (patch) => Object.assign(patches, patch),
      getCurrentLocationUrl: () => url,
      pushUrl: () => {},
      getDigestReviewRequested: () => false,
    });
    controller.syncFromUrl(url);
    expect(patches).toMatchObject({
      discoverAward: "Booker",
      discoverHonorLevel: "winner",
    });
  });
});

describe("mood, pace, and strictness URL persistence and navigation", () => {
  it("round-trips moods, pace, and non-default strictness for both Discover and Saved and strips them on non-filterable views", () => {
    const discoverUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      moods: ["tense", "dark", "tense"],
      pace: "fast",
      moodStrictness: "exact",
    });
    expect(discoverUrl.pathname + discoverUrl.search).toBe(
      "/?mood=dark&mood=tense&pace=fast&mood_strictness=exact",
    );
    expect(readUrlViewState(discoverUrl)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      moods: ["dark", "tense"],
      pace: "fast",
      moodStrictness: "exact",
    });

    const savedUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      moods: ["hopeful"],
      pace: "slow",
      moodStrictness: "balanced",
    });
    expect(savedUrl.pathname + savedUrl.search).toBe(
      "/?view=saved&mood=hopeful&pace=slow&mood_strictness=balanced",
    );
    expect(readUrlViewState(savedUrl)).toEqual({
      view: "saved",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      moods: ["hopeful"],
      pace: "slow",
      moodStrictness: "balanced",
    });

    // Default flexible strictness is omitted from the URL and readUrlViewState output.
    const defaultStrictnessUrl = buildViewUrl(discoverUrl, {
      view: "discover",
      moods: ["dark"],
      pace: "",
      moodStrictness: "flexible",
    });
    expect(defaultStrictnessUrl.pathname + defaultStrictnessUrl.search).toBe(
      "/?mood=dark",
    );
    expect(readUrlViewState(defaultStrictnessUrl)).toEqual({
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      moods: ["dark"],
    });

    // Digest mode and non-filterable views strip mood, pace, and mood_strictness.
    const digestUrl = buildViewUrl(discoverUrl, {
      view: "discover",
      digestMode: true,
      moods: ["dark"],
      pace: "fast",
      moodStrictness: "exact",
    });
    expect(digestUrl.pathname + digestUrl.search).toBe(
      "/?view=discover&digest=1",
    );
    expect(
      readUrlViewState(
        new URL(
          "http://bookward.test/?view=decisions&mood=dark&pace=fast&mood_strictness=exact",
        ),
      ),
    ).toEqual({
      view: "decisions",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
    });

    // Workspace reload URL preserves moods, pace, and strictness on both views.
    const discoverReload = buildActiveWorkspaceReloadUrl({
      baseUrl: new URL("http://bookward.test/"),
      activeView: "discover",
      decisionFilter: "all",
      digestMode: false,
      moods: ["dark"],
      pace: "slow",
      moodStrictness: "exact",
    });
    expect(discoverReload.pathname + discoverReload.search).toBe(
      "/?mood=dark&pace=slow&mood_strictness=exact",
    );
    const savedReload = buildActiveWorkspaceReloadUrl({
      baseUrl: new URL("http://bookward.test/"),
      activeView: "saved",
      decisionFilter: "all",
      digestMode: false,
      moods: ["funny"],
      pace: "fast",
      moodStrictness: "balanced",
    });
    expect(savedReload.pathname + savedReload.search).toBe(
      "/?view=saved&mood=funny&pace=fast&mood_strictness=balanced",
    );
  });

  it("keeps Discover and Saved mood/pace/strictness independent across view switching, back/forward, source selection, and goHome", () => {
    const state: UrlViewState = {
      view: "discover",
      decisionFilter: "all",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
      similarToList: null,
      discoverMoods: ["dark", "tense"],
      discoverPace: "fast",
      discoverMoodStrictness: "exact",
      savedMoods: ["hopeful"],
      savedPace: "slow",
      savedMoodStrictness: "balanced",
    };
    let currentUrl = new URL(
      "http://bookward.test/?mood=dark&mood=tense&pace=fast&mood_strictness=exact",
    );
    const pushedUrls: string[] = [];

    const controller = createUrlNavigationController({
      getState: () => state,
      setState: (patch) => {
        if (patch.view !== undefined) state.view = patch.view;
        if (patch.decisionFilter !== undefined) {
          state.decisionFilter = patch.decisionFilter;
        }
        if (patch.digestMode !== undefined) state.digestMode = patch.digestMode;
        if (patch.discoverSourceId !== undefined) {
          state.discoverSourceId = patch.discoverSourceId;
        }
        if (patch.similarToRead !== undefined) {
          state.similarToRead = patch.similarToRead;
        }
        if (patch.similarToCandidate !== undefined) {
          state.similarToCandidate = patch.similarToCandidate;
        }
        if (patch.similarToList !== undefined) {
          state.similarToList = patch.similarToList;
        }
        if (patch.discoverMoods !== undefined) {
          state.discoverMoods = [...patch.discoverMoods];
        }
        if (patch.savedMoods !== undefined) {
          state.savedMoods = [...patch.savedMoods];
        }
        if (patch.discoverPace !== undefined) {
          state.discoverPace = patch.discoverPace;
        }
        if (patch.savedPace !== undefined) {
          state.savedPace = patch.savedPace;
        }
        if (patch.discoverMoodStrictness !== undefined) {
          state.discoverMoodStrictness = patch.discoverMoodStrictness;
        }
        if (patch.savedMoodStrictness !== undefined) {
          state.savedMoodStrictness = patch.savedMoodStrictness;
        }
      },
      getCurrentLocationUrl: () => currentUrl,
      pushUrl: (url) => {
        currentUrl = url;
        pushedUrls.push(url.pathname + url.search);
      },
      getDigestReviewRequested: () => false,
    });

    // Selecting a Discover source preserves Discover mood/pace/strictness in URL.
    controller.selectDiscoverSource(7);
    expect(pushedUrls.at(-1)).toBe(
      "/?source=7&mood=dark&mood=tense&pace=fast&mood_strictness=exact",
    );

    // Selecting a Similar filter also preserves Discover mood/pace/strictness in URL.
    controller.selectDiscoverSimilar({ entityType: "read", entityId: 42 });
    expect(pushedUrls.at(-1)).toBe(
      "/?source=7&similar_to_read=42&mood=dark&mood=tense&pace=fast&mood_strictness=exact",
    );

    // Switching to Saved writes Saved's independent filters without leaking Discover's.
    controller.go("saved");
    expect(pushedUrls.at(-1)).toBe(
      "/?view=saved&mood=hopeful&pace=slow&mood_strictness=balanced",
    );
    expect(state.discoverMoods).toEqual(["dark", "tense"]);
    expect(state.discoverPace).toBe("fast");
    expect(state.discoverMoodStrictness).toBe("exact");

    // Back/forward to a Saved URL with exact strictness updates only Saved state.
    controller.syncFromUrl(
      new URL(
        "http://bookward.test/?view=saved&mood=funny&pace=medium&mood_strictness=exact",
      ),
    );
    expect(state.savedMoods).toEqual(["funny"]);
    expect(state.savedPace).toBe("medium");
    expect(state.savedMoodStrictness).toBe("exact");
    expect(state.discoverMoods).toEqual(["dark", "tense"]);
    expect(state.discoverPace).toBe("fast");
    expect(state.discoverMoodStrictness).toBe("exact");

    // Back/forward to a cleared Discover URL resets Discover only and leaves Saved intact.
    controller.syncFromUrl(new URL("http://bookward.test/"));
    expect(state.view).toBe("discover");
    expect(state.discoverMoods).toEqual([]);
    expect(state.discoverPace).toBe("");
    expect(state.discoverMoodStrictness).toBe("flexible");
    expect(state.savedMoods).toEqual(["funny"]);
    expect(state.savedPace).toBe("medium");
    expect(state.savedMoodStrictness).toBe("exact");

    // Forward back to filtered Discover URL restores Discover without touching Saved.
    controller.syncFromUrl(
      new URL(
        "http://bookward.test/?mood=mysterious&pace=slow&mood_strictness=balanced",
      ),
    );
    expect(state.discoverMoods).toEqual(["mysterious"]);
    expect(state.discoverPace).toBe("slow");
    expect(state.discoverMoodStrictness).toBe("balanced");
    expect(state.savedMoods).toEqual(["funny"]);
    expect(state.savedPace).toBe("medium");
    expect(state.savedMoodStrictness).toBe("exact");

    // goHome clears Discover mood/pace/strictness and leaves Saved untouched.
    controller.goHome();
    expect(pushedUrls.at(-1)).toBe("/");
    expect(state.discoverMoods).toEqual([]);
    expect(state.discoverPace).toBe("");
    expect(state.discoverMoodStrictness).toBe("flexible");
    expect(state.savedMoods).toEqual(["funny"]);
    expect(state.savedPace).toBe("medium");
    expect(state.savedMoodStrictness).toBe("exact");
  });

  it("round-trips Shortlist challenge query param and serializes challenge in recommendations search params", () => {
    const savedUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      challengeFilter: "12",
    });
    expect(savedUrl.toString()).toBe("http://bookward.test/?view=saved&challenge=12");

    const parsedSaved = readUrlViewState(savedUrl);
    expect(parsedSaved.view).toBe("saved");
    expect(parsedSaved.challengeFilter).toBe("12");

    const anyUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      challengeFilter: "any",
    });
    expect(anyUrl.toString()).toBe("http://bookward.test/?view=saved&challenge=any");
    expect(readUrlViewState(anyUrl).challengeFilter).toBe("any");

    // Discover view omits challenge param
    const discoverUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      challengeFilter: "any",
    });
    expect(discoverUrl.searchParams.has("challenge")).toBe(false);
    expect(
      readUrlViewState(new URL("http://bookward.test/?view=discover&challenge=any"))
        .challengeFilter,
    ).toBeUndefined();

    // Recommendations API query params include challenge when present
    expect(
      buildRecommendationsSearchParams({
        status: "saved",
        limit: 24,
        offset: 0,
        challenge: "none",
      }).toString(),
    ).toBe("status=saved&limit=24&offset=0&challenge=none");
  });

  it("round-trips single and repeated genre params in URLs, filter keys, and recommendations queries", () => {
    const singleUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      genres: ["group:Fantasy"],
    });
    expect(singleUrl.searchParams.getAll("genre")).toEqual(["group:Fantasy"]);
    const singleState = readUrlViewState(singleUrl);
    expect(singleState.genre).toBe("group:Fantasy");
    expect(singleState.genres).toEqual(["group:Fantasy"]);

    const multiDiscoverUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      genres: ["group:Fantasy", "group:Mystery & thriller", "group:fantasy"],
    });
    expect(multiDiscoverUrl.searchParams.getAll("genre")).toEqual([
      "group:Fantasy",
      "group:Mystery & thriller",
    ]);
    const multiDiscoverState = readUrlViewState(multiDiscoverUrl);
    expect(multiDiscoverState.genre).toBe("group:Fantasy");
    expect(multiDiscoverState.genres).toEqual([
      "group:Fantasy",
      "group:Mystery & thriller",
    ]);

    const multiSavedUrl = buildViewUrl(new URL("http://bookward.test/"), {
      view: "saved",
      genres: ["group:Science fiction", "group:Horror"],
    });
    expect(multiSavedUrl.searchParams.getAll("genre")).toEqual([
      "group:Science fiction",
      "group:Horror",
    ]);
    expect(readUrlViewState(multiSavedUrl).genres).toEqual([
      "group:Science fiction",
      "group:Horror",
    ]);

    // Filter keys are order-independent and case-insensitive for included genres
    expect(
      buildDiscoverFilterKey({
        genres: ["group:Mystery & thriller", "group:Fantasy"],
      }),
    ).toBe(
      buildDiscoverFilterKey({
        genres: ["group:fantasy", "group:mystery & thriller"],
      }),
    );

    // Recommendations API search params forward each genre as a repeated query parameter
    const apiParams = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      genres: ["group:Fantasy", "group:Mystery & thriller", "group:fantasy"],
    });
    expect(apiParams.getAll("genre")).toEqual([
      "group:Fantasy",
      "group:Mystery & thriller",
    ]);
  });
});
