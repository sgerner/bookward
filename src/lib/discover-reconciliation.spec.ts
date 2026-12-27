import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parse } from "svelte/compiler";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createDiscoverSessionController,
  mergeDiscoverPaginationSlice,
  overlayDigestRunIds,
  reconcileDiscoverMutedAuthors,
  reconcileDiscoverWorkspaceReload,
  replaceRecommendedWorkspaceBooks,
  resolveLibrarrDownloadReconciliation,
  type DiscoverRunRetryMode,
  type DiscoverSessionContext,
  type DiscoverSessionSlices,
  type ReconcilableBook,
} from "./discover-reconciliation.js";
import {
  applyBookStatusDeltas,
  applyReadHistoryDelta,
  type BookStatusDelta,
  type WorkspaceBookSlices,
} from "./page-state.js";
import { buildMutedAuthorKeySet } from "./muted-authors.js";
import { createMarkReadSubmit } from "./mark-read-form-action.js";
import {
  createPendingActionSubmit,
  createUndoDecisionSubmit,
  type ActionResultLike,
  type OptimisticChange,
} from "./reader-form-actions.js";
import { actions, load } from "../routes/+page.server.js";
import {
  buildEngineOverviewPath,
  mapOverviewSlicePayload,
} from "./server/overview.js";
import { GET as getRecommendationsPage } from "../routes/api/recommendations/+server.js";

type TestBook = ReconcilableBook & {
  title: string;
  author: string;
  genres?: string[];
  defer_until?: string | null;
};

type Deferred<T> = {
  promise: Promise<T>;
  resolve: (value: T | PromiseLike<T>) => void;
  reject: (reason?: unknown) => void;
};

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeBook(
  id: number,
  status = "recommended",
  runId?: string,
  score = 95 - (id % 20),
): TestBook {
  return {
    id,
    title: `Book ${id}`,
    author: `Author ${id}`,
    status,
    score,
    ...(runId !== undefined ? { recommendation_run_id: runId } : {}),
  };
}

function makeRawEngineBook(
  id: number,
  status = "recommended",
  runId?: string,
): Record<string, unknown> {
  return {
    id,
    title: `Book ${id}`,
    author: `Author ${id}`,
    description: `Synopsis ${id}`,
    cover_url: `https://covers.example/${id}.jpg`,
    source_url: `https://books.example/${id}`,
    source_id: 1,
    release_date: "2026-11-15",
    date_kind: "day",
    genres: id % 2 === 0 ? ["Science Fiction"] : ["Fantasy"],
    score: 95 - (id % 20),
    metadata_confidence: 0.9,
    explanation: ["Matches rated books"],
    status,
    normalized_key: `book-${id}::author-${id}`,
    created_at: "2026-10-01 00:00:00",
    updated_at: "2026-10-02 00:00:00",
    isbn13: String(9780000000000 + id),
    isbn10: String(1000000000 + id).slice(0, 10),
    score_batch_id: "batch-1",
    source_name: "Built-in",
    quality_work_id: `/works/OL${id}W`,
    quality_provider: "openlibrary",
    quality_isbn13: String(9780000000000 + id),
    quality_isbn10: String(1000000000 + id).slice(0, 10),
    ...(runId ? { recommendation_run_id: runId } : {}),
  };
}

function collectActionForms(
  node: unknown,
): Array<{ action: string; start: number; end: number }> {
  if (!node || typeof node !== "object") return [];
  const record = node as Record<string, unknown>;
  const found: Array<{ action: string; start: number; end: number }> = [];

  if (record.type === "RegularElement" && record.name === "form") {
    const attributes = record.attributes as Array<{
      type: string;
      name?: string;
      value?: Array<{ data?: string }>;
    }>;
    const actionAttr = attributes.find(
      (attr) => attr.type === "Attribute" && attr.name === "action",
    );
    const action =
      actionAttr?.value?.map((part) => part.data ?? "").join("") ?? "";
    if (action) {
      found.push({
        action,
        start: record.start as number,
        end: record.end as number,
      });
    }
  }

  for (const value of Object.values(record)) {
    if (Array.isArray(value)) {
      for (const child of value) found.push(...collectActionForms(child));
    } else if (value && typeof value === "object") {
      found.push(...collectActionForms(value));
    }
  }
  return found;
}

