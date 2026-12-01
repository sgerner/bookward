export type ReconcilableBook = {
  id: number;
  status: string;
  score?: number;
  recommendation_run_id?: string;
};

export function replaceRecommendedWorkspaceBooks<T extends ReconcilableBook>(
  workspaceBooks: readonly T[],
  nextRecommendedItems: readonly T[],
): T[] {
  const incomingIds = new Set(nextRecommendedItems.map((book) => book.id));
  const preservedNonRecommended = workspaceBooks.filter(
    (book) => book.status !== "recommended" && !incomingIds.has(book.id),
  );
  return [...nextRecommendedItems, ...preservedNonRecommended];
}

export function overlayDigestRunIds<T extends ReconcilableBook>(
  digestBooks: readonly T[],
  workspaceBooks: readonly T[],
): T[] {
  if (digestBooks.length === 0) return [];
  const runByBookId = new Map<number, string>();
  for (const book of workspaceBooks) {
    if (book.recommendation_run_id) {
      runByBookId.set(book.id, book.recommendation_run_id);
    }
  }
  if (runByBookId.size === 0) return [...digestBooks];
  return digestBooks.map((book) => {
    const freshRunId = runByBookId.get(book.id);
    return freshRunId && freshRunId !== book.recommendation_run_id
      ? { ...book, recommendation_run_id: freshRunId }
      : book;
  });
}

export type DiscoverWorkspaceReloadParams<T extends ReconcilableBook> = {
  previousBooksSnapshot: readonly T[] | null;
  priorRunId: string;
  activeRunIdOverride: string | null;
  discoverSessionInitializedOverride: boolean;
  workspaceBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  bookStatusOverrides: Readonly<Record<number, string>>;
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  nextBooks: readonly T[];
  nextDecisions: readonly T[];
  nextRunId: string;
  nextRecommendationsHasMore: boolean;
};

export type DiscoverWorkspaceReloadResult<T extends ReconcilableBook> = {
  activeRunIdOverride: string | null;
  discoverSessionInitializedOverride: boolean;
  workspaceBooks: T[];
  additionalDiscoverBooks: T[];
  bookStatusOverrides: Record<number, string>;
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  discoverLoadError?: string;
};

export function reconcileDiscoverWorkspaceReload<T extends ReconcilableBook>(
  params: DiscoverWorkspaceReloadParams<T>,
): DiscoverWorkspaceReloadResult<T> | null {
  const {
    previousBooksSnapshot,
    priorRunId,
    activeRunIdOverride,
    discoverSessionInitializedOverride,
    workspaceBooks,
    additionalDiscoverBooks,
    bookStatusOverrides,
    unfilteredDiscoverOffset,
    unfilteredDiscoverHasMore,
    nextBooks,
    nextDecisions,
    nextRunId,
    nextRecommendationsHasMore,
  } = params;

  if (previousBooksSnapshot === null) {
    return null;
  }

  if (!nextRunId) {
    // Non-Discover and client-invalidation reloads use `track_run=false`.
    // Clear transient optimistic overrides so fresh server truth in
    // `nextBooks` / `nextDecisions` is never shadowed, while preserving any
    // active Discover session's remaining recommended slate and monotonic
    // frozen-pool pagination offset.
    const preservedRunId =
      activeRunIdOverride !== null ? activeRunIdOverride : priorRunId;

    const nextRecommendedCount = nextBooks.filter(
      (book) => book.status === "recommended",
    ).length;

    if (!preservedRunId) {
      return {
        activeRunIdOverride,
        discoverSessionInitializedOverride:
          unfilteredDiscoverOffset === 0 && nextRecommendedCount > 0
            ? false
            : discoverSessionInitializedOverride,
        workspaceBooks: [...nextBooks],
        additionalDiscoverBooks: [],
        bookStatusOverrides: {},
        unfilteredDiscoverOffset: nextRecommendedCount,
        unfilteredDiscoverHasMore: nextRecommendationsHasMore,
      };
    }

    const serverNonRecommendedIds = new Set<number>();
    for (const book of nextBooks) {
      if (book.status !== "recommended") {
        serverNonRecommendedIds.add(book.id);
      }
    }
    for (const book of nextDecisions) {
      serverNonRecommendedIds.add(book.id);
    }

    const effectiveBeforeReload = (book: T) =>
      bookStatusOverrides[book.id] ?? book.status;

    const preservedWorkspaceRecommended = workspaceBooks.filter(
      (book) =>
        effectiveBeforeReload(book) === "recommended" &&
        !serverNonRecommendedIds.has(book.id),
    );
    const preservedIds = new Set(
      preservedWorkspaceRecommended.map((book) => book.id),
    );
    const preservedAdditionalDiscover = additionalDiscoverBooks.filter(
      (book) =>
        !preservedIds.has(book.id) &&
        effectiveBeforeReload(book) === "recommended" &&
        !serverNonRecommendedIds.has(book.id),
    );

    if (
      unfilteredDiscoverOffset === 0 &&
      preservedWorkspaceRecommended.length === 0 &&
      preservedAdditionalDiscover.length === 0 &&
      nextRecommendedCount > 0
    ) {
      return {
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: false,
        workspaceBooks: [...nextBooks],
        additionalDiscoverBooks: [],
        bookStatusOverrides: {},
        unfilteredDiscoverOffset: nextRecommendedCount,
        unfilteredDiscoverHasMore: nextRecommendationsHasMore,
      };
    }
    const freshNonRecommended = nextBooks.filter(
      (book) =>
        book.status !== "recommended" && !preservedIds.has(book.id),
    );

    return {
      activeRunIdOverride: preservedRunId,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [...preservedWorkspaceRecommended, ...freshNonRecommended],
      additionalDiscoverBooks: preservedAdditionalDiscover,
      bookStatusOverrides: {},
      unfilteredDiscoverOffset,
      unfilteredDiscoverHasMore,
    };
  }

  return {
    activeRunIdOverride: null,
    discoverSessionInitializedOverride: true,
    workspaceBooks: [...nextBooks],
    additionalDiscoverBooks: [],
    bookStatusOverrides: {},
    unfilteredDiscoverOffset: nextBooks.filter(
      (book) => book.status === "recommended",
    ).length,
    unfilteredDiscoverHasMore: nextRecommendationsHasMore,
    discoverLoadError: "",
  };
}