function createSessionHarness(options: {
  profileId?: string;
  activeView?: string;
  ssrRunId?: string;
  workspaceBooks?: TestBook[];
  workspaceShortlistBooks?: TestBook[];
  workspaceDecisions?: TestBook[];
  workspaceDigestBooks?: TestBook[];
  unfilteredDiscoverHasMore?: boolean;
  pageSize?: number;
  initialLimit?: number;
  activeFilterMatcher?: (book: TestBook) => boolean;
  fetchFn: typeof fetch;
}) {
  const pageSize = options.pageSize ?? 8;
  const state = {
    profileId: options.profileId ?? "profile-a",
    activeView: options.activeView ?? "discover",
    search: "",
    genre: "",
    sourceId: null as number | null,
    digestRequested: false,
    ssrRunId: options.ssrRunId ?? "",
    workspaceBooks: [...(options.workspaceBooks ?? [])],
    workspaceShortlistBooks:
      options.workspaceShortlistBooks !== undefined
        ? [...options.workspaceShortlistBooks]
        : undefined,
    workspaceDecisions: [...(options.workspaceDecisions ?? [])],
    workspaceDigestBooks: options.workspaceDigestBooks
      ? [...options.workspaceDigestBooks]
      : undefined,
    additionalDiscoverBooks: [] as TestBook[],
    additionalDecisionBooks: [] as TestBook[],
    filteredDiscoverBooks: [] as TestBook[],
    queriedDecisionBooks: [] as TestBook[],
    detachedBooks: new Map<number, TestBook>(),
    bookStatusOverrides: {} as Record<number, string>,
    pendingOverrideIds: new Set<number>(),
    unfilteredDiscoverOffset: (options.workspaceBooks ?? []).filter(
      (book) => book.status === "recommended",
    ).length,
    unfilteredDiscoverHasMore: options.unfilteredDiscoverHasMore ?? false,
    filteredDiscoverOffset: 0,
    filteredDiscoverHasMore: false,
    filteredDiscoverLoadedKey: "",
    filteredDiscoverPending: false,
    unfilteredDecisionOffset: 0,
    queriedDecisionOffset: 0,
    discoverVisibleCount: pageSize,
    activeRunIdOverride: null as string | null,
    discoverSessionInitializedOverride: Boolean(options.ssrRunId),
    discoverSessionStarting: false,
    discoverLoading: false,
    discoverLoadError: "",
    discoverRunRetryMode: "none" as DiscoverRunRetryMode,
    recommendationsImmediate: false,
    queriedDecisionApiStatus: "decisions" as
      | "decisions"
      | "rejected"
      | "waiting",
    hasLoadedQueriedDecisions: false,
    history: [] as Array<{
      id: number;
      title: string;
      author: string;
      rating: number | null;
      source: string;
      read_at: string | null;
      created_at: string;
    }>,
    readCount: 5,
    undoSnapshots: new Map<number, TestBook>(),
  };

  const hasActiveFilter = () =>
    Boolean(state.search.trim() || state.genre.trim() || state.sourceId !== null);
  const activeFilterKey = () =>
    state.sourceId !== null
      ? `${state.search.trim().toLowerCase()}::${state.genre.trim().toLowerCase()}::${state.sourceId}`
      : `${state.search.trim().toLowerCase()}::${state.genre.trim().toLowerCase()}`;

  const getDiscoverViewBooks = (): TestBook[] => {
    if (hasActiveFilter()) {
      if (state.filteredDiscoverLoadedKey === activeFilterKey()) {
        return state.filteredDiscoverBooks.filter(
          (book) =>
            (state.bookStatusOverrides[book.id] ?? book.status) ===
            "recommended",
        );
      }
      return [];
    }
    const seen = new Set<number>();
    const combined: TestBook[] = [];
    for (const book of [
      ...state.workspaceBooks,
      ...state.additionalDiscoverBooks,
    ]) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      if (
        (state.bookStatusOverrides[book.id] ?? book.status) === "recommended"
      ) {
        combined.push(book);
      }
    }
    return combined;
  };

  let refreshReadyTasks: Array<Promise<unknown>> = [];
  const controller = createDiscoverSessionController<TestBook>({
    pageSize,
    initialLimit: options.initialLimit ?? 24,
    fetchFn: options.fetchFn,
    onRefreshReady: () => {
      state.undoSnapshots.clear();
      if (hasActiveFilter()) {
        const task = controller.reloadFiltered();
        refreshReadyTasks.push(task);
      }
    },
    getContext: (): DiscoverSessionContext => ({
      profileId: state.profileId,
      headers: { "x-bookward-profile": state.profileId },
      activeView: state.activeView,
      hasActiveFilter: hasActiveFilter(),
      activeFilterKey: activeFilterKey(),
      search: state.search,
      genre: state.genre,
      sourceId: state.sourceId,
      digestRequested: state.digestRequested,
      ssrRunId: state.ssrRunId,
    }),
    getSlices: (): DiscoverSessionSlices<TestBook> => ({
      workspaceBooks: state.workspaceBooks,
      ...(state.workspaceShortlistBooks !== undefined
        ? { workspaceShortlistBooks: state.workspaceShortlistBooks }
        : {}),
      workspaceDecisions: state.workspaceDecisions,
      workspaceDigestBooks: state.workspaceDigestBooks,
      additionalDiscoverBooks: state.additionalDiscoverBooks,
      additionalDecisionBooks: state.additionalDecisionBooks,
      filteredDiscoverBooks: state.filteredDiscoverBooks,
      queriedDecisionBooks: state.queriedDecisionBooks,
      detachedBooks: state.detachedBooks,
      unfilteredDiscoverOffset: state.unfilteredDiscoverOffset,
      unfilteredDiscoverHasMore: state.unfilteredDiscoverHasMore,
      filteredDiscoverOffset: state.filteredDiscoverOffset,
      filteredDiscoverHasMore: state.filteredDiscoverHasMore,
      filteredDiscoverLoadedKey: state.filteredDiscoverLoadedKey,
      unfilteredDecisionOffset: state.unfilteredDecisionOffset,
      queriedDecisionOffset: state.queriedDecisionOffset,
      discoverVisibleCount: state.discoverVisibleCount,
      discoverViewCount: getDiscoverViewBooks().length,
      activeRunIdOverride: state.activeRunIdOverride,
      discoverSessionInitializedOverride:
        state.discoverSessionInitializedOverride,
      discoverLoading: state.discoverLoading,
      filteredDiscoverPending: state.filteredDiscoverPending,
      bookStatusOverrides: state.bookStatusOverrides,
      pendingOverrideIds: state.pendingOverrideIds,
      queriedDecisionApiStatus: state.queriedDecisionApiStatus,
      hasLoadedQueriedDecisions: state.hasLoadedQueriedDecisions,
      ...(options.activeFilterMatcher
        ? { activeFilterMatcher: options.activeFilterMatcher }
        : {}),
    }),
    applyState: (patch) => {
      if (patch.workspaceBooks !== undefined) {
        state.workspaceBooks = patch.workspaceBooks;
      }
      if (patch.workspaceShortlistBooks !== undefined) {
        state.workspaceShortlistBooks = patch.workspaceShortlistBooks;
      }
      if (patch.workspaceDecisions !== undefined) {
        state.workspaceDecisions = patch.workspaceDecisions;
      }
      if ("workspaceDigestBooks" in patch) {
        state.workspaceDigestBooks = patch.workspaceDigestBooks;
      }
      if (patch.additionalDiscoverBooks !== undefined) {
        state.additionalDiscoverBooks = patch.additionalDiscoverBooks;
      }
      if (patch.additionalDecisionBooks !== undefined) {
        state.additionalDecisionBooks = patch.additionalDecisionBooks;
      }
      if (patch.filteredDiscoverBooks !== undefined) {
        state.filteredDiscoverBooks = patch.filteredDiscoverBooks;
      }
      if (patch.queriedDecisionBooks !== undefined) {
        state.queriedDecisionBooks = patch.queriedDecisionBooks;
      }
      if (patch.detachedBooks !== undefined) {
        state.detachedBooks = patch.detachedBooks;
      }
      if (patch.bookStatusOverrides !== undefined) {
        state.bookStatusOverrides = patch.bookStatusOverrides;
      }
      if (patch.unfilteredDiscoverOffset !== undefined) {
        state.unfilteredDiscoverOffset = patch.unfilteredDiscoverOffset;
      }
      if (patch.unfilteredDiscoverHasMore !== undefined) {
        state.unfilteredDiscoverHasMore = patch.unfilteredDiscoverHasMore;
      }
      if (patch.filteredDiscoverOffset !== undefined) {
        state.filteredDiscoverOffset = patch.filteredDiscoverOffset;
      }
      if (patch.filteredDiscoverHasMore !== undefined) {
        state.filteredDiscoverHasMore = patch.filteredDiscoverHasMore;
      }
      if (patch.filteredDiscoverLoadedKey !== undefined) {
        state.filteredDiscoverLoadedKey = patch.filteredDiscoverLoadedKey;
      }
      if (patch.filteredDiscoverPending !== undefined) {
        state.filteredDiscoverPending = patch.filteredDiscoverPending;
      }
      if (patch.unfilteredDecisionOffset !== undefined) {
        state.unfilteredDecisionOffset = patch.unfilteredDecisionOffset;
      }
      if (patch.queriedDecisionOffset !== undefined) {
        state.queriedDecisionOffset = patch.queriedDecisionOffset;
      }
      if (patch.discoverVisibleCount !== undefined) {
        state.discoverVisibleCount = patch.discoverVisibleCount;
      }
      if ("activeRunIdOverride" in patch) {
        state.activeRunIdOverride = patch.activeRunIdOverride ?? null;
      }
      if (patch.discoverSessionInitializedOverride !== undefined) {
        state.discoverSessionInitializedOverride =
          patch.discoverSessionInitializedOverride;
      }
      if (patch.discoverSessionStarting !== undefined) {
        state.discoverSessionStarting = patch.discoverSessionStarting;
      }
      if (patch.discoverLoading !== undefined) {
        state.discoverLoading = patch.discoverLoading;
      }
      if (patch.discoverLoadError !== undefined) {
        state.discoverLoadError = patch.discoverLoadError;
      }
      if (patch.discoverRunRetryMode !== undefined) {
        state.discoverRunRetryMode = patch.discoverRunRetryMode;
      }
      if (patch.recommendationsImmediate !== undefined) {
        state.recommendationsImmediate = patch.recommendationsImmediate;
      }
    },
  });

  const commitDeltas = (
    updates: readonly BookStatusDelta[],
    extraSnapshots?: ReadonlyMap<number, TestBook>,
  ) => {
    const snapshots = new Map<number, TestBook>(state.undoSnapshots);
    if (extraSnapshots) {
      for (const [id, book] of extraSnapshots.entries()) {
        snapshots.set(id, book);
      }
    }
    const applied = applyBookStatusDeltas(
      {
        serverBooks: state.workspaceBooks,
        ...(state.workspaceShortlistBooks !== undefined
          ? { serverShortlistBooks: state.workspaceShortlistBooks }
          : {}),
        serverDecisions: state.workspaceDecisions,
        digestReviewBooks: state.workspaceDigestBooks ?? [],
        additionalDiscoverBooks: state.additionalDiscoverBooks,
        additionalDecisionBooks: state.additionalDecisionBooks,
        filteredDiscoverBooks: state.filteredDiscoverBooks,
        queriedDecisionBooks: state.queriedDecisionBooks,
        detachedBooks: state.detachedBooks,
      },
      updates,
      {
        fallbackSnapshots: snapshots,
        queriedDecisionApiStatus: state.queriedDecisionApiStatus,
        hasLoadedQueriedDecisions: state.hasLoadedQueriedDecisions,
      },
    );
    state.workspaceBooks = applied.serverBooks;
    if (
      state.workspaceShortlistBooks !== undefined &&
      applied.serverShortlistBooks !== undefined
    ) {
      state.workspaceShortlistBooks = applied.serverShortlistBooks;
    }
    state.workspaceDecisions = applied.serverDecisions;
    if (state.workspaceDigestBooks !== undefined) {
      state.workspaceDigestBooks = applied.digestReviewBooks;
    }
    state.additionalDiscoverBooks = applied.additionalDiscoverBooks;
    state.additionalDecisionBooks = applied.additionalDecisionBooks;
    state.filteredDiscoverBooks = applied.filteredDiscoverBooks;
    state.queriedDecisionBooks = applied.queriedDecisionBooks;
    state.detachedBooks = applied.detachedBooks;
    state.unfilteredDiscoverOffset = applied.unfilteredDiscoverOffset;
    if (state.filteredDiscoverLoadedKey !== "") {
      state.filteredDiscoverOffset = applied.filteredDiscoverOffset;
    }
    controller.recordCommittedDeltas(updates, snapshots);
    const cleaned = { ...state.bookStatusOverrides };
    for (const item of updates) {
      delete cleaned[item.id];
    }
    state.bookStatusOverrides = cleaned;
  };

  const switchProfile = (next: {
    profileId: string;
    ssrRunId: string;
    books: TestBook[];
    decisions?: TestBook[];
    hasMore?: boolean;
  }) => {
    controller.resetForProfile();
    state.profileId = next.profileId;
    state.ssrRunId = next.ssrRunId;
    state.activeRunIdOverride = null;
    state.discoverSessionInitializedOverride = Boolean(next.ssrRunId);
    state.workspaceBooks = [...next.books];
    if (state.workspaceShortlistBooks !== undefined) {
      state.workspaceShortlistBooks = [];
    }
    state.workspaceDecisions = [...(next.decisions ?? [])];
    state.additionalDiscoverBooks = [];
    state.additionalDecisionBooks = [];
    state.filteredDiscoverBooks = [];
    state.queriedDecisionBooks = [];
    state.detachedBooks = new Map();
    state.bookStatusOverrides = {};
    state.pendingOverrideIds = new Set();
    state.unfilteredDiscoverOffset = next.books.filter(
      (book) => book.status === "recommended",
    ).length;
    state.unfilteredDiscoverHasMore = next.hasMore ?? false;
    state.filteredDiscoverOffset = 0;
    state.filteredDiscoverHasMore = false;
    state.filteredDiscoverLoadedKey = "";
    state.discoverVisibleCount = pageSize;
    state.recommendationsImmediate = false;
    state.undoSnapshots.clear();
  };

  return {
    state,
    controller,
    commitDeltas,
    switchProfile,
    flushRefreshReady: async () => {
      const tasks = refreshReadyTasks;
      refreshReadyTasks = [];
      await Promise.all(tasks);
    },
    getDiscoverViewBooks,
    getActiveRunId: () => state.activeRunIdOverride ?? state.ssrRunId,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("discover reconciliation helpers", () => {
  it("replaces recommended workspace books while keeping saved/imported items and clearing stale run IDs on non-recommended books", () => {
    const workspaceBooks: TestBook[] = [
      makeBook(1, "recommended", "run-old"),
      makeBook(2, "saved", "run-stale"),
      makeBook(3, "imported"),
    ];
    const paginatedNonRecommended: TestBook[] = [
      makeBook(25, "saved", "run-old"),
    ];
    const freshRecommended: TestBook[] = [
      makeBook(10, "recommended", "run-new"),
      makeBook(11, "recommended", "run-new"),
    ];

    const replaced = replaceRecommendedWorkspaceBooks(
      workspaceBooks,
      freshRecommended,
      [paginatedNonRecommended],
    );
    expect(
      replaced.map((book) => [book.id, book.status, book.recommendation_run_id]),
    ).toEqual([
      [10, "recommended", "run-new"],
      [11, "recommended", "run-new"],
      [2, "saved", ""],
      [3, "imported", undefined],
      [25, "saved", ""],
    ]);

    const digestBooks: TestBook[] = [
      makeBook(10, "recommended"),
      makeBook(2, "saved", "run-old-digest"),
      makeBook(99, "recommended", "run-digest"),
    ];
    const overlaid = overlayDigestRunIds(digestBooks, replaced);
    expect(
      overlaid.map((book) => [book.id, book.status, book.recommendation_run_id]),
    ).toEqual([
      [10, "recommended", "run-new"],
      [2, "saved", ""],
      [99, "recommended", "run-digest"],
    ]);
  });

  it("clears settled overrides on track_impressions=false reloads while retaining pending overrides and computing live offset", () => {
    const initialBooks: TestBook[] = [
      makeBook(1, "saved"),
      makeBook(2, "recommended", "run-1"),
      makeBook(3, "read", "run-1"),
      makeBook(4, "recommended", "run-1"),
      makeBook(99, "saved"),
    ];
    const paginatedSlice: TestBook[] = [
      makeBook(25, "recommended", "run-1"),
      makeBook(26, "read", "run-1"),
      makeBook(27, "recommended", "run-1"),
    ];

    const nextServerBooks: TestBook[] = [
      makeBook(1, "saved"),
      makeBook(99, "imported"),
      makeBook(2, "recommended"),
      makeBook(4, "recommended"),
    ];
    const nextServerDecisions: TestBook[] = [makeBook(27, "rejected")];

    const reconciled = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: initialBooks,
      priorRunId: "run-1",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: initialBooks,
      additionalDiscoverBooks: paginatedSlice,
      bookStatusOverrides: { 99: "saved", 4: "saved" },
      pendingOverrideIds: new Set([4]),
      unfilteredDiscoverOffset: 28,
      unfilteredDiscoverHasMore: true,
      nextBooks: nextServerBooks,
      nextDecisions: nextServerDecisions,
      nextRunId: "",
      nextRecommendationsHasMore: true,
    });

    expect(reconciled).not.toBeNull();
    expect(reconciled!.bookStatusOverrides).toEqual({ 4: "saved" });
    expect(reconciled!.activeRunIdOverride).toBe("run-1");
    expect(reconciled!.discoverSessionInitializedOverride).toBe(true);
    // Live recommended books remaining: book 2 in workspaceBooks + book 25 in additionalDiscoverBooks = 2
    expect(reconciled!.unfilteredDiscoverOffset).toBe(2);
    expect(reconciled!.unfilteredDiscoverHasMore).toBe(true);
    expect(
      reconciled!.workspaceBooks.map((b) => [
        b.id,
        b.status,
        b.recommendation_run_id,
      ]),
    ).toEqual([
      [2, "recommended", "run-1"],
      [1, "saved", undefined],
      [99, "imported", undefined],
    ]);
    expect(reconciled!.additionalDiscoverBooks.map((b) => b.id)).toEqual([25]);
  });

  it("adopts newly scanned recommended books on cold-start empty sessions without resetting fully-triaged active sessions", () => {
    const scannedBooks: TestBook[] = [
      makeBook(10, "recommended"),
      makeBook(11, "recommended"),
    ];

    const fromEmptyRun = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "run-empty",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: scannedBooks,
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: true,
    });
    expect(fromEmptyRun).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: scannedBooks,
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 2,
      unfilteredDiscoverHasMore: true,
    });

    // Metadata-only `view=sources` reloads return `nextBooks: []` with `nextRecommendedCandidates > 0`.
    const fromEmptyMetadataReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "run-empty",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: [],
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: false,
      nextRecommendedCandidates: 2,
    });
    expect(fromEmptyMetadataReload).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: [],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
    });

    const fromEmptyUninitializedMetadataReload =
      reconcileDiscoverWorkspaceReload({
        previousBooksSnapshot: [],
        priorRunId: "",
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: true,
        workspaceBooks: [],
        additionalDiscoverBooks: [],
        bookStatusOverrides: {},
        unfilteredDiscoverOffset: 0,
        unfilteredDiscoverHasMore: false,
        nextBooks: [],
        nextDecisions: [],
        nextRunId: "",
        nextRecommendationsHasMore: false,
        nextRecommendedCandidates: 3,
      });
    expect(
      fromEmptyUninitializedMetadataReload!.discoverSessionInitializedOverride,
    ).toBe(false);

    const stillEmptyMetadataReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: [],
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: false,
      nextRecommendedCandidates: 0,
    });
    expect(stillEmptyMetadataReload!.discoverSessionInitializedOverride).toBe(
      true,
    );

    // When previousBooksSnapshot had recommended books that the user triaged to empty, keep the active session
    // even when metadata-only reloads report `nextRecommendedCandidates > 0` and `unfilteredDiscoverHasMore === false`.
    const afterFullTriage = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: scannedBooks,
      priorRunId: "run-active",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [makeBook(10, "saved")],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: [],
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: false,
      nextRecommendedCandidates: 2,
    });
    expect(afterFullTriage!.activeRunIdOverride).toBe("run-active");
    expect(afterFullTriage!.discoverSessionInitializedOverride).toBe(true);
    expect(afterFullTriage!.workspaceBooks).toEqual([]);
    expect(afterFullTriage!.unfilteredDiscoverOffset).toBe(0);
  });

  it("handles initial mount, off-Discover track_impressions=false reloads, and fresh SSR Discover runs cleanly", () => {
    const sampleBook = makeBook(1, "recommended", "run-fresh");

    expect(
      reconcileDiscoverWorkspaceReload({
        previousBooksSnapshot: null,
        priorRunId: "",
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: false,
        workspaceBooks: [],
        additionalDiscoverBooks: [],
        bookStatusOverrides: {},
        unfilteredDiscoverOffset: 0,
        unfilteredDiscoverHasMore: false,
        nextBooks: [sampleBook],
        nextDecisions: [],
        nextRunId: "run-fresh",
        nextRecommendationsHasMore: true,
      }),
    ).toBeNull();

    const offDiscoverReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: [],
      additionalDiscoverBooks: [sampleBook],
      bookStatusOverrides: { 1: "saved" },
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: [{ ...sampleBook, recommendation_run_id: undefined }],
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: false,
    });
    expect(offDiscoverReload).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: [{ ...sampleBook, recommendation_run_id: undefined }],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: false,
    });

    const freshRunReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "run-old",
      activeRunIdOverride: "run-old",
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [makeBook(25, "recommended", "run-old")],
      bookStatusOverrides: { 1: "saved" },
      unfilteredDiscoverOffset: 12,
      unfilteredDiscoverHasMore: false,
      nextBooks: [sampleBook],
      nextDecisions: [],
      nextRunId: "run-fresh",
      nextRecommendationsHasMore: true,
    });
    expect(freshRunReload).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [sampleBook],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: true,
      discoverLoadError: "",
    });
  });

  it("never hard-codes imported on Librarr downloads and invalidates only when candidate status is absent", () => {
    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "imported" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "imported",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "saved" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "saved",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "read" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "read",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: {
          id: 10,
          status: "imported",
          saved_at: " 2026-05-02T09:15:00Z ",
        },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "imported",
      candidateSavedAt: "2026-05-02T09:15:00Z",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "imported", saved_at: "   " },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "imported",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation(
        {
          candidate: {
            id: 10,
            status: "imported",
            saved_at: "2026-05-02T09:15:00Z",
          },
        },
        { detached: true },
      ),
    ).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: false,
    });

    expect(resolveLibrarrDownloadReconciliation({})).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: true,
    });
  });

  it("merges paginated Discover slices without duplicating or resurrecting excluded items and computes live offset", () => {
    const existing: TestBook[] = [
      makeBook(1, "saved"),
      makeBook(2, "recommended", "run-1"),
    ];
    const incoming: TestBook[] = [
      makeBook(2, "recommended", "run-1"),
      makeBook(24, "recommended", "run-1"),
      makeBook(25, "recommended", "run-1"),
      makeBook(26, "recommended", "run-1"),
    ];

    const merged = mergeDiscoverPaginationSlice({
      existingBooks: existing,
      additionalDiscoverBooks: [],
      incomingItems: incoming,
      hasMore: true,
      responseRunId: "run-1",
      activeRunId: "",
      unfilteredDiscoverOffset: 1,
      discoverVisibleCount: 8,
      priorFilteredCount: 1,
      pageSize: 8,
      excludedIds: new Set([24]),
    });

    expect(merged.additionalDiscoverBooks.map((b) => b.id)).toEqual([25, 26]);
    expect(merged.unfilteredDiscoverOffset).toBe(3);
    expect(merged.unfilteredDiscoverHasMore).toBe(true);
    expect(merged.discoverVisibleCount).toBe(16);
    expect(merged.activeRunIdOverride).toBe("run-1");
    expect(merged.discoverSessionInitializedOverride).toBe(true);
  });

  it("awaits advisory flushTelemetry and passes ActionResultLike to commit in reader-form-actions", async () => {
    const lifecycleOrder: string[] = [];
    let committedResult: ActionResultLike | undefined;
    const submit = createPendingActionSubmit({
      key: "save-5",
      setPending: () => undefined,
      announceError: () => undefined,
      onBeforeOptimistic: () => {
        lifecycleOrder.push("beforeOptimistic");
      },
      startOptimistic: () => {
        lifecycleOrder.push("startOptimistic");
        return {
          commit: (res) => {
            committedResult = res;
            lifecycleOrder.push("commit");
          },
        };
      },
      onAfterOptimistic: () => {
        lifecycleOrder.push("afterOptimistic");
      },
      flushTelemetry: async () => {
        lifecycleOrder.push("flushTelemetry");
        throw new Error("Advisory telemetry failure");
      },
      onSuccess: () => {
        lifecycleOrder.push("onSuccess");
      },
    });

    const handleResult = await submit({
      action: new URL("http://afterword.test/?/decide"),
      formData: new FormData(),
      formElement: undefined,
      submitter: null,
    } as never);
    const update = vi.fn().mockResolvedValue(undefined);
    await handleResult!({
      update,
      result: {
        type: "success",
        status: 200,
        data: { delta: { books: [{ id: 5, status: "saved" }] } },
      },
    } as never);

    expect(update).toHaveBeenCalledWith({
      reset: false,
      navigate: false,
      invalidateAll: false,
    });
    expect(committedResult?.status).toBe(200);
    expect(lifecycleOrder).toEqual([
      "beforeOptimistic",
      "startOptimistic",
      "afterOptimistic",
      "flushTelemetry",
      "onSuccess",
      "commit",
    ]);

    const beforeReload = vi.fn();
    const reloadSubmit = createPendingActionSubmit({
      key: "sync",
      setPending: () => undefined,
      announceError: () => undefined,
      onBeforeReload: beforeReload,
    });
    const reloadHandle = await reloadSubmit({
      action: new URL("http://afterword.test/?/runSync"),
      formData: new FormData(),
      formElement: undefined,
      submitter: null,
    } as never);
    const reloadUpdate = vi.fn().mockResolvedValue(undefined);
    await reloadHandle!({
      update: reloadUpdate,
      result: {
        type: "success",
        status: 200,
        data: { reloadWorkspace: true },
      },
    } as never);
    expect(beforeReload).toHaveBeenCalledTimes(1);
    expect(reloadUpdate).toHaveBeenCalledWith({
      reset: false,
      navigate: false,
      invalidateAll: true,
    });
  });
});

describe("Discover session controller: #441 deltas, delayed responses, overlapping runs, and manual retry", () => {
  it("preserves #441 committed action deltas (triage, markRead, shortlistBulk, undo, detachedBooks) across delayed Discover runs, pagination, filtered queries, and workspace reloads", async () => {
    const initialRunDeferred = createDeferred<Response>();
    const refreshRunDeferred = createDeferred<Response>();
    const loadMoreDeferred = createDeferred<Response>();
    const filteredDeferred = createDeferred<Response>();
    let runCall = 0;

    const fetchFn = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(
        typeof input === "string" ? input : input.toString(),
        "http://bookward.test",
      );
      if (url.searchParams.get("search") === "dune") {
        return filteredDeferred.promise;
      }
      if (Number(url.searchParams.get("offset") ?? "0") > 0) {
        return loadMoreDeferred.promise;
      }
      runCall += 1;
      return runCall === 1
        ? initialRunDeferred.promise
        : refreshRunDeferred.promise;
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [makeBook(1, "recommended"), makeBook(2, "recommended")],
      workspaceDigestBooks: [makeBook(5, "recommended")],
      fetchFn,
    });

    // 1. Start initial lazy Discover run; while in flight, commit #441 deltas:
    // save book 1, mark book 2 read (+ applyReadHistoryDelta), bulk-shortlist digest book 5,
    // and shortlist book 88 from queried History (creating a detachedBooks entry).
    const initialPromise = harness.controller.startOrRefreshRun(false);
    expect(harness.state.discoverSessionStarting).toBe(true);

    harness.state.queriedDecisionBooks = [makeBook(88, "maybe_later")];
    harness.commitDeltas([
      { id: 1, status: "saved" },
      { id: 2, status: "read" },
      { id: 5, status: "saved" },
      { id: 88, status: "saved" },
    ]);
    const readHistoryDelta = applyReadHistoryDelta({
      history: harness.state.history,
      readCount: harness.state.readCount,
      delta: {
        id: 2,
        title: "Book 2",
        author: "Author 2",
        rating: 5,
        read_at: "2026-11-30",
      },
    });
    harness.state.history = readHistoryDelta.history;
    harness.state.readCount = readHistoryDelta.readCount;
    expect(harness.state.detachedBooks.get(88)?.status).toBe("saved");

    // Server returns stale recommended rows for 1, 2, 5 alongside fresh 3, 4
    initialRunDeferred.resolve(
      Response.json(
        {
          items: [1, 2, 3, 4, 5].map((id) =>
            makeBook(id, "recommended", "run-initial-1"),
          ),
          has_more: true,
          recommendation_run_id: "run-initial-1",
        },
        {
          headers: {
            "X-Bookward-Has-More": "true",
            "X-Bookward-Recommendation-Run": "run-initial-1",
          },
        },
      ),
    );
    const initialOutcome = await initialPromise;
    expect(initialOutcome.status).toBe("ready");
    expect(harness.getActiveRunId()).toBe("run-initial-1");
    // Books 1, 2, 5 MUST NOT resurrect into Discover; only 3 and 4 are recommended!
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([3, 4]);
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 1)?.status,
    ).toBe("saved");
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 5)?.status,
    ).toBe("saved");
    expect(
      harness.state.workspaceDigestBooks?.find((b) => b.id === 5)?.status,
    ).toBe("saved");
    expect(harness.state.detachedBooks.get(88)?.status).toBe("saved");
    expect(harness.state.readCount).toBe(6);
    expect(harness.state.unfilteredDiscoverOffset).toBe(2);

    // 2. Unfiltered loadMore in flight while book 3 is rejected AND book 25 (incoming page) is saved via digest/history
    harness.state.discoverVisibleCount = 8;
    const loadMorePromise = harness.controller.loadMore();
    harness.state.undoSnapshots.set(3, makeBook(3, "recommended", "run-initial-1"));
    harness.commitDeltas([{ id: 3, status: "rejected" }]);

    loadMoreDeferred.resolve(
      Response.json({
        items: [
          makeBook(3, "recommended", "run-initial-1"),
          makeBook(25, "recommended", "run-initial-1"),
          makeBook(26, "recommended", "run-initial-1"),
        ],
        has_more: false,
        recommendation_run_id: "run-initial-1",
      }),
    );
    await loadMorePromise;
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([
      4, 25, 26,
    ]);
    expect(
      harness.state.workspaceDecisions.find((b) => b.id === 3)?.status,
    ).toBe("rejected");
    expect(harness.state.unfilteredDiscoverOffset).toBe(3);

    // 3. Undo rejection of book 3 while filtered search ("dune") is in flight, AND reject book 26
    harness.state.search = "dune";
    const filteredPromise = harness.controller.reloadFiltered();
    harness.commitDeltas([{ id: 3, status: "recommended" }]);
    harness.commitDeltas([{ id: 26, status: "maybe_later" }]);

    filteredDeferred.resolve(
      Response.json({
        items: [
          makeBook(3, "recommended", "run-initial-1"),
          makeBook(26, "recommended", "run-initial-1"),
          makeBook(30, "recommended", "run-initial-1"),
        ],
        has_more: false,
        recommendation_run_id: "run-initial-1",
      }),
    );
    await filteredPromise;
    // Book 3 was undone back to recommended so it stays visible; book 26 was deferred so it is excluded!
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([
      3, 30,
    ]);
    expect(harness.state.filteredDiscoverOffset).toBe(2);

    // 4. Explicit Refresh (forceNew = true) preserves non-recommended detachedBooks (88) while stripping stale recommended entries
    harness.state.search = "";
    harness.state.detachedBooks.set(77, makeBook(77, "recommended", "run-initial-1"));
    const refreshPromise = harness.controller.startOrRefreshRun(true);
    harness.commitDeltas([{ id: 4, status: "imported" }]);

    refreshRunDeferred.resolve(
      Response.json({
        items: [
          makeBook(4, "recommended", "run-refresh-2"),
          makeBook(40, "recommended", "run-refresh-2"),
          makeBook(41, "recommended", "run-refresh-2"),
        ],
        has_more: false,
        recommendation_run_id: "run-refresh-2",
      }),
    );
    await refreshPromise;
    expect(harness.getActiveRunId()).toBe("run-refresh-2");
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([40, 41]);
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 4)?.status,
    ).toBe("imported");
    expect(harness.state.detachedBooks.get(88)?.status).toBe("saved");
    expect(harness.state.detachedBooks.has(77)).toBe(false);

    // 5. Reapply committed deltas after an in-flight workspace reload snapshot
    const reloadSeq = harness.controller.beginReload();
    harness.commitDeltas([{ id: 40, status: "saved" }]);
    // Simulate stale reload snapshot arriving with 40 still "recommended"
    harness.state.workspaceBooks = [
      makeBook(40, "recommended", "run-refresh-2"),
      makeBook(41, "recommended", "run-refresh-2"),
    ];
    harness.controller.reapplyCommittedDeltasAfter(reloadSeq);
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([41]);
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 40)?.status,
    ).toBe("saved");
    expect(harness.state.unfilteredDiscoverOffset).toBe(1);
  });

  it("isolates delayed responses, errors, and epochs across profile switches", async () => {
    const profileARunDeferred = createDeferred<Response>();
    const profileAFailDeferred = createDeferred<Response>();
    const profileAFilterDeferred = createDeferred<Response>();
    let callIndex = 0;

    const fetchFn = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(
        typeof input === "string" ? input : input.toString(),
        "http://bookward.test",
      );
      if (url.searchParams.get("genre")) {
        return profileAFilterDeferred.promise;
      }
      callIndex += 1;
      return callIndex === 1
        ? profileARunDeferred.promise
        : profileAFailDeferred.promise;
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      profileId: "profile-a",
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [makeBook(1, "recommended")],
      fetchFn,
    });

    const epochProfileA = harness.controller.getEpoch();
    const staleRunPromise = harness.controller.startOrRefreshRun(false);
    harness.state.genre = "Fantasy";
    const staleFilterPromise = harness.controller.reloadFiltered();

    // Switch to Profile B on Shortlist (`ssrRunId: ""` so nextRunId is empty!)
    harness.state.activeView = "saved";
    harness.state.genre = "";
    harness.switchProfile({
      profileId: "profile-b",
      ssrRunId: "",
      books: [makeBook(200, "saved"), makeBook(201, "recommended")],
      hasMore: true,
    });
    expect(harness.controller.getEpoch()).toBeGreaterThan(epochProfileA);
    expect(harness.state.discoverSessionStarting).toBe(false);
    expect(harness.state.filteredDiscoverPending).toBe(false);

    // Resolve Profile A's delayed responses AFTER switching to Profile B
    profileARunDeferred.resolve(
      Response.json({
        items: [makeBook(1, "recommended", "run-profile-a")],
        has_more: false,
        recommendation_run_id: "run-profile-a",
      }),
    );
    profileAFilterDeferred.resolve(
      Response.json({
        items: [makeBook(9, "recommended", "run-profile-a")],
        has_more: false,
        recommendation_run_id: "run-profile-a",
      }),
    );

    const runOutcome = await staleRunPromise;
    const filterOutcome = await staleFilterPromise;
    expect(["aborted", "stale"]).toContain(runOutcome.status);
    expect(["aborted", "stale"]).toContain(filterOutcome?.status);

    // Profile B state has zero leakage from Profile A
    expect(harness.getActiveRunId()).toBe("");
    expect(harness.state.discoverSessionInitializedOverride).toBe(false);
    expect(harness.state.workspaceBooks.map((b) => b.id)).toEqual([200, 201]);
    expect(harness.state.filteredDiscoverBooks).toEqual([]);
    expect(harness.state.recommendationsImmediate).toBe(false);

    // Also verify a delayed FAILURE from Profile B does not leak into Profile C
    harness.state.activeView = "discover";
    const failingRunPromise = harness.controller.startOrRefreshRun(false);
    harness.switchProfile({
      profileId: "profile-c",
      ssrRunId: "run-profile-c",
      books: [makeBook(300, "recommended", "run-profile-c")],
      hasMore: false,
    });
    profileAFailDeferred.resolve(
      Response.json({ detail: "Engine timeout" }, { status: 503 }),
    );
    const failOutcome = await failingRunPromise;
    expect(["aborted", "stale"]).toContain(failOutcome.status);
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.getActiveRunId()).toBe("run-profile-c");
    expect(harness.state.workspaceBooks.map((b) => b.id)).toEqual([300]);
  });

  it("handles delayed responses and delayed failures across view changes without spurious run creation or live-region announcements", async () => {
    const lazyRunDeferred = createDeferred<Response>();
    const refreshFailDeferred = createDeferred<Response>();
    const retryRefreshDeferred = createDeferred<Response>();
    let callCount = 0;

    const fetchFn = vi.fn().mockImplementation(() => {
      callCount += 1;
      if (callCount === 1) return lazyRunDeferred.promise;
      if (callCount === 2) return refreshFailDeferred.promise;
      return retryRefreshDeferred.promise;
    }) as unknown as typeof fetch;

    // 1. Land on ?view=saved (`ssrRunId: ""` — 0 Discover runs created)
    const harness = createSessionHarness({
      activeView: "saved",
      ssrRunId: "",
      workspaceBooks: [
        makeBook(10, "saved"),
        makeBook(11, "recommended"),
        makeBook(12, "recommended"),
      ],
      fetchFn,
    });
    expect(fetchFn).not.toHaveBeenCalled();

    // 2. Navigate to Discover -> starts lazy run #1; immediately switch to History (`decisions`) before response arrives
    harness.state.activeView = "discover";
    const lazyPromise = harness.controller.startOrRefreshRun(false);
    harness.state.activeView = "decisions";
    harness.state.recommendationsImmediate = false;

    // Commit an off-Discover Shortlist/History delta on book 11 while Discover run is still in flight
    harness.commitDeltas([{ id: 11, status: "saved" }]);

    lazyRunDeferred.resolve(
      Response.json({
        items: [
          makeBook(11, "recommended", "run-view-1"),
          makeBook(12, "recommended", "run-view-1"),
          makeBook(13, "recommended", "run-view-1"),
        ],
        has_more: false,
        recommendation_run_id: "run-view-1",
      }),
    );
    await lazyPromise;

    // Off-Discover: `recommendationsImmediate` stayed false, book 11 stayed saved, and run-view-1 initialized!
    expect(harness.state.recommendationsImmediate).toBe(false);
    expect(harness.getActiveRunId()).toBe("run-view-1");
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([12, 13]);
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 11)?.status,
    ).toBe("saved");

    // 3. Return to Discover -> already initialized, so startOrRefreshRun(false) is a no-op (`0` extra network calls!)
    harness.state.activeView = "discover";
    const noopOutcome = await harness.controller.startOrRefreshRun(false);
    expect(noopOutcome.status).toBe("stale");
    expect(fetchFn).toHaveBeenCalledTimes(1);

    // 4. Trigger explicit Refresh on Discover, switch to Settings before it fails -> error records retryMode="refresh" cleanly
    const failPromise = harness.controller.startOrRefreshRun(true);
    harness.state.activeView = "settings";
    refreshFailDeferred.resolve(
      Response.json({ detail: "Temporary upstream failure" }, { status: 502 }),
    );
    const failOutcome = await failPromise;
    expect(failOutcome).toEqual({
      status: "error",
      message: "Temporary upstream failure",
    });
    expect(harness.state.discoverRunRetryMode).toBe("refresh");

    // Returning to Discover does NOT auto-loop; manual `retry()` re-runs `startOrRefreshRun(true)` and recovers!
    harness.state.activeView = "discover";
    expect(fetchFn).toHaveBeenCalledTimes(2);
    const retryPromise = harness.controller.retry();
    retryRefreshDeferred.resolve(
      Response.json({
        items: [makeBook(50, "recommended", "run-view-2")],
        has_more: false,
        recommendation_run_id: "run-view-2",
      }),
    );
    await retryPromise;
    expect(fetchFn).toHaveBeenCalledTimes(3);
    expect(harness.getActiveRunId()).toBe("run-view-2");
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.getDiscoverViewBooks().map((b) => b.id)).toEqual([50]);
  });

  it("resolves overlapping recommendation runs, pagination requests, filter aborts, and fresh SSR runs deterministically", async () => {
    const run1Deferred = createDeferred<Response>();
    const run2Deferred = createDeferred<Response>();
    const run3Deferred = createDeferred<Response>();
    const paginationDeferred = createDeferred<Response>();
    const pagination2Deferred = createDeferred<Response>();
    let runCalls = 0;
    let pageCalls = 0;

    const fetchFn = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(
        typeof input === "string" ? input : input.toString(),
        "http://bookward.test",
      );
      if (Number(url.searchParams.get("offset") ?? "0") > 0) {
        pageCalls += 1;
        return pageCalls === 1
          ? paginationDeferred.promise
          : pagination2Deferred.promise;
      }
      runCalls += 1;
      if (runCalls === 1) return run1Deferred.promise;
      if (runCalls === 2) return run2Deferred.promise;
      return run3Deferred.promise;
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [],
      fetchFn,
    });

    // 1. Slow initial run superseded by explicit Refresh #1, which is then superseded by Refresh #2 resolving OUT OF ORDER
    const p1 = harness.controller.startOrRefreshRun(false);
    const p2 = harness.controller.startOrRefreshRun(true);
    const p3 = harness.controller.startOrRefreshRun(true);

    // Resolve newest run (p3) FIRST, then reject p2 and resolve p1 late
    run3Deferred.resolve(
      Response.json({
        items: Array.from({ length: 8 }, (_, idx) =>
          makeBook(300 + idx, "recommended", "run-overlap-3"),
        ),
        has_more: true,
        recommendation_run_id: "run-overlap-3",
      }),
    );
    expect((await p3).status).toBe("ready");
    expect(harness.getActiveRunId()).toBe("run-overlap-3");
    expect(harness.state.discoverSessionStarting).toBe(false);

    run2Deferred.reject(new Error("Superseded network failure"));
    run1Deferred.resolve(
      Response.json({
        items: [makeBook(100, "recommended", "run-overlap-1")],
        has_more: false,
        recommendation_run_id: "run-overlap-1",
      }),
    );
    expect((await p2).status).toBe("aborted");
    expect((await p1).status).toBe("aborted");
    // Neither stale run clobbered run-overlap-3 or set an error!
    expect(harness.getActiveRunId()).toBe("run-overlap-3");
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.getDiscoverViewBooks()[0]?.id).toBe(300);

    // 2. Unfiltered loadMore is NOT aborted by `abortFiltered()`, cleanly appends when undisturbed,
    // and a subsequent in-flight unfiltered loadMore IS superseded by `notifyFreshServerRun()`
    const page1Promise = harness.controller.loadMore();
    harness.controller.abortFiltered();
    paginationDeferred.resolve(
      Response.json({
        items: [makeBook(308, "recommended", "run-overlap-3")],
        has_more: true,
        recommendation_run_id: "run-overlap-3",
      }),
    );
    expect((await page1Promise)?.status).toBe("ready");
    expect(harness.state.additionalDiscoverBooks.map((b) => b.id)).toEqual([
      308,
    ]);

    harness.state.discoverVisibleCount = 16;
    const page2Promise = harness.controller.loadMore();
    harness.state.ssrRunId = "run-ssr-fresh";
    harness.state.activeRunIdOverride = null;
    harness.controller.notifyFreshServerRun();
    pagination2Deferred.resolve(
      Response.json({
        items: [makeBook(309, "recommended", "run-overlap-3")],
        has_more: false,
        recommendation_run_id: "run-overlap-3",
      }),
    );
    expect((await page2Promise)?.status).toBe("aborted");
    expect(
      harness.state.additionalDiscoverBooks.some((b) => b.id === 309),
    ).toBe(false);
  });

  it("supports manual retry across initial run, explicit refresh, filtered search, filtered pagination, and unfiltered pagination failures", async () => {
    const requests: string[] = [];
    let shouldFail = true;
    let runCounter = 0;

    const fetchFn = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = new URL(
        typeof input === "string" ? input : input.toString(),
        "http://bookward.test",
      );
      const offset = Number(url.searchParams.get("offset") ?? "0");
      const search = url.searchParams.get("search") ?? "";
      const seedRunId = url.searchParams.get("seed_run_id") ?? "";
      requests.push(
        `offset=${offset}|search=${search}|seed=${seedRunId}|fail=${shouldFail}`,
      );
      if (shouldFail) {
        return Response.json(
          { detail: "Engine unavailable" },
          { status: 503 },
        );
      }
      if (search) {
        return Response.json({
          items: [makeBook(offset === 0 ? 70 : 71, "recommended", seedRunId)],
          has_more: offset === 0,
          ...(seedRunId ? { recommendation_run_id: seedRunId } : {}),
        });
      }
      if (offset > 0) {
        return Response.json({
          items: [makeBook(80, "recommended", seedRunId)],
          has_more: false,
          ...(seedRunId ? { recommendation_run_id: seedRunId } : {}),
        });
      }
      const nextRun = `run-retry-${++runCounter}`;
      return Response.json({
        items: Array.from({ length: 8 }, (_, idx) =>
          makeBook(10 + idx + runCounter * 10, "recommended", nextRun),
        ),
        has_more: true,
        recommendation_run_id: nextRun,
      });
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [makeBook(1, "recommended")], // untracked preview card from off-Discover
      fetchFn,
    });

    // 1. Initial Discover run fails -> retryMode="initial" -> retry() calls startOrRefreshRun(false)
    await harness.controller.startOrRefreshRun(false);
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("initial");

    shouldFail = false;
    await harness.controller.retry();
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.getActiveRunId()).toBe("run-retry-1");

    // 2. Unfiltered pagination fails -> retryMode="pagination" -> retry() calls loadMore() with seed_run_id
    shouldFail = true;
    await harness.controller.loadMore();
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("pagination");

    shouldFail = false;
    await harness.controller.retry();
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.additionalDiscoverBooks.map((b) => b.id)).toEqual([
      80,
    ]);
    expect(requests.at(-1)).toBe(
      "offset=8|search=|seed=run-retry-1|fail=false",
    );

    // 3. Explicit Refresh fails while cards are visible -> retryMode="refresh" -> retry() calls startOrRefreshRun(true), NOT loadMore!
    shouldFail = true;
    await harness.controller.startOrRefreshRun(true);
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("refresh");

    shouldFail = false;
    await harness.controller.retry();
    expect(harness.getActiveRunId()).toBe("run-retry-2");
    expect(harness.state.discoverLoadError).toBe("");

    // 4. Filtered search fails -> retryMode="filtered" -> retry() calls reloadFiltered()
    harness.state.search = "orbit";
    shouldFail = true;
    await harness.controller.reloadFiltered();
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("filtered");

    shouldFail = false;
    await harness.controller.retry();
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([70]);
    expect(harness.state.filteredDiscoverHasMore).toBe(true);

    // 5. Filtered loadMore fails -> retryMode="filtered-pagination" -> retry() calls filtered loadMore() keeping page 1
    harness.state.discoverVisibleCount = 8;
    shouldFail = true;
    await harness.controller.loadMore();
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("filtered-pagination");
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([70]);

    shouldFail = false;
    await harness.controller.retry();
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([
      70, 71,
    ]);

    // 6. Explicit Refresh fails WHILE a search/genre filter is active -> retryMode="refresh" takes precedence over filter pagination/reload,
    // and on manual retry() invokes onRefreshReady (clearing undoSnapshots + reloading filtered slice with the new seed_run_id)
    harness.state.undoSnapshots.set(70, makeBook(70, "recommended", "run-retry-2"));
    shouldFail = true;
    await harness.controller.startOrRefreshRun(true);
    expect(harness.state.discoverLoadError).toBe("Engine unavailable");
    expect(harness.state.discoverRunRetryMode).toBe("refresh");
    expect(harness.state.undoSnapshots.size).toBe(1);

    shouldFail = false;
    await harness.controller.retry();
    await harness.flushRefreshReady();
    expect(harness.getActiveRunId()).toBe("run-retry-3");
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.state.undoSnapshots.size).toBe(0);
    expect(requests.at(-1)).toBe(
      "offset=0|search=orbit|seed=run-retry-3|fail=false",
    );
    expect(
      harness.state.filteredDiscoverBooks.map((b) => ({
        id: b.id,
        run: b.recommendation_run_id,
      })),
    ).toEqual([{ id: 70, run: "run-retry-3" }]);
  });

  it("replays #441 deltas across workspaceShortlistBooks and gates view-scoped overview run tracking cleanly", async () => {
    expect(buildEngineOverviewPath({ view: "sources" })).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources",
    );
    expect(
      buildEngineOverviewPath({ view: "discover", trackImpressions: false }),
    ).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover&track_impressions=false",
    );
    const rawSlice = {
      recommendation_run_id: "run-scoped-7",
      hydrated: { discover: true, saved: false, decisions: false, history: false },
      recommendations: [
        makeRawEngineBook(1, "recommended", "run-item-override") as never,
        makeRawEngineBook(2, "recommended") as never,
      ],
      history: [],
    };
    const trackedSlice = mapOverviewSlicePayload(rawSlice);
    expect(trackedSlice.recommendation_run_id).toBe("run-scoped-7");
    expect(
      trackedSlice.books.map((b) => ({ id: b.id, run: b.recommendation_run_id })),
    ).toEqual([
      { id: 1, run: "run-item-override" },
      { id: 2, run: "run-scoped-7" },
    ]);
    const untrackedSlice = mapOverviewSlicePayload(rawSlice, {
      trackDiscoverRun: false,
    });
    expect(untrackedSlice.recommendation_run_id).toBe("");
    expect(
      untrackedSlice.books.map((b) => ({ id: b.id, run: b.recommendation_run_id })),
    ).toEqual([
      { id: 1, run: "" },
      { id: 2, run: "" },
    ]);

    const runDeferred = createDeferred<Response>();
    const harness = createSessionHarness({
      ssrRunId: "run-init",
      workspaceBooks: [makeBook(10, "recommended", "run-init")],
      workspaceShortlistBooks: [makeBook(20, "saved")],
      fetchFn: vi.fn().mockImplementation(() => runDeferred.promise),
    });

    const refreshPromise = harness.controller.startOrRefreshRun(true);
    // While the Discover run refresh is in flight, book 20 on Shortlist is
    // imported to Librarr via a #441 delta.
    harness.commitDeltas([{ id: 20, status: "imported" }]);

    // Stale server response still lists book 20 as recommended alongside book 11;
    // book 20 was already saved before the request started and imported mid-flight.
    runDeferred.resolve(
      Response.json(
        {
          items: [
            makeBook(11, "recommended", "run-next"),
            makeBook(20, "recommended", "run-next"),
          ],
          has_more: false,
          recommendation_run_id: "run-next",
        },
        { status: 200 },
      ),
    );
    await refreshPromise;

    expect(harness.state.workspaceBooks.map((b) => b.id)).toEqual([11]);
    expect(harness.state.workspaceShortlistBooks).toEqual([
      expect.objectContaining({ id: 20, status: "imported" }),
    ]);
  });
});