export function mergeDiscoverPaginationSlice<T extends ReconcilableBook>(params: {
  existingBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  incomingItems: readonly T[];
  hasMore: boolean;
  responseRunId?: string;
  activeRunId: string;
  unfilteredDiscoverOffset: number;
  discoverVisibleCount: number;
  priorFilteredCount: number;
  pageSize: number;
}): {
  additionalDiscoverBooks: T[];
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  discoverVisibleCount: number;
  activeRunIdOverride?: string;
  discoverSessionInitializedOverride?: boolean;
} {
  const {
    existingBooks,
    additionalDiscoverBooks,
    incomingItems,
    hasMore,
    responseRunId,
    activeRunId,
    unfilteredDiscoverOffset,
    discoverVisibleCount,
    priorFilteredCount,
    pageSize,
  } = params;
  const seenIds = new Set<number>();
  for (const book of existingBooks) seenIds.add(book.id);
  for (const book of additionalDiscoverBooks) seenIds.add(book.id);

  const newItems: T[] = [];
  for (const book of incomingItems) {
    if (seenIds.has(book.id)) continue;
    seenIds.add(book.id);
    newItems.push(book);
  }

  const nextRunPatch =
    responseRunId && !activeRunId
      ? {
          activeRunIdOverride: responseRunId,
          discoverSessionInitializedOverride: true,
        }
      : {};

  return {
    ...nextRunPatch,
    additionalDiscoverBooks: [...additionalDiscoverBooks, ...newItems],
    unfilteredDiscoverOffset: unfilteredDiscoverOffset + incomingItems.length,
    unfilteredDiscoverHasMore: hasMore,
    discoverVisibleCount: Math.max(
      discoverVisibleCount + pageSize,
      priorFilteredCount + newItems.length,
    ),
  };
}

export function resolveLibrarrDownloadReconciliation(
  payload: { candidate?: { id?: unknown; status?: unknown } } | null | undefined,
): {
  candidateId?: number;
  candidateStatus?: string;
  shouldInvalidate: boolean;
} {
  const rawId = payload?.candidate?.id;
  const candidateId =
    typeof rawId === "number" && Number.isInteger(rawId) && rawId > 0
      ? rawId
      : undefined;
  const rawStatus = payload?.candidate?.status;
  const candidateStatus =
    typeof rawStatus === "string" && rawStatus.trim()
      ? rawStatus.trim()
      : undefined;
  return {
    candidateId,
    candidateStatus,
    shouldInvalidate: candidateId === undefined || !candidateStatus,
  };
}