describe("+page.svelte UI form wiring & multi-click Discover session flow", () => {
  it("wires decide, undoDecision, markRead, shortlistBulk, importLibrar, and Discover manual retry UI onto non-invalidating session controllers", () => {
    const pageSource = readFileSync(
      fileURLToPath(new URL("../routes/+page.svelte", import.meta.url)),
      "utf8",
    );
    const markReadModalSource = readFileSync(
      fileURLToPath(
        new URL("./components/reader/MarkReadModal.svelte", import.meta.url),
      ),
      "utf8",
    );
    const librarrModalSource = readFileSync(
      fileURLToPath(
        new URL("./components/reader/LibrarrModal.svelte", import.meta.url),
      ),
      "utf8",
    );
    const pageForms = collectActionForms(
      parse(pageSource, { modern: true }).fragment,
    ).map((form) => ({ ...form, source: pageSource }));
    const markReadForms = collectActionForms(
      parse(markReadModalSource, { modern: true }).fragment,
    ).map((form) => ({ ...form, source: markReadModalSource }));
    const librarrForms = collectActionForms(
      parse(librarrModalSource, { modern: true }).fragment,
    ).map((form) => ({ ...form, source: librarrModalSource }));
    const forms = [...pageForms, ...markReadForms, ...librarrForms];

    const expectedEnhancers: Record<string, string[]> = {
      "?/decide": ["{@attach enhance(setPending("],
      "?/undoDecision": ["{@attach enhance(submitUndoDecision("],
      "?/markRead": ["{@attach enhance(submitMarkRead("],
      "?/shortlistBulk": ["{@attach enhance(setPendingDigestBulk()"],
      "?/importLibrar": [
        "{@attach enhance(setPending(",
        "{@attach enhance(buildWaitlistSubmit(",
      ],
    };

    let matchedFormCount = 0;
    for (const [actionName, allowedSnippets] of Object.entries(
      expectedEnhancers,
    )) {
      const actionForms = forms.filter((form) => form.action === actionName);
      expect(
        actionForms.length,
        `Expected at least one ${actionName} form`,
      ).toBeGreaterThan(0);
      matchedFormCount += actionForms.length;
      for (const form of actionForms) {
        const snippet = form.source.slice(form.start, form.end);
        expect(
          allowedSnippets.some((expected) => snippet.includes(expected)),
          `Expected ${actionName} form to use ${allowedSnippets.join(" or ")}:\n${snippet.slice(0, 220)}`,
        ).toBe(true);
      }
    }
    expect(matchedFormCount).toBeGreaterThanOrEqual(11);

    const importForms = forms.filter(
      (form) => form.action === "?/importLibrar",
    );
    expect(importForms.length).toBe(3);
    expect(importForms.some((form) =>
      form.source.slice(form.start, form.end).includes('name="run_id"'),
    )).toBe(true);

    expect(pageSource).toContain("flushTelemetry: () => telemetry.flush()");
    expect(pageSource).toContain("createDiscoverSessionController");
    expect(pageSource).toContain("retryDiscover()");
    expect(pageSource).not.toContain('optimisticBookStatus(id, "imported")');
  });

  it("executes a 5-click Discover triage + pagination + undo + Shortlist Librarr import + shallow-routed reload flow within 1 recommendation run using live #441 offsets", async () => {
    const catalog = new Map<number, { status: string; priorStatus: string }>();
    for (let id = 1; id <= 36; id++) {
      catalog.set(id, { status: "recommended", priorStatus: "recommended" });
    }

    let overviewRunCreations = 0;
    let loadCalls = 0;
    let nextDecisionId = 100;
    const decisionsById = new Map<
      number,
      { bookId: number; previousStatus: string }
    >();
    const recordedDecisionBodies: Array<{
      id: number;
      body: Record<string, unknown>;
    }> = [];
    const recordedImportBodies: Array<{
      id: number;
      body: Record<string, unknown>;
    }> = [];
    const paginatedRunRequests: string[] = [];

    const baseSettings = {
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "http://librarr.local",
      librarr_api_key_set: true,
      librarr_media_type: "ebook",
      digest: {},
      api_tokens: [],
    };

    const fetchMock = vi
      .fn()
      .mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(
          typeof input === "string" ? input : input.toString(),
        );

        if (url.pathname === "/api/overview") {
          const view = url.searchParams.get("view");
          const trackImpressions =
            (view === null || view === "discover") &&
            url.searchParams.get("track_impressions") !== "false" &&
            url.searchParams.get("track_recommendations") !== "false";
          const runId = trackImpressions
            ? `run-session-${++overviewRunCreations}`
            : undefined;
          const recommendedIds = [...catalog.entries()]
            .filter(([, entry]) => entry.status === "recommended")
            .map(([id]) => id)
            .slice(0, 24);
          const nonRecommendedIds = [...catalog.entries()]
            .filter(([, entry]) => ["saved", "imported"].includes(entry.status))
            .map(([id]) => id);
          const decisionIds = [...catalog.entries()]
            .filter(([, entry]) =>
              ["rejected", "maybe_later"].includes(entry.status),
            )
            .map(([id]) => id);

          return Response.json({
            ...(runId ? { recommendation_run_id: runId } : {}),
            recommendations_has_more: true,
            recommendations: [
              ...recommendedIds.map((id) =>
                makeRawEngineBook(id, "recommended", runId),
              ),
              ...nonRecommendedIds.map((id) =>
                makeRawEngineBook(id, catalog.get(id)!.status),
              ),
            ],
            decisions: decisionIds.map((id) =>
              makeRawEngineBook(id, catalog.get(id)!.status),
            ),
            decisions_has_more: false,
            history: [],
            sources: [],
            settings: baseSettings,
          });
        }

        if (url.pathname === "/api/recommendations") {
          const seedRunId = url.searchParams.get("seed_run_id") ?? "";
          const offset = Number(url.searchParams.get("offset") ?? "0");
          const limit = Number(url.searchParams.get("limit") ?? "9");
          paginatedRunRequests.push(`${seedRunId}:${offset}:${limit}`);
          const allRecommendedIds = [...catalog.entries()]
            .filter(([, entry]) => entry.status === "recommended")
            .map(([id]) => id);
          const sliceIds = allRecommendedIds.slice(offset, offset + limit);
          const activeRunId = seedRunId || `run-session-${++overviewRunCreations}`;
          return Response.json(
            sliceIds.map((id) =>
              makeRawEngineBook(id, "recommended", activeRunId),
            ),
            {
              headers: {
                "X-Bookward-Recommendation-Run": activeRunId,
              },
            },
          );
        }

        const feedbackMatch = url.pathname.match(
          /^\/api\/recommendations\/(\d+)\/feedback$/,
        );
        if (feedbackMatch) {
          const id = Number(feedbackMatch[1]);
          const body = JSON.parse(String(init?.body ?? "{}")) as {
            action: string;
            run_id?: string;
          };
          recordedDecisionBodies.push({ id, body });
          const previousStatus = catalog.get(id)?.status ?? "recommended";
          const nextStatus =
            body.action === "save"
              ? "saved"
              : body.action === "reject"
                ? "rejected"
                : body.action === "maybe_later"
                  ? "maybe_later"
                  : "recommended";
          catalog.set(id, { status: nextStatus, priorStatus: previousStatus });
          const decisionId = ++nextDecisionId;
          decisionsById.set(decisionId, { bookId: id, previousStatus });
          return Response.json({
            id,
            status: nextStatus,
            decision_id: decisionId,
          });
        }

        const undoMatch = url.pathname.match(
          /^\/api\/recommendations\/(\d+)\/undo$/,
        );
        if (undoMatch) {
          const id = Number(undoMatch[1]);
          const body = JSON.parse(String(init?.body ?? "{}")) as {
            decision_id: number;
          };
          const record = decisionsById.get(body.decision_id);
          const restoredStatus = record?.previousStatus ?? "recommended";
          catalog.set(id, {
            status: restoredStatus,
            priorStatus: restoredStatus,
          });
          return Response.json({ id, status: restoredStatus });
        }

        const importMatch = url.pathname.match(
          /^\/api\/recommendations\/(\d+)\/import$/,
        );
        if (importMatch) {
          const id = Number(importMatch[1]);
          const body = init?.body
            ? (JSON.parse(String(init.body)) as Record<string, unknown>)
            : {};
          recordedImportBodies.push({ id, body });
          const currentStatus = catalog.get(id)?.status ?? "saved";
          const nextStatus = currentStatus === "read" ? "read" : "imported";
          catalog.set(id, { status: nextStatus, priorStatus: currentStatus });
          return Response.json({ id, status: nextStatus });
        }

        throw new Error(`Unexpected fetch URL: ${url.toString()}`);
      });
    vi.stubGlobal("fetch", fetchMock);

    let currentViewUrl = new URL("http://afterword.test/");
    let serverData = (await load({
      url: currentViewUrl,
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      books: TestBook[];
      decisions: TestBook[];
      recommendations_has_more: boolean;
    };
    loadCalls += 1;

    let activeRunIdOverride: string | null = null;
    let discoverSessionInitializedOverride = Boolean(
      serverData.recommendation_run_id,
    );
    let workspaceBooks: TestBook[] = [...serverData.books];
    let workspaceDecisions: TestBook[] = [...serverData.decisions];
    let additionalDiscoverBooks: TestBook[] = [];
    let additionalDecisionBooks: TestBook[] = [];
    let detachedBooks = new Map<number, TestBook>();
    let bookStatusOverrides: Record<number, string> = {};
    const undoSnapshots = new Map<number, TestBook>();
    let unfilteredDiscoverOffset = serverData.books.filter(
      (b) => b.status === "recommended",
    ).length;
    let unfilteredDiscoverHasMore = Boolean(serverData.recommendations_has_more);
    let discoverVisibleCount = 8;
    let previousBooksSnapshot: TestBook[] | null = serverData.books;
    let priorRunId = serverData.recommendation_run_id;

    const getActiveRunId = () =>
      activeRunIdOverride ?? serverData.recommendation_run_id;

    const getAllBooks = (): TestBook[] => {
      const byId = new Map<number, TestBook>();
      for (const raw of [
        ...workspaceBooks,
        ...workspaceDecisions,
        ...additionalDiscoverBooks,
        ...additionalDecisionBooks,
        ...detachedBooks.values(),
      ]) {
        if (!byId.has(raw.id)) {
          const override = bookStatusOverrides[raw.id];
          byId.set(
            raw.id,
            override === undefined ? raw : { ...raw, status: override },
          );
        }
      }
      return [...byId.values()];
    };

    const commitStatusDeltas = (updates: readonly BookStatusDelta[]) => {
      const slices: WorkspaceBookSlices<TestBook> = {
        serverBooks: workspaceBooks,
        serverDecisions: workspaceDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks,
        additionalDecisionBooks,
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks,
      };
      const applied = applyBookStatusDeltas(slices, updates, {
        fallbackSnapshots: undoSnapshots,
      });
      workspaceBooks = applied.serverBooks;
      workspaceDecisions = applied.serverDecisions;
      additionalDiscoverBooks = applied.additionalDiscoverBooks;
      additionalDecisionBooks = applied.additionalDecisionBooks;
      detachedBooks = applied.detachedBooks;
      unfilteredDiscoverOffset = applied.unfilteredDiscoverOffset;
      const cleaned = { ...bookStatusOverrides };
      for (const item of updates) {
        delete cleaned[item.id];
      }
      bookStatusOverrides = cleaned;
    };

    const runReload = async (url: URL, isDataRequest = true) => {
      currentViewUrl = url;
      const nextData = (await load({
        url: currentViewUrl,
        isDataRequest,
        locals: { user: null },
      } as never)) as typeof serverData;
      loadCalls += 1;
      const reconciled = reconcileDiscoverWorkspaceReload({
        previousBooksSnapshot,
        priorRunId,
        activeRunIdOverride,
        discoverSessionInitializedOverride,
        workspaceBooks,
        additionalDiscoverBooks,
        bookStatusOverrides,
        unfilteredDiscoverOffset,
        unfilteredDiscoverHasMore,
        nextBooks: nextData.books,
        nextDecisions: nextData.decisions,
        nextRunId: nextData.recommendation_run_id,
        nextRecommendationsHasMore: Boolean(nextData.recommendations_has_more),
      });
      if (reconciled) {
        activeRunIdOverride = reconciled.activeRunIdOverride;
        discoverSessionInitializedOverride =
          reconciled.discoverSessionInitializedOverride;
        workspaceBooks = reconciled.workspaceBooks;
        additionalDiscoverBooks = reconciled.additionalDiscoverBooks;
        bookStatusOverrides = reconciled.bookStatusOverrides;
        unfilteredDiscoverOffset = reconciled.unfilteredDiscoverOffset;
        unfilteredDiscoverHasMore = reconciled.unfilteredDiscoverHasMore;
      }
      workspaceDecisions = [...nextData.decisions];
      serverData = nextData;
      previousBooksSnapshot = nextData.books;
      priorRunId = getActiveRunId();
    };

    const simulatePendingAction = async (params: {
      key: string;
      actionUrl: string;
      formData: FormData;
      startOptimistic?: (fd: FormData) => OptimisticChange | void;
      serverAction: (fd: FormData) => unknown;
    }) => {
      const submit = createPendingActionSubmit<{
        delta?: { books?: BookStatusDelta[] };
        undo_id?: number;
      }>({
        key: params.key,
        setPending: () => undefined,
        startOptimistic: params.startOptimistic,
        announceError: (msg) => {
          throw new Error(msg);
        },
        flushTelemetry: () => Promise.resolve(),
        onSuccess: ({ data: responseData, reloadedWorkspace }) => {
          if (!reloadedWorkspace && responseData?.delta?.books) {
            commitStatusDeltas(responseData.delta.books);
          }
        },
      });
      const complete = await submit({
        action: new URL(params.actionUrl),
        formData: params.formData,
        formElement: undefined,
        submitter: null,
      } as never);
      const rawOutput = (await Promise.resolve(
        params.serverAction(params.formData),
      )) as Record<string, unknown>;
      const result: ActionResultLike = {
        type: "success",
        status: 200,
        data: rawOutput,
      };
      await complete!({
        result,
        update: async (opts?: { invalidateAll?: boolean }) => {
          if (opts?.invalidateAll !== false) {
            await runReload(currentViewUrl);
          }
        },
      } as never);
      return rawOutput;
    };

    const optimisticDecision = (fd: FormData): OptimisticChange | void => {
      const id = Number(fd.get("id"));
      const nextStatus = String(fd.get("status") ?? "");
      const targetBook = getAllBooks().find((item) => item.id === id);
      if (!targetBook) return;
      undoSnapshots.set(id, { ...targetBook });
      const previousOverride = bookStatusOverrides[id];
      bookStatusOverrides = { ...bookStatusOverrides, [id]: nextStatus };
      return {
        commit: () => {
          const next = { ...bookStatusOverrides };
          delete next[id];
          bookStatusOverrides = next;
        },
        rollback: () => {
          const next = { ...bookStatusOverrides };
          if (previousOverride === undefined) delete next[id];
          else next[id] = previousOverride;
          bookStatusOverrides = next;
        },
      };
    };

    // Paginate 24 -> 32 on run-session-1 via seed_run_id
    discoverVisibleCount = 24;
    const pageResponse = await getRecommendationsPage({
      url: new URL(
        `http://afterword.test/api/recommendations?status=recommended&limit=8&offset=${unfilteredDiscoverOffset}&seed_run_id=${getActiveRunId()}`,
      ),
    } as never);
    const pagePayload = (await pageResponse.json()) as {
      items: TestBook[];
      has_more: boolean;
      recommendation_run_id?: string;
    };
    const mergedSlice = mergeDiscoverPaginationSlice({
      existingBooks: workspaceBooks,
      additionalDiscoverBooks,
      incomingItems: pagePayload.items,
      hasMore: pagePayload.has_more,
      responseRunId: pagePayload.recommendation_run_id,
      activeRunId: getActiveRunId(),
      unfilteredDiscoverOffset,
      discoverVisibleCount,
      priorFilteredCount: 24,
      pageSize: 8,
    });
    additionalDiscoverBooks = mergedSlice.additionalDiscoverBooks;
    unfilteredDiscoverOffset = mergedSlice.unfilteredDiscoverOffset;
    unfilteredDiscoverHasMore = mergedSlice.unfilteredDiscoverHasMore;
    discoverVisibleCount = mergedSlice.discoverVisibleCount;
    expect(paginatedRunRequests).toEqual(["run-session-1:24:8"]);
    expect(unfilteredDiscoverOffset).toBe(32);

    // Perform 5 triage clicks across initial and paginated cards
    const fiveClicks: Array<[number, string]> = [
      [1, "saved"],
      [2, "rejected"],
      [3, "maybe_later"],
      [25, "saved"],
      [26, "rejected"],
    ];
    let lastDecisionOutput: Record<string, unknown> = {};
    for (const [bookId, status] of fiveClicks) {
      const fd = new FormData();
      fd.set("id", String(bookId));
      fd.set("status", status);
      if (status === "maybe_later") fd.set("defer_until", "2199-01-01");
      fd.set("run_id", getActiveRunId());
      lastDecisionOutput = await simulatePendingAction({
        key: `decide-${bookId}`,
        actionUrl: "http://afterword.test/?/decide",
        formData: fd,
        startOptimistic: optimisticDecision,
        serverAction: (body) =>
          actions.decide!({
            request: new Request("http://afterword.test", {
              method: "POST",
              body,
            }),
          } as never),
      });
    }

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(bookStatusOverrides).toEqual({});
    // 32 loaded minus 5 triaged = 27 live recommended cards -> next live offset is 27 (doesn't skip book 33!)
    expect(unfilteredDiscoverOffset).toBe(27);
    expect(
      recordedDecisionBodies.every(
        (entry) => entry.body.run_id === "run-session-1",
      ),
    ).toBe(true);

    // Paginate again after triaging 5 cards: offset=27 fetches books 33..36 without skipping any!
    const page2Response = await getRecommendationsPage({
      url: new URL(
        `http://afterword.test/api/recommendations?status=recommended&limit=8&offset=${unfilteredDiscoverOffset}&seed_run_id=${getActiveRunId()}`,
      ),
    } as never);
    const page2Payload = (await page2Response.json()) as {
      items: TestBook[];
      has_more: boolean;
      recommendation_run_id?: string;
    };
    const mergedSlice2 = mergeDiscoverPaginationSlice({
      existingBooks: workspaceBooks,
      additionalDiscoverBooks,
      incomingItems: page2Payload.items,
      hasMore: page2Payload.has_more,
      responseRunId: page2Payload.recommendation_run_id,
      activeRunId: getActiveRunId(),
      unfilteredDiscoverOffset,
      discoverVisibleCount,
      priorFilteredCount: 27,
      pageSize: 8,
    });
    additionalDiscoverBooks = mergedSlice2.additionalDiscoverBooks;
    unfilteredDiscoverOffset = mergedSlice2.unfilteredDiscoverOffset;
    unfilteredDiscoverHasMore = mergedSlice2.unfilteredDiscoverHasMore;
    expect(additionalDiscoverBooks.map((b) => b.id)).toContain(33);
    expect(additionalDiscoverBooks.map((b) => b.id)).toContain(36);
    expect(unfilteredDiscoverOffset).toBe(31);

    // Undo the 5th click (book 26) via createUndoDecisionSubmit
    const undoFd = new FormData();
    undoFd.set("id", "26");
    undoFd.set("decision_id", String(lastDecisionOutput.undo_id));
    const undoSubmit = createUndoDecisionSubmit<{
      delta?: { books?: BookStatusDelta[] };
    }>({
      key: `undo-${lastDecisionOutput.undo_id}`,
      setPending: () => undefined,
      startOptimistic: () => undefined,
      clearUndoKey: () => undefined,
      announceError: (msg) => {
        throw new Error(msg);
      },
      flushTelemetry: () => Promise.resolve(),
      onSuccess: (responseData) => {
        if (responseData?.delta?.books) {
          commitStatusDeltas(responseData.delta.books);
        }
      },
    });
    const undoHandle = await undoSubmit({
      formData: undoFd,
      submitter: null,
    } as never);
    const undoRaw = await actions.undoDecision!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: undoFd,
      }),
    } as never);
    await undoHandle!({
      result: { type: "success", status: 200, data: undoRaw },
      update: async (opts?: { invalidateAll?: boolean }) => {
        if (opts?.invalidateAll !== false) {
          await runReload(currentViewUrl);
        }
      },
    } as never);

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(getAllBooks().find((b) => b.id === 26)?.status).toBe("recommended");
    expect(unfilteredDiscoverOffset).toBe(32);

    // Submit `importLibrar` on book 1
    const importFd = new FormData();
    importFd.set("id", "1");
    importFd.set("run_id", "run-session-1");
    await simulatePendingAction({
      key: "import-1",
      actionUrl: "http://afterword.test/?/importLibrar",
      formData: importFd,
      serverAction: (body) =>
        actions.importLibrar!({
          request: new Request("http://afterword.test/?view=saved", {
            method: "POST",
            body,
          }),
        } as never),
    });

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(recordedImportBodies).toEqual([
      { id: 1, body: { run_id: "run-session-1" } },
    ]);
    expect(getAllBooks().find((b) => b.id === 1)?.status).toBe("imported");

    // Verify an already-read candidate keeps server-returned "read" on importLibrar
    catalog.set(25, { status: "read", priorStatus: "saved" });
    const importReadFd = new FormData();
    importReadFd.set("id", "25");
    importReadFd.set("run_id", "run-session-1");
    await simulatePendingAction({
      key: "import-25",
      actionUrl: "http://afterword.test/?/importLibrar",
      formData: importReadFd,
      serverAction: (body) =>
        actions.importLibrar!({
          request: new Request("http://afterword.test/?view=saved", {
            method: "POST",
            body,
          }),
        } as never),
    });
    expect(getAllBooks().find((b) => b.id === 25)?.status).toBe("read");

    // Simulate shallow-routed client invalidation (`isDataRequest: true`) -> requests metadata-only `view=sources`
    await runReload(new URL("http://afterword.test/"), true);

    const lastOverviewCall = [...fetchMock.mock.calls]
      .map(([arg]) => String(arg))
      .filter((u) => u.includes("/api/overview"))
      .pop();
    expect(lastOverviewCall).toContain(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources",
    );
    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(2);
    expect(bookStatusOverrides).toEqual({});
    expect(getAllBooks().find((b) => b.id === 1)?.status).toBe("imported");
    expect(getActiveRunId()).toBe("run-session-1");
    expect(unfilteredDiscoverOffset).toBe(32);
    expect(
      getAllBooks()
        .filter((b) => b.status === "recommended")
        .map((b) => b.id),
    ).toContain(36);
  });

  it("advances unfiltered and filtered cursors across mixed and zero-exposure pages while preserving exact-limit fallback and in-flight triage deltas", async () => {
    const requestedUrls: string[] = [];
    const unfilteredMixedDeferred = createDeferred<Response>();

    const fetchFn = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const raw = typeof input === "string" ? input : input.toString();
      requestedUrls.push(raw);
      const url = new URL(raw, "http://bookward.test");
      const search = url.searchParams.get("search") ?? "";
      const offset = Number(url.searchParams.get("offset") ?? "0");

      if (search === "solar") {
        if (offset === 0) {
          // Zero-exposure initial filtered page using legacy exact-limit fallback (no has_more field/header)
          return Promise.resolve(
            Response.json({
              items: Array.from({ length: 8 }, (_, idx) =>
                makeBook(500 + idx, "saved", ""),
              ),
            }),
          );
        }
        // Terminal filtered page with explicit header fallback
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [makeBook(520, "recommended", "run-solar-2")],
            }),
            {
              headers: {
                "Content-Type": "application/json",
                "X-Bookward-Has-More": "false",
                "X-Bookward-Recommendation-Run": "run-solar-2",
              },
            },
          ),
        );
      }

      if (offset === 8) {
        return unfilteredMixedDeferred.promise;
      }
      if (offset === 9) {
        // Zero-exposure page whose saved row (99) is already in workspaceShortlistBooks (excludedIds)
        return Promise.resolve(
          Response.json({
            items: [makeBook(99, "saved", "")],
            has_more: true,
            recommendation_run_id: "",
          }),
        );
      }
      return Promise.resolve(
        Response.json({
          items: Array.from({ length: 8 }, (_, idx) =>
            makeBook(300 + idx, "recommended", "run-unfiltered-tail"),
          ),
          has_more: false,
          recommendation_run_id: "run-unfiltered-tail",
        }),
      );
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "run-ssr-seed-9",
      workspaceBooks: [
        ...Array.from({ length: 8 }, (_, idx) =>
          makeBook(idx + 1, "recommended", "run-ssr-seed-9"),
        ),
        makeBook(99, "saved", ""),
      ],
      unfilteredDiscoverHasMore: true,
      fetchFn,
    });

    // 1. Unfiltered mixed page at offset=8 while book 1 is triaged to rejected in flight
    const mixedPromise = harness.controller.loadMore();
    harness.commitDeltas([{ id: 1, status: "rejected" }]);
    unfilteredMixedDeferred.resolve(
      Response.json({
        items: [
          makeBook(201, "recommended", "run-mixed-1"),
          makeBook(99, "saved", "run-mixed-1"),
        ],
        has_more: true,
        recommendation_run_id: "run-mixed-1",
      }),
    );
    await mixedPromise;
    // 8 initial + 2 incoming (201 + 99 excluded non-rec) - 1 triaged in-flight = offset 9
    expect(harness.state.unfilteredDiscoverOffset).toBe(9);
    expect(harness.getActiveRunId()).toBe("run-ssr-seed-9");

    // 2. Zero-exposure page at offset=9 with already-known shortlist item 99 advances to offset=10
    await harness.controller.loadMore();
    expect(harness.state.unfilteredDiscoverOffset).toBe(10);
    expect(harness.state.unfilteredDiscoverHasMore).toBe(true);

    // 3. Exact-limit terminal page at offset=10 stops hasMore
    await harness.controller.loadMore();
    expect(harness.state.unfilteredDiscoverOffset).toBe(18);
    expect(harness.state.unfilteredDiscoverHasMore).toBe(false);

    // 4. Filtered zero-exposure initial page (exact-limit fallback -> hasMore=true, offset=8) then terminal page
    harness.state.search = "solar";
    await harness.controller.reloadFiltered();
    expect(harness.state.filteredDiscoverBooks).toEqual([]);
    expect(harness.state.filteredDiscoverOffset).toBe(8);
    expect(harness.state.filteredDiscoverHasMore).toBe(true);

    await harness.controller.loadMore();
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([520]);
    expect(harness.state.filteredDiscoverOffset).toBe(9);
    expect(harness.state.filteredDiscoverHasMore).toBe(false);

    expect(requestedUrls).toEqual([
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-ssr-seed-9",
      "/api/recommendations?status=recommended&limit=8&offset=9&seed_run_id=run-ssr-seed-9",
      "/api/recommendations?status=recommended&limit=8&offset=10&seed_run_id=run-ssr-seed-9",
      "/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-ssr-seed-9&search=solar",
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-ssr-seed-9&search=solar",
    ]);

    // 5. reapplyCommittedDeltasAfter preserves non-recommended Discover cursor and patches stale archive slices + offsets
    const preReloadWorkspace = [...harness.state.workspaceBooks];
    const discoverReloadSeq = harness.controller.beginReload();
    harness.commitDeltas([{ id: 2, status: "rejected" }]);
    harness.state.workspaceBooks = preReloadWorkspace;
    harness.state.unfilteredDiscoverOffset = 18;
    harness.controller.reapplyCommittedDeltasAfter(discoverReloadSeq);
    expect(harness.state.unfilteredDiscoverOffset).toBe(17);

    harness.state.queriedDecisionBooks = [
      { ...makeBook(801, "maybe_later", ""), defer_until: "2199-01-01" },
      { ...makeBook(802, "maybe_later", ""), defer_until: "2199-01-01" },
    ];
    harness.state.queriedDecisionOffset = 2;
    harness.state.queriedDecisionApiStatus = "waiting";
    harness.state.hasLoadedQueriedDecisions = true;
    const archiveSeq = harness.controller.beginReload();
    harness.commitDeltas([{ id: 801, status: "saved" }]);
    // Simulate stale archive page arriving with both 801 and 802 before reapplying deltas
    harness.state.queriedDecisionBooks = [
      { ...makeBook(801, "maybe_later", ""), defer_until: "2199-01-01" },
      { ...makeBook(802, "maybe_later", ""), defer_until: "2199-01-01" },
    ];
    harness.state.queriedDecisionOffset = 2;
    harness.controller.reapplyCommittedDeltasAfter(archiveSeq);
    expect(
      harness.state.queriedDecisionBooks
        .filter((b) => b.status === "maybe_later")
        .map((b) => b.id),
    ).toEqual([802]);
    expect(harness.state.queriedDecisionOffset).toBe(1);
  });

  it("reconciles Undo after switching filters and drops or merges stale cached responses during Undo and backup restore", async () => {
    const filterBDeferred = createDeferred<Response>();
    const staleBeforeBackupRestore = createDeferred<Response>();
    let mode: "normal" | "backup-restore" = "normal";

    const sharedDualGenre: TestBook = {
      ...makeBook(2, "recommended", "run-unfiltered-seed", 96),
      genres: ["Science Fiction", "Fantasy"],
    };
    const scifiOnlyFilteredCard: TestBook = {
      ...makeBook(90, "recommended", "run-filter-scifi", 95),
      genres: ["Science Fiction"],
    };
    const fantasyAnchor: TestBook = {
      ...makeBook(30, "recommended", "run-filter-fantasy", 91),
      genres: ["Fantasy"],
    };

    const harness = createSessionHarness({
      ssrRunId: "run-unfiltered-seed",
      workspaceBooks: [
        sharedDualGenre,
        {
          ...makeBook(3, "recommended", "run-unfiltered-seed", 92),
          genres: ["Science Fiction"],
        },
      ],
      workspaceShortlistBooks: [],
      unfilteredDiscoverHasMore: true,
      activeFilterMatcher: (item) => {
        const activeGenre = harness.state.genre.trim().toLowerCase();
        if (!activeGenre) return true;
        return (item.genres ?? []).some(
          (genre) => genre.toLowerCase() === activeGenre,
        );
      },
      fetchFn: (async (input, init) => {
        const url = new URL(String(input), "http://afterword.test");
        const genre = url.searchParams.get("genre") ?? "";
        if (mode === "backup-restore") {
          init?.signal?.addEventListener("abort", () => {
            staleBeforeBackupRestore.reject(
              new DOMException("Aborted", "AbortError"),
            );
          });
          return staleBeforeBackupRestore.promise;
        }
        if (genre === "Science Fiction") {
          return new Response(
            JSON.stringify({
              items: [
                {
                  ...sharedDualGenre,
                  recommendation_run_id: "run-filter-scifi",
                },
                scifiOnlyFilteredCard,
              ],
              has_more: false,
              recommendation_run_id: "run-filter-scifi",
            }),
            {
              status: 200,
              headers: {
                "content-type": "application/json",
                "x-bookward-has-more": "false",
                "x-bookward-recommendation-run": "run-filter-scifi",
              },
            },
          );
        }
        if (genre === "Fantasy") {
          return filterBDeferred.promise;
        }
        throw new Error(`Unexpected fetch URL: ${url.toString()}`);
      }) as typeof fetch,
    });

    // 1. Load Filter A (Science Fiction)
    harness.state.genre = "Science Fiction";
    await harness.controller.reloadFiltered();
    expect(
      harness.state.filteredDiscoverBooks.map((b) => [
        b.id,
        b.recommendation_run_id,
      ]),
    ).toEqual([
      [2, "run-filter-scifi"],
      [90, "run-filter-scifi"],
    ]);

    // Capture per-slice run IDs prior to triaging books 2 and 90 in Filter A
    const sliceRunIds = new Map([
      [
        2,
        {
          unfilteredRunId: "run-unfiltered-seed",
          filteredRunId: "run-filter-scifi",
          filteredKey: "::science fiction",
        },
      ],
      [
        90,
        {
          filteredRunId: "run-filter-scifi",
          filteredKey: "::science fiction",
        },
      ],
    ]);

    // Triage books 2 and 90 to "saved" while in Filter A
    const afterSave = applyBookStatusDeltas(
      {
        serverBooks: harness.state.workspaceBooks,
        serverShortlistBooks: harness.state.workspaceShortlistBooks,
        serverDecisions: harness.state.workspaceDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: harness.state.additionalDiscoverBooks,
        additionalDecisionBooks: harness.state.additionalDecisionBooks,
        filteredDiscoverBooks: harness.state.filteredDiscoverBooks,
        queriedDecisionBooks: harness.state.queriedDecisionBooks,
        detachedBooks: harness.state.detachedBooks,
      },
      [
        { id: 2, status: "saved" },
        { id: 90, status: "saved" },
      ],
      {
        activeFilteredKey: "::science fiction",
        hasLoadedActiveFilter: true,
      },
    );
    harness.state.workspaceBooks = afterSave.serverBooks;
    harness.state.workspaceShortlistBooks = afterSave.serverShortlistBooks;
    harness.state.filteredDiscoverBooks = afterSave.filteredDiscoverBooks;
    harness.state.detachedBooks = afterSave.detachedBooks;
    harness.controller.recordCommittedDeltas([
      { id: 2, status: "saved" },
      { id: 90, status: "saved" },
    ]);

    // 2a. Switch to Filter B (Fantasy) and begin optimistic Undo (bookStatusOverrides[2] = "recommended"):
    // If a stale pre-triage cached response arrives WHILE Undo is still optimistic (before commit),
    // carrying book 2 with a stale run ID ("run-stale-pre-triage-fantasy"), it must NOT inject that stale run ID!
    harness.state.genre = "Fantasy";
    const filterBOptimisticPromise = harness.controller.reloadFiltered();
    harness.state.bookStatusOverrides = { 2: "recommended", 90: "recommended" };
    harness.state.pendingOverrideIds = new Set([2, 90]);

    filterBDeferred.resolve(
      new Response(
        JSON.stringify({
          items: [
            {
              ...sharedDualGenre,
              recommendation_run_id: "run-stale-pre-triage-fantasy",
            },
            fantasyAnchor,
          ],
          has_more: false,
          recommendation_run_id: "run-filter-fantasy",
        }),
        {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-has-more": "false",
            "x-bookward-recommendation-run": "run-filter-fantasy",
          },
        },
      ),
    );
    await filterBOptimisticPromise;
    // Stale pre-triage book 2 is excluded from filteredDiscoverBooks until Undo actually commits!
    expect(
      harness.state.filteredDiscoverBooks.map((b) => [
        b.id,
        b.recommendation_run_id,
      ]),
    ).toEqual([[30, "run-filter-fantasy"]]);

    // 2b. Also exercise a stale cached response resolving AFTER Undo commits (started before Undo committed)
    const secondFilterBDeferred = createDeferred<Response>();
    filterBDeferred.promise = secondFilterBDeferred.promise;
    const filterBPreCommitPromise = harness.controller.reloadFiltered();

    // Commit Undo of books 2 and 90 while Filter B's stale cached response is in flight
    delete harness.state.bookStatusOverrides[2];
    delete harness.state.bookStatusOverrides[90];
    harness.state.pendingOverrideIds.clear();
    const afterUndo = applyBookStatusDeltas(
      {
        serverBooks: harness.state.workspaceBooks,
        serverShortlistBooks: harness.state.workspaceShortlistBooks,
        serverDecisions: harness.state.workspaceDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks: harness.state.additionalDiscoverBooks,
        additionalDecisionBooks: harness.state.additionalDecisionBooks,
        filteredDiscoverBooks: harness.state.filteredDiscoverBooks,
        queriedDecisionBooks: harness.state.queriedDecisionBooks,
        detachedBooks: harness.state.detachedBooks,
      },
      [
        { id: 2, status: "recommended" },
        { id: 90, status: "recommended" },
      ],
      {
        sliceRunIds,
        activeFilteredKey: "::fantasy",
        hasLoadedActiveFilter: true,
        activeFilterMatcher: (item) =>
          (item.genres ?? []).some((g) => g.toLowerCase() === "fantasy"),
      },
    );
    harness.state.workspaceBooks = afterUndo.serverBooks;
    harness.state.workspaceShortlistBooks = afterUndo.serverShortlistBooks;
    harness.state.filteredDiscoverBooks = afterUndo.filteredDiscoverBooks;
    harness.state.detachedBooks = afterUndo.detachedBooks;
    harness.controller.recordCommittedDeltas(
      [
        { id: 2, status: "recommended" },
        { id: 90, status: "recommended" },
      ],
      undefined,
      sliceRunIds,
    );

    // Resolve Filter B's stale cached response (only contains book 30 because book 2 was saved when requested)
    secondFilterBDeferred.resolve(
      new Response(
        JSON.stringify({
          items: [fantasyAnchor],
          has_more: false,
          recommendation_run_id: "run-filter-fantasy",
        }),
        {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-has-more": "false",
            "x-bookward-recommendation-run": "run-filter-fantasy",
          },
        },
      ),
    );
    await filterBPreCommitPromise;

    // Book 2 matches Fantasy and was restored after requestSeq -> merged in score order with "" run ID (no Filter A leak).
    // Book 90 (Sci-Fi only) stays out of Filter B and gets "" run ID in workspaceBooks.
    expect(
      harness.state.filteredDiscoverBooks.map((b) => [
        b.id,
        b.recommendation_run_id,
      ]),
    ).toEqual([
      [2, ""],
      [30, "run-filter-fantasy"],
    ]);
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 2)
        ?.recommendation_run_id,
    ).toBe("run-unfiltered-seed");
    expect(
      harness.state.workspaceBooks.find((b) => b.id === 90)
        ?.recommendation_run_id,
    ).toBe("");

    // 3. Stale cached response arriving during backup restore (`restore-backup` calls resetForProfile before reload)
    harness.state.genre = "";
    harness.controller.abortFiltered();
    mode = "backup-restore";
    const inFlightBeforeRestore = harness.controller.loadMore();

    // User initiates restore-backup -> +page.svelte calls discoverSession.resetForProfile()
    harness.controller.resetForProfile();

    // Even if a pre-restore cached response resolves or aborts, it cannot overwrite post-restore state
    staleBeforeBackupRestore.resolve(
      new Response(
        JSON.stringify({
          items: [
            makeBook(999, "recommended", "run-stale-cached-pre-restore", 99),
          ],
          has_more: true,
          recommendation_run_id: "run-stale-cached-pre-restore",
        }),
        {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
            "x-bookward-recommendation-run": "run-stale-cached-pre-restore",
          },
        },
      ),
    );
    const staleOutcome = await inFlightBeforeRestore;
    expect(staleOutcome?.status).not.toBe("ready");
    expect(
      harness.state.additionalDiscoverBooks.some((b) => b.id === 999),
    ).toBe(false);
    expect(harness.state.activeRunIdOverride).not.toBe(
      "run-stale-cached-pre-restore",
    );
  });

  it("leaves candidate attribution and workspace invalidation untouched for detached Librarr downloads", () => {
    expect(
      resolveLibrarrDownloadReconciliation(
        { candidate: { id: 101, status: "imported" } },
        { detached: true },
      ),
    ).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: false,
    });

    expect(resolveLibrarrDownloadReconciliation({}, { detached: true })).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 101, status: "imported" },
      }),
    ).toEqual({
      candidateId: 101,
      candidateStatus: "imported",
      shouldInvalidate: false,
    });

    expect(resolveLibrarrDownloadReconciliation({})).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: true,
    });
  });

  it("gates loadMore during digestVisible previews and preserves filtered pending/error state across Discover refreshes", async () => {
    const refreshFailDeferred = createDeferred<Response>();
    const refreshOkDeferred = createDeferred<Response>();
    const filteredReloadDeferred = createDeferred<Response>();
    let callNum = 0;

    const fetchFn = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(
        typeof input === "string" ? input : input.toString(),
        "http://bookward.test",
      );
      if (url.searchParams.get("genre") === "Science Fiction") {
        return filteredReloadDeferred.promise;
      }
      callNum += 1;
      return callNum === 1
        ? refreshFailDeferred.promise
        : refreshOkDeferred.promise;
    }) as unknown as typeof fetch;

    let digestVisible = true;
    const scifiCard: TestBook = {
      ...makeBook(501, "recommended", "run-scifi-1", 94),
      genres: ["Science Fiction"],
    };
    const romanceCard: TestBook = {
      ...makeBook(502, "recommended", "run-unfiltered-1", 97),
      genres: ["Romance"],
    };

    let controller!: ReturnType<typeof createDiscoverSessionController<TestBook>>;
    const state = {
      workspaceBooks: [romanceCard],
      workspaceDecisions: [] as TestBook[],
      additionalDiscoverBooks: [] as TestBook[],
      additionalDecisionBooks: [] as TestBook[],
      filteredDiscoverBooks: [scifiCard],
      queriedDecisionBooks: [
        { ...makeBook(601, "rejected", "", 85), genres: ["Science Fiction"] },
      ] as TestBook[],
      detachedBooks: new Map<number, TestBook>(),
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: true,
      filteredDiscoverOffset: 1,
      filteredDiscoverHasMore: true,
      filteredDiscoverLoadedKey: "\u0000science fiction",
      filteredDiscoverPending: false,
      unfilteredDecisionOffset: 0,
      queriedDecisionOffset: 1,
      discoverVisibleCount: 8,
      activeRunIdOverride: "run-ssr-1" as string | null,
      discoverSessionInitializedOverride: true,
      discoverSessionStarting: false,
      discoverLoading: false,
      discoverLoadError: "",
      discoverRunRetryMode: "none",
      genre: "",
    };

    controller = createDiscoverSessionController<TestBook>({
      pageSize: 8,
      initialLimit: 24,
      fallbackError: "Recommendations could not be loaded.",
      fetchFn,
      onRefreshReady: () => {
        if (!digestVisible && Boolean(state.genre.trim())) {
          void controller.reloadFiltered();
        }
      },
      getContext: () => ({
        profileId: "default",
        activeView: "discover",
        hasActiveFilter: !digestVisible && Boolean(state.genre.trim()),
        activeFilterKey: `\u0000${state.genre.trim().toLowerCase()}`,
        search: "",
        genre: state.genre,
        digestRequested: false,
        digestVisible,
        ssrRunId: "run-ssr-1",
      }),
      getSlices: () => ({
        workspaceBooks: state.workspaceBooks,
        workspaceDecisions: state.workspaceDecisions,
        workspaceDigestBooks: undefined,
        additionalDiscoverBooks: state.additionalDiscoverBooks,
        additionalDecisionBooks: state.additionalDecisionBooks,
        filteredDiscoverBooks: state.filteredDiscoverBooks,
        queriedDecisionBooks: state.queriedDecisionBooks,
        detachedBooks: state.detachedBooks,
        unfilteredDiscoverOffset: state.unfilteredDiscoverOffset,
        unfilteredDiscoverHasMore: state.unfilteredDiscoverHasMore,
        filteredDiscoverOffset: state.filteredDiscoverOffset,
        filteredDiscoverHasMore: state.filteredDiscoverHasMore,
        filteredDiscoverLoadedKey: state.filteredDiscoverLoadedKey,
        unfilteredDecisionOffset: state.unfilteredDecisionOffset,
        queriedDecisionOffset: state.queriedDecisionOffset,
        discoverVisibleCount: state.discoverVisibleCount,
        discoverViewCount: 16,
        activeRunIdOverride: state.activeRunIdOverride,
        discoverSessionInitializedOverride:
          state.discoverSessionInitializedOverride,
        discoverLoading: state.discoverLoading,
        filteredDiscoverPending: state.filteredDiscoverPending,
        activeFilterMatcher: (book) => (book.genres ?? []).includes(state.genre),
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: true,
        queriedDecisionMatcher: (book) =>
          (book.genres ?? []).includes("Science Fiction"),
      }),
      applyState: (patch) => {
        Object.assign(state, patch);
      },
    });

    // 1. digestVisible=true blocks loadMore even when discoverVisibleCount < discoverViewCount and unfilteredDiscoverHasMore=true
    const blockedDigestLoad = await controller.loadMore();
    expect(blockedDigestLoad).toBeUndefined();
    expect(fetchFn).not.toHaveBeenCalled();

    // 2. Exit digest mode, activate Science Fiction filter, and run refresh that fails upstream
    digestVisible = false;
    state.genre = "Science Fiction";
    state.filteredDiscoverLoadedKey = "";
    const failRefreshPromise = controller.startOrRefreshRun(true);
    expect(state.discoverSessionStarting).toBe(true);
    expect(state.filteredDiscoverPending).toBe(true);

    // Commit a non-matching Romance decision delta while refresh is in flight
    controller.recordCommittedDeltas(
      [{ id: 502, status: "rejected" }],
      new Map([[502, romanceCard]]),
    );

    refreshFailDeferred.resolve(
      Response.json({ detail: "Refresh failed upstream" }, { status: 503 }),
    );
    const failOutcome = await failRefreshPromise;
    expect(failOutcome).toEqual({
      status: "error",
      message: "Refresh failed upstream",
    });
    expect(state.discoverSessionStarting).toBe(false);
    expect(state.filteredDiscoverPending).toBe(false);
    expect(state.discoverLoadError).toBe("Refresh failed upstream");
    expect(state.discoverRunRetryMode).toBe("refresh");
    expect(state.filteredDiscoverBooks.map((b) => b.id)).toEqual([501]);

    // 3. Retry refresh -> succeeds, triggers reloadFiltered, and keeps non-matching Romance delta out of queriedDecisionBooks
    const retryPromise = controller.retry();
    expect(state.discoverSessionStarting).toBe(true);
    expect(state.filteredDiscoverPending).toBe(true);
    refreshOkDeferred.resolve(
      Response.json({
        items: [
          makeBook(503, "recommended", "run-refresh-ok", 98),
        ],
        has_more: false,
        recommendation_run_id: "run-refresh-ok",
      }),
    );
    await retryPromise;
    expect(state.queriedDecisionBooks.map((b) => b.id)).toEqual([601]);
    expect(state.queriedDecisionOffset).toBe(1);

    filteredReloadDeferred.resolve(
      Response.json({
        items: [
          {
            ...makeBook(504, "recommended", "run-scifi-2", 95),
            genres: ["Science Fiction"],
          },
        ],
        has_more: false,
        recommendation_run_id: "run-scifi-2",
      }),
    );
    await vi.waitFor(() => {
      expect(state.filteredDiscoverLoadedKey).toBe("\u0000science fiction");
    });
    expect(state.filteredDiscoverPending).toBe(false);
    expect(state.filteredDiscoverBooks.map((b) => b.id)).toEqual([504]);
  });

  it("forwards source_id on filtered Discover fetches and resets continuation seeds when switching sources", async () => {
    const requestedUrls: string[] = [];
    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requestedUrls.push(url);
      const parsed = new URL(url, "http://bookward.test");
      const sourceId = parsed.searchParams.get("source_id");
      const offset = Number(parsed.searchParams.get("offset") ?? "0");
      if (sourceId === "7" && offset === 0) {
        return Response.json({
          items: Array.from({ length: 8 }, (_, idx) => ({
            ...makeBook(701 + idx, "recommended", "run-source-7", 95 - idx),
            source_id: 7,
          })),
          has_more: true,
          recommendation_run_id: "run-source-7",
        });
      }
      if (sourceId === "7" && offset === 8) {
        return Response.json({
          items: [
            {
              ...makeBook(709, "recommended", "run-source-7", 80),
              source_id: 7,
            },
          ],
          has_more: false,
          recommendation_run_id: "run-source-7",
        });
      }
      if (sourceId === "9" && offset === 0) {
        return Response.json({
          items: [
            {
              ...makeBook(901, "recommended", "run-source-9", 94),
              source_id: 9,
            },
          ],
          has_more: false,
          recommendation_run_id: "run-source-9",
        });
      }
      return Response.json({
        items: [],
        has_more: false,
        recommendation_run_id: "run-empty",
      });
    }) as unknown as typeof fetch;

    const state = {
      profileId: "profile-a",
      activeView: "discover",
      search: "",
      genre: "",
      sourceId: 7 as number | null,
      digestRequested: false,
      ssrRunId: "run-unfiltered-ssr",
      workspaceBooks: [makeBook(1, "recommended", "run-unfiltered-ssr", 99)],
      workspaceDecisions: [] as TestBook[],
      additionalDiscoverBooks: [] as TestBook[],
      additionalDecisionBooks: [] as TestBook[],
      filteredDiscoverBooks: [] as TestBook[],
      queriedDecisionBooks: [] as TestBook[],
      detachedBooks: new Map<number, TestBook>(),
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: true,
      filteredDiscoverOffset: 0,
      filteredDiscoverHasMore: false,
      filteredDiscoverLoadedKey: "",
      filteredDiscoverPending: false,
      unfilteredDecisionOffset: 0,
      queriedDecisionOffset: 0,
      discoverVisibleCount: 8,
      activeRunIdOverride: null as string | null,
      discoverSessionInitializedOverride: true,
      discoverSessionStarting: false,
      discoverLoading: false,
      discoverLoadError: "",
      discoverRunRetryMode: "none" as DiscoverRunRetryMode,
      recommendationsImmediate: false,
    };

    const filterKey = () =>
      `${state.search}\u0000${state.genre}\u0000${state.sourceId ?? ""}`;

    const controller = createDiscoverSessionController<TestBook>({
      pageSize: 8,
      initialLimit: 24,
      fetchFn,
      getContext: () => ({
        profileId: state.profileId,
        headers: { "x-bookward-profile": state.profileId },
        activeView: state.activeView,
        hasActiveFilter: Boolean(state.search || state.genre || state.sourceId),
        activeFilterKey: filterKey(),
        search: state.search,
        genre: state.genre,
        sourceId: state.sourceId,
        digestRequested: state.digestRequested,
        ssrRunId: state.ssrRunId,
      }),
      getSlices: () => ({
        workspaceBooks: state.workspaceBooks,
        workspaceDecisions: state.workspaceDecisions,
        workspaceDigestBooks: undefined,
        additionalDiscoverBooks: state.additionalDiscoverBooks,
        additionalDecisionBooks: state.additionalDecisionBooks,
        filteredDiscoverBooks: state.filteredDiscoverBooks,
        queriedDecisionBooks: state.queriedDecisionBooks,
        detachedBooks: state.detachedBooks,
        unfilteredDiscoverOffset: state.unfilteredDiscoverOffset,
        unfilteredDiscoverHasMore: state.unfilteredDiscoverHasMore,
        filteredDiscoverOffset: state.filteredDiscoverOffset,
        filteredDiscoverHasMore: state.filteredDiscoverHasMore,
        filteredDiscoverLoadedKey: state.filteredDiscoverLoadedKey,
        unfilteredDecisionOffset: state.unfilteredDecisionOffset,
        queriedDecisionOffset: state.queriedDecisionOffset,
        discoverVisibleCount: state.discoverVisibleCount,
        discoverViewCount: state.filteredDiscoverBooks.length,
        activeRunIdOverride: state.activeRunIdOverride,
        discoverSessionInitializedOverride:
          state.discoverSessionInitializedOverride,
        discoverSessionStarting: state.discoverSessionStarting,
        discoverLoading: state.discoverLoading,
        filteredDiscoverPending: state.filteredDiscoverPending,
        activeFilterMatcher: () => true,
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: false,
      }),
      applyState: (patch) => {
        Object.assign(state, patch);
      },
    });

    // 1. Initial fetch for source 7 omits the unfiltered SSR seed_run_id.
    await controller.fetchInitialFiltered(
      filterKey(),
      state.search,
      state.genre,
      state.sourceId,
    );
    expect(requestedUrls[0]).toContain("source_id=7");
    expect(requestedUrls[0]).toContain("offset=0");
    expect(requestedUrls[0]).not.toContain("seed_run_id=");
    expect(state.filteredDiscoverBooks).toHaveLength(8);
    expect(state.filteredDiscoverHasMore).toBe(true);

    // 2. Paginating within source 7 reuses run-source-7 as seed_run_id.
    await controller.loadMore();
    expect(requestedUrls[1]).toContain("source_id=7");
    expect(requestedUrls[1]).toContain("offset=8");
    expect(requestedUrls[1]).toContain("seed_run_id=run-source-7");
    expect(state.filteredDiscoverBooks).toHaveLength(9);

    // 3. Switching to source 9 resets continuation seed_run_id and starts at offset=0.
    state.sourceId = 9;
    await controller.fetchInitialFiltered(
      filterKey(),
      state.search,
      state.genre,
      state.sourceId,
    );
    expect(requestedUrls[2]).toContain("source_id=9");
    expect(requestedUrls[2]).toContain("offset=0");
    expect(requestedUrls[2]).not.toContain("seed_run_id=");
    expect(state.filteredDiscoverBooks.map((b) => b.id)).toEqual([901]);
  });

  it("advances past duplicate-only continuation slices without stalling in unfiltered and filtered Discover modes", async () => {
    // 1. Direct mergeDiscoverPaginationSlice unit check for duplicate-only slice
    const page1 = Array.from({ length: 8 }, (_, idx) =>
      makeBook(idx + 1, "recommended", "run-dup-seed"),
    );
    const mergedDup = mergeDiscoverPaginationSlice({
      existingBooks: page1,
      additionalDiscoverBooks: [],
      incomingItems: page1,
      hasMore: true,
      responseRunId: "run-dup-p2",
      activeRunId: "run-dup-seed",
      unfilteredDiscoverOffset: 8,
      discoverVisibleCount: 8,
      priorFilteredCount: 8,
      pageSize: 8,
    });
    expect(mergedDup.additionalDiscoverBooks).toEqual([]);
    expect(mergedDup.unfilteredDiscoverOffset).toBe(16);
    expect(mergedDup.unfilteredDiscoverHasMore).toBe(true);

    // 2. Controller unfiltered & filtered loadMore() recover from duplicate-only slices instead of looping on offset=8
    const requestedUrls: string[] = [];
    const fetchFn = vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      const parsed = new URL(url, "http://bookward.test");
      const offset = Number(parsed.searchParams.get("offset") ?? "0");
      const search = parsed.searchParams.get("search") ?? "";
      if (search === "dune") {
        if (offset === 0) {
          return Promise.resolve(
            Response.json({
              items: Array.from({ length: 8 }, (_, idx) =>
                makeBook(901 + idx, "recommended", "run-filtered-dup-seed"),
              ),
              has_more: true,
              recommendation_run_id: "run-filtered-dup-seed",
            }),
          );
        }
        if (offset === 8) {
          // Duplicate-only filtered slice
          return Promise.resolve(
            Response.json({
              items: Array.from({ length: 8 }, (_, idx) =>
                makeBook(901 + idx, "recommended", "run-filtered-dup-p2"),
              ),
              has_more: true,
              recommendation_run_id: "run-filtered-dup-p2",
            }),
          );
        }
        return Promise.resolve(
          Response.json({
            items: [makeBook(920, "recommended", "run-filtered-dup-p3")],
            has_more: false,
            recommendation_run_id: "run-filtered-dup-p3",
          }),
        );
      }
      if (offset === 8) {
        // Duplicate-only unfiltered slice
        return Promise.resolve(
          Response.json({
            items: page1,
            has_more: true,
            recommendation_run_id: "run-dup-p2",
          }),
        );
      }
      return Promise.resolve(
        Response.json({
          items: [makeBook(101, "recommended", "run-dup-p3")],
          has_more: false,
          recommendation_run_id: "run-dup-p3",
        }),
      );
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "run-dup-seed",
      workspaceBooks: page1,
      unfilteredDiscoverHasMore: true,
      fetchFn,
    });

    // Unfiltered: offset=8 returns only already-seen items -> advances to offset=16 -> next loadMore fetches offset=16 and terminates
    await harness.controller.loadMore();
    expect(harness.state.unfilteredDiscoverOffset).toBe(16);
    expect(harness.state.unfilteredDiscoverHasMore).toBe(true);

    await harness.controller.loadMore();
    expect(harness.state.additionalDiscoverBooks.map((b) => b.id)).toEqual([101]);
    expect(harness.state.unfilteredDiscoverHasMore).toBe(false);

    // Filtered: offset=0 loads 901..908, offset=8 returns duplicate-only 901..908 -> advances to offset=16 -> next loadMore fetches offset=16 and terminates
    harness.state.search = "dune";
    await harness.controller.reloadFiltered();
    expect(harness.state.filteredDiscoverOffset).toBe(8);
    expect(harness.state.filteredDiscoverHasMore).toBe(true);

    await harness.controller.loadMore();
    expect(harness.state.filteredDiscoverOffset).toBe(16);
    expect(harness.state.filteredDiscoverHasMore).toBe(true);

    await harness.controller.loadMore();
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toContain(920);
    expect(harness.state.filteredDiscoverHasMore).toBe(false);

    expect(requestedUrls).toEqual([
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-dup-seed",
      "/api/recommendations?status=recommended&limit=8&offset=16&seed_run_id=run-dup-seed",
      "/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-dup-seed&search=dune",
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-filtered-dup-seed&search=dune",
      "/api/recommendations?status=recommended&limit=8&offset=16&seed_run_id=run-filtered-dup-seed&search=dune",
    ]);
  });

  it("prioritizes filtered and filtered-pagination retry modes on uninitialized source-link sessions while keeping initial and unfiltered retries scoped to startOrRefreshRun(false)", async () => {
    const requestedUrls: string[] = [];
    let shouldFail = true;

    const fetchFn = ((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      requestedUrls.push(`${url.pathname}${url.search}`);
      if (shouldFail) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "Temporary source failure" }), {
            status: 503,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      const offset = Number(url.searchParams.get("offset") ?? "0");
      const sourceId = url.searchParams.get("source_id");
      const search = url.searchParams.get("search") ?? "";
      if (sourceId && offset > 0) {
        return Promise.resolve(
          Response.json({
            items: [makeBook(802, "recommended", "run-source-7")],
            has_more: false,
            recommendation_run_id: "run-source-7",
          }),
        );
      }
      if (sourceId || search) {
        return Promise.resolve(
          Response.json({
            items: [makeBook(801, "recommended", "run-source-7")],
            has_more: true,
            recommendation_run_id: "run-source-7",
          }),
        );
      }
      return Promise.resolve(
        Response.json({
          items: [makeBook(901, "recommended", "run-unfiltered-1")],
          has_more: false,
          recommendation_run_id: "run-unfiltered-1",
        }),
      );
    }) as unknown as typeof fetch;

    const harness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [],
      fetchFn,
    });

    // Simulate opening /?source=7 where no unfiltered run has been initialized yet.
    expect(harness.getActiveRunId()).toBe("");
    expect(harness.state.discoverSessionInitializedOverride).toBe(false);
    harness.state.sourceId = 7;
    harness.state.search = "orbit";

    // 1. Filtered search fails -> retryMode="filtered" -> retry() must call reloadFiltered(), NOT startOrRefreshRun(false).
    shouldFail = true;
    await harness.controller.reloadFiltered();
    expect(harness.state.discoverRunRetryMode).toBe("filtered");
    expect(harness.state.discoverLoadError).toBe("Temporary source failure");
    expect(harness.state.filteredDiscoverPending).toBe(false);

    shouldFail = false;
    await harness.controller.retry();
    expect(requestedUrls.at(-1)).toBe(
      "/api/recommendations?status=recommended&limit=8&offset=0&search=orbit&source_id=7",
    );
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.state.filteredDiscoverPending).toBe(false);
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([801]);
    expect(harness.state.discoverSessionInitializedOverride).toBe(false);
    expect(harness.getActiveRunId()).toBe("");

    // 2. Filtered pagination fails while unfiltered session is still uninitialized -> retryMode="filtered-pagination" -> retry() must call loadMore().
    harness.state.discoverVisibleCount = 8;
    shouldFail = true;
    await harness.controller.loadMore();
    expect(harness.state.discoverRunRetryMode).toBe("filtered-pagination");
    expect(harness.state.discoverLoadError).toBe("Temporary source failure");

    shouldFail = false;
    await harness.controller.retry();
    expect(requestedUrls.at(-1)).toBe(
      "/api/recommendations?status=recommended&limit=8&offset=1&seed_run_id=run-source-7&search=orbit&source_id=7",
    );
    expect(harness.state.discoverLoadError).toBe("");
    expect(harness.state.discoverRunRetryMode).toBe("none");
    expect(harness.state.filteredDiscoverPending).toBe(false);
    expect(harness.state.filteredDiscoverBooks.map((b) => b.id)).toEqual([
      801, 802,
    ]);
    expect(harness.state.discoverSessionInitializedOverride).toBe(false);

    // 3. Explicit retryMode="initial" still routes to startOrRefreshRun(false) even when filters are active.
    shouldFail = true;
    await harness.controller.startOrRefreshRun(false);
    expect(harness.state.discoverRunRetryMode).toBe("initial");

    shouldFail = false;
    await harness.controller.retry();
    expect(requestedUrls.at(-1)).toBe(
      "/api/recommendations?status=recommended&limit=24&offset=0",
    );
    expect(harness.state.discoverSessionInitializedOverride).toBe(true);
    expect(harness.getActiveRunId()).toBe("run-unfiltered-1");

    // 4. Unfiltered session with no active run and uninitialized state still routes retry() to startOrRefreshRun(false).
    const unfilteredHarness = createSessionHarness({
      activeView: "discover",
      ssrRunId: "",
      workspaceBooks: [],
      fetchFn,
    });
    requestedUrls.length = 0;
    shouldFail = false;
    await unfilteredHarness.controller.retry();
    expect(requestedUrls).toEqual([
      "/api/recommendations?status=recommended&limit=24&offset=0",
    ]);
    expect(unfilteredHarness.state.discoverSessionInitializedOverride).toBe(true);
    expect(unfilteredHarness.getActiveRunId()).toBe("run-unfiltered-1");
  });

  it("forwards repeated exclude_genre query params on filtered Discover fetches and pagination", async () => {
    const requestedUrls: string[] = [];
    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requestedUrls.push(url);
      const parsed = new URL(url, "http://bookward.test");
      const offset = Number(parsed.searchParams.get("offset") ?? "0");
      if (offset === 0) {
        return new Response(
          JSON.stringify({
            items: [makeBook(901, "recommended", "run-excl-1")],
            has_more: true,
            recommendation_run_id: "run-excl-1",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          items: [makeBook(902, "recommended", "run-excl-1")],
          has_more: false,
          recommendation_run_id: "run-excl-1",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }) as unknown as typeof fetch;

    const excludeGenres = ["Romance", "Young Adult"];
    let filteredBooks: TestBook[] = [];
    let filteredOffset = 0;
    let filteredHasMore = false;
    let filteredLoadedKey = "";
    let discoverVisibleCount = 8;

    const controller = createDiscoverSessionController<TestBook>({
      pageSize: 8,
      initialLimit: 24,
      fetchFn,
      getContext: () => ({
        profileId: "profile-a",
        headers: { "x-bookward-profile": "profile-a" },
        activeView: "discover",
        hasActiveFilter: true,
        activeFilterKey: "::::romance|young adult",
        search: "",
        genre: "",
        excludeGenres,
        sourceId: null,
        digestRequested: false,
        ssrRunId: "",
      }),
      getSlices: () => ({
        workspaceBooks: [],
        workspaceDecisions: [],
        workspaceDigestBooks: undefined,
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: filteredBooks,
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
        unfilteredDiscoverOffset: 0,
        unfilteredDiscoverHasMore: false,
        filteredDiscoverOffset: filteredOffset,
        filteredDiscoverHasMore: filteredHasMore,
        filteredDiscoverLoadedKey: filteredLoadedKey,
        unfilteredDecisionOffset: 0,
        queriedDecisionOffset: 0,
        discoverVisibleCount,
        discoverViewCount: filteredBooks.length,
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: false,
        discoverLoading: false,
        filteredDiscoverPending: false,
        bookStatusOverrides: {},
        pendingOverrideIds: new Set(),
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: false,
      }),
      applyState: (patch) => {
        if (patch.filteredDiscoverBooks !== undefined) {
          filteredBooks = patch.filteredDiscoverBooks;
        }
        if (patch.filteredDiscoverOffset !== undefined) {
          filteredOffset = patch.filteredDiscoverOffset;
        }
        if (patch.filteredDiscoverHasMore !== undefined) {
          filteredHasMore = patch.filteredDiscoverHasMore;
        }
        if (patch.filteredDiscoverLoadedKey !== undefined) {
          filteredLoadedKey = patch.filteredDiscoverLoadedKey;
        }
        if (patch.discoverVisibleCount !== undefined) {
          discoverVisibleCount = patch.discoverVisibleCount;
        }
      },
    });

    await controller.reloadFiltered();
    expect(requestedUrls[0]).toBe(
      "/api/recommendations?status=recommended&limit=8&offset=0&exclude_genre=Romance&exclude_genre=Young+Adult",
    );
    expect(filteredBooks.map((book) => book.id)).toEqual([901]);

    await controller.loadMore();
    expect(requestedUrls[1]).toBe(
      "/api/recommendations?status=recommended&limit=8&offset=1&seed_run_id=run-excl-1&exclude_genre=Romance&exclude_genre=Young+Adult",
    );
    expect(filteredBooks.map((book) => book.id)).toEqual([901, 902]);
  });

  it("prunes muted recommended books via reconcileDiscoverMutedAuthors (including digest), lowers offsets, preserves non-recommended cursors, and prevents later applyBookStatusDeltas from re-inflating offsets", () => {
    const mutedKeys = buildMutedAuthorKeySet([
      { key: "tamsyn muir", name: "Tamsyn Muir" },
    ]);

    const workspaceBooks: TestBook[] = [
      { ...makeBook(1, "recommended", "run-1"), author: "Tamsyn Muir" },
      { ...makeBook(2, "recommended", "run-1"), author: "Ursula K. Le Guin" },
      { ...makeBook(3, "saved"), author: "Tamsyn Muir" },
    ];
    // Duplicate book id 1 across workspace and additional slices subtracts once.
    const additionalDiscoverBooks: TestBook[] = [
      { ...makeBook(1, "recommended", "run-1"), author: "Tamsyn Muir" },
      {
        ...makeBook(4, "recommended", "run-1"),
        author: "Tamsyn Muir & Guest Editor",
      },
      { ...makeBook(5, "recommended", "run-1"), author: "Becky Chambers" },
    ];
    const filteredDiscoverBooks: TestBook[] = [
      { ...makeBook(1, "recommended", "run-1"), author: "Tamsyn Muir" },
      { ...makeBook(2, "recommended", "run-1"), author: "Ursula K. Le Guin" },
      {
        ...makeBook(4, "recommended", "run-1"),
        author: "Tamsyn Muir & Guest Editor",
      },
    ];
    const workspaceDigestBooks: TestBook[] = [
      { ...makeBook(1, "recommended", "run-1"), author: "Tamsyn Muir" },
      { ...makeBook(2, "recommended", "run-1"), author: "Ursula K. Le Guin" },
      { ...makeBook(6, "saved"), author: "Tamsyn Muir" },
    ];

    // 4 distinct recommended unfiltered books + 2 non-recommended cursor items = 6
    // 3 distinct recommended filtered books + 1 non-recommended cursor item = 4
    const pruned = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: workspaceBooks,
      additionalDiscoverBooks,
      filteredDiscoverBooks,
      workspaceDigestBooks,
      unfilteredDiscoverOffset: 6,
      filteredDiscoverOffset: 4,
      filteredDiscoverLoadedKey: "genre:science fiction",
      mutedKeys,
    });

    expect(pruned.removedUnfilteredCount).toBe(2);
    expect(pruned.removedFilteredCount).toBe(2);
    expect(pruned.removedDigestCount).toBe(1);
    expect(pruned.didPrune).toBe(true);
    expect(pruned.unfilteredDiscoverOffset).toBe(4);
    expect(pruned.filteredDiscoverOffset).toBe(2);
    expect(pruned.workspaceDiscoverBooks.map((b) => b.id)).toEqual([2, 3]);
    expect(pruned.additionalDiscoverBooks.map((b) => b.id)).toEqual([5]);
    expect(pruned.filteredDiscoverBooks.map((b) => b.id)).toEqual([2]);
    expect(pruned.workspaceDigestBooks?.map((b) => b.id)).toEqual([2, 6]);

    // Later triage of book 2 must NOT re-inflate offsets with pruned muted books (1 & 4).
    const applied = applyBookStatusDeltas(
      {
        serverBooks: pruned.workspaceDiscoverBooks,
        serverDecisions: [],
        digestReviewBooks: pruned.workspaceDigestBooks ?? [],
        additionalDiscoverBooks: pruned.additionalDiscoverBooks,
        additionalDecisionBooks: [],
        filteredDiscoverBooks: pruned.filteredDiscoverBooks,
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [{ id: 2, status: "saved" }],
      {
        activeFilteredKey: "genre:science fiction",
        hasLoadedActiveFilter: true,
        activeFilterMatcher: () => true,
      },
    );

    const unfilteredNonRecommendedCursor = Math.max(
      0,
      pruned.unfilteredDiscoverOffset - 2,
    );
    const filteredNonRecommendedCursor = Math.max(
      0,
      pruned.filteredDiscoverOffset - 1,
    );
    expect(applied.unfilteredDiscoverOffset).toBe(1);
    expect(
      applied.unfilteredDiscoverOffset + unfilteredNonRecommendedCursor,
    ).toBe(3);
    expect(applied.filteredDiscoverOffset).toBe(0);
    expect(applied.filteredDiscoverOffset + filteredNonRecommendedCursor).toBe(
      1,
    );

    // Clamps offsets at zero when pruned count exceeds prior offset, including digest.
    const clamped = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: [
        { ...makeBook(10, "recommended", "run-1"), author: "Tamsyn Muir" },
        { ...makeBook(11, "recommended", "run-1"), author: "Tamsyn Muir" },
      ],
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: [
        { ...makeBook(10, "recommended", "run-1"), author: "Tamsyn Muir" },
      ],
      workspaceDigestBooks: [
        { ...makeBook(10, "recommended", "run-1"), author: "Tamsyn Muir" },
        { ...makeBook(11, "recommended", "run-1"), author: "Muir, Tamsyn" },
      ],
      unfilteredDiscoverOffset: 1,
      filteredDiscoverOffset: 0,
      filteredDiscoverLoadedKey: "genre:science fiction",
      mutedKeys,
    });
    expect(clamped.unfilteredDiscoverOffset).toBe(0);
    expect(clamped.filteredDiscoverOffset).toBe(0);
    expect(clamped.removedDigestCount).toBe(2);
    expect(clamped.workspaceDigestBooks).toEqual([]);

    // #737 behaviour preserved: filtered offset is left alone when no filtered slate is loaded.
    const unloadedFiltered = reconcileDiscoverMutedAuthors({
      workspaceDiscoverBooks: [
        { ...makeBook(10, "recommended", "run-1"), author: "Tamsyn Muir" },
      ],
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: [
        { ...makeBook(10, "recommended", "run-1"), author: "Tamsyn Muir" },
      ],
      unfilteredDiscoverOffset: 1,
      filteredDiscoverOffset: 5,
      filteredDiscoverLoadedKey: "",
      mutedKeys,
    });
    expect(unloadedFiltered.removedFilteredCount).toBe(1);
    expect(unloadedFiltered.filteredDiscoverOffset).toBe(5);
    expect(unloadedFiltered.workspaceDigestBooks).toBeUndefined();
    expect(unloadedFiltered.removedDigestCount).toBe(0);
  });

  it("preserves both searchMode=semantic and sort=release_asc across reloadFiltered and loadMore pagination", async () => {
    const requestedUrls: string[] = [];
    const page1Meta = {
      requested_mode: "semantic" as const,
      effective_mode: "semantic" as const,
      status: "active" as const,
      reason: null,
      backend: "fastembed",
      model: "BAAI/bge-small-en-v1.5",
      cached: false,
    };
    const page2Meta = { ...page1Meta, cached: true };

    const fetchFn = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (requestedUrls.length === 1) {
        return new Response(
          JSON.stringify({
            items: [makeBook(911, "recommended", "run-sem-rel-1")],
            has_more: true,
            recommendation_run_id: "run-sem-rel-1",
            semantic_search: page1Meta,
          }),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-semantic-search": JSON.stringify(page1Meta),
            },
          },
        );
      }
      return new Response(
        JSON.stringify({
          items: [makeBook(912, "recommended", "run-sem-rel-1")],
          has_more: false,
          recommendation_run_id: "run-sem-rel-1",
          semantic_search: page2Meta,
        }),
        {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-semantic-search": JSON.stringify(page2Meta),
          },
        },
      );
    }) as unknown as typeof fetch;

    const filterKey = "cozy space\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000\u0000release_asc\u0000semantic";
    let filteredBooks: TestBook[] = [];
    let filteredOffset = 0;
    let filteredHasMore = false;
    let filteredLoadedKey = "";
    let discoverVisibleCount = 1;
    let discoverSemanticSearch: unknown = null;

    const controller = createDiscoverSessionController<TestBook>({
      pageSize: 1,
      initialLimit: 24,
      fetchFn,
      getContext: () => ({
        profileId: "profile-a",
        headers: { "x-bookward-profile": "profile-a" },
        activeView: "discover",
        hasActiveFilter: true,
        activeFilterKey: filterKey,
        search: "cozy space",
        searchMode: "semantic",
        genre: "",
        sourceId: null,
        sort: "release_asc",
        digestRequested: false,
        ssrRunId: "unfiltered-run-9999",
      }),
      getSlices: () => ({
        workspaceBooks: [],
        workspaceDecisions: [],
        workspaceDigestBooks: undefined,
        additionalDiscoverBooks: [],
        additionalDecisionBooks: [],
        filteredDiscoverBooks: filteredBooks,
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
        unfilteredDiscoverOffset: 0,
        unfilteredDiscoverHasMore: false,
        filteredDiscoverOffset: filteredOffset,
        filteredDiscoverHasMore: filteredHasMore,
        filteredDiscoverLoadedKey: filteredLoadedKey,
        unfilteredDecisionOffset: 0,
        queriedDecisionOffset: 0,
        discoverVisibleCount,
        discoverViewCount: filteredBooks.length,
        activeRunIdOverride: "unfiltered-run-9999",
        discoverSessionInitializedOverride: true,
        discoverLoading: false,
        filteredDiscoverPending: false,
        bookStatusOverrides: {},
        pendingOverrideIds: new Set(),
        queriedDecisionApiStatus: "decisions",
        hasLoadedQueriedDecisions: false,
      }),
      applyState: (patch) => {
        if (patch.filteredDiscoverBooks !== undefined) {
          filteredBooks = patch.filteredDiscoverBooks;
        }
        if (patch.filteredDiscoverOffset !== undefined) {
          filteredOffset = patch.filteredDiscoverOffset;
        }
        if (patch.filteredDiscoverHasMore !== undefined) {
          filteredHasMore = patch.filteredDiscoverHasMore;
        }
        if (patch.filteredDiscoverLoadedKey !== undefined) {
          filteredLoadedKey = patch.filteredDiscoverLoadedKey;
        }
        if (patch.discoverVisibleCount !== undefined) {
          discoverVisibleCount = patch.discoverVisibleCount;
        }
        if ("discoverSemanticSearch" in patch) {
          discoverSemanticSearch = patch.discoverSemanticSearch;
        }
      },
    });

    await controller.reloadFiltered();
    const firstUrl = new URL(`http://bookward.test${requestedUrls[0]}`);
    expect(firstUrl.searchParams.get("search")).toBe("cozy space");
    expect(firstUrl.searchParams.get("search_mode")).toBe("semantic");
    expect(firstUrl.searchParams.get("sort")).toBe("release_asc");
    expect(firstUrl.searchParams.get("offset")).toBe("0");
    expect(firstUrl.searchParams.has("seed_run_id")).toBe(false);
    expect(filteredBooks.map((book) => book.id)).toEqual([911]);
    expect(discoverSemanticSearch).toEqual(page1Meta);

    await controller.loadMore();
    const secondUrl = new URL(`http://bookward.test${requestedUrls[1]}`);
    expect(secondUrl.searchParams.get("search")).toBe("cozy space");
    expect(secondUrl.searchParams.get("search_mode")).toBe("semantic");
    expect(secondUrl.searchParams.get("sort")).toBe("release_asc");
    expect(secondUrl.searchParams.get("offset")).toBe("1");
    expect(secondUrl.searchParams.get("seed_run_id")).toBe("run-sem-rel-1");
    expect(filteredBooks.map((book) => book.id)).toEqual([911, 912]);
    expect(filteredHasMore).toBe(false);
    expect(discoverSemanticSearch).toEqual(page2Meta);
  });
});
