import { clientFetchErrorMessage } from "./client-errors.js";
import {
  hasAnySimilarSeeds,
  resolveNormalizedSimilarSeeds,
} from "./similar-seeds.js";
import {
  matchedContentWarnings,
  normalizeContentWarningMode,
  type ContentWarningMode,
  type ContentWarningTerm,
} from "./content-warnings.js";
import { isAuthorMuted } from "./muted-authors.js";
import { isBookGenreMuted } from "./muted-genres.js";
import { isBookSeriesMuted, type MutedSeries } from "./muted-series.js";
import {
  normalizeHonorLevelFilter,
  type HonorLevelFilter,
} from "./book-awards.js";
import {
  normalizeMoodStrictness,
  normalizeMoods,
  normalizePaceFilter,
  type BookMood,
  type BookPaceFilter,
  type MoodStrictness,
} from "./mood-pace.js";
import {
  appendPagedBooks,
  applyBookStatusDeltas,
  fetchRecommendationsPage,
  normalizeBookLength,
  runPagedRecommendationsRequest,
  type BookLengthBucket,
  type BookStatusDelta,
  type PagedRecommendationsOutcome,
  type AuthorFamiliarity,
  type CountryFamiliarity,
  type DiscoverSort,
  type ReleaseStatus,
  type SearchMode,
  type SemanticSearchMeta,
  type SeriesMode,
  type SimilarAnchor,
  type SliceRecommendationRunIds,
  type WorkspaceBookSlices,
} from "./page-state.js";

export type ReconcilableBook = {
  id: number;
  status: string;
  author?: string | null;
  genres?: readonly string[] | null;
  series_name?: string | null;
  series_label?: string | null;
  description?: string | null;
  synopsis?: string | null;
  content_warnings?: string | null;
  score?: number;
  recommendation_run_id?: string;
};

export type ReconcileDiscoverMutedAuthorsParams<T extends ReconcilableBook> = {
  workspaceDiscoverBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  workspaceDigestBooks?: readonly T[];
  unfilteredDiscoverOffset: number;
  filteredDiscoverOffset: number;
  filteredDiscoverLoadedKey: string;
  mutedKeys: ReadonlySet<string>;
};

export type ReconcileDiscoverMutedAuthorsResult<T extends ReconcilableBook> = {
  workspaceDiscoverBooks: T[];
  additionalDiscoverBooks: T[];
  filteredDiscoverBooks: T[];
  workspaceDigestBooks: T[] | undefined;
  removedDigestCount: number;
  unfilteredDiscoverOffset: number;
  filteredDiscoverOffset: number;
  removedUnfilteredCount: number;
  removedFilteredCount: number;
  didPrune: boolean;
};

export function reconcileDiscoverMutedAuthors<T extends ReconcilableBook>(
  params: ReconcileDiscoverMutedAuthorsParams<T>,
): ReconcileDiscoverMutedAuthorsResult<T> {
  const {
    workspaceDiscoverBooks,
    additionalDiscoverBooks,
    filteredDiscoverBooks,
    workspaceDigestBooks,
    unfilteredDiscoverOffset,
    filteredDiscoverOffset,
    filteredDiscoverLoadedKey,
    mutedKeys,
  } = params;
  if (mutedKeys.size === 0) {
    return {
      workspaceDiscoverBooks: [...workspaceDiscoverBooks],
      additionalDiscoverBooks: [...additionalDiscoverBooks],
      filteredDiscoverBooks: [...filteredDiscoverBooks],
      workspaceDigestBooks:
        workspaceDigestBooks !== undefined ? [...workspaceDigestBooks] : undefined,
      unfilteredDiscoverOffset,
      filteredDiscoverOffset,
      removedUnfilteredCount: 0,
      removedFilteredCount: 0,
      removedDigestCount: 0,
      didPrune: false,
    };
  }
  const shouldPrune = (book: T) =>
    book.status === "recommended" && isAuthorMuted(book.author, mutedKeys);

  const removedUnfilteredIds = new Set<number>();
  const nextWorkspaceDiscoverBooks: T[] = [];
  for (const book of workspaceDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextWorkspaceDiscoverBooks.push(book);
    }
  }
  const nextAdditionalDiscoverBooks: T[] = [];
  for (const book of additionalDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextAdditionalDiscoverBooks.push(book);
    }
  }

  const removedFilteredIds = new Set<number>();
  const nextFilteredDiscoverBooks: T[] = [];
  for (const book of filteredDiscoverBooks) {
    if (shouldPrune(book)) {
      removedFilteredIds.add(book.id);
    } else {
      nextFilteredDiscoverBooks.push(book);
    }
  }

  const removedDigestIds = new Set<number>();
  const nextWorkspaceDigestBooks: T[] | undefined =
    workspaceDigestBooks !== undefined
      ? workspaceDigestBooks.filter((book) => {
          if (shouldPrune(book)) {
            removedDigestIds.add(book.id);
            return false;
          }
          return true;
        })
      : undefined;

  const removedUnfilteredCount = removedUnfilteredIds.size;
  const removedFilteredCount = removedFilteredIds.size;
  const nextUnfilteredDiscoverOffset = Math.max(
    0,
    unfilteredDiscoverOffset - removedUnfilteredCount,
  );
  const nextFilteredDiscoverOffset =
    filteredDiscoverLoadedKey !== ""
      ? Math.max(0, filteredDiscoverOffset - removedFilteredCount)
      : filteredDiscoverOffset;

  const removedDigestCount = removedDigestIds.size;
  return {
    workspaceDiscoverBooks: nextWorkspaceDiscoverBooks,
    additionalDiscoverBooks: nextAdditionalDiscoverBooks,
    filteredDiscoverBooks: nextFilteredDiscoverBooks,
    workspaceDigestBooks: nextWorkspaceDigestBooks,
    unfilteredDiscoverOffset: nextUnfilteredDiscoverOffset,
    filteredDiscoverOffset: nextFilteredDiscoverOffset,
    removedUnfilteredCount,
    removedFilteredCount,
    removedDigestCount,
    didPrune:
      removedUnfilteredCount > 0 ||
      removedFilteredCount > 0 ||
      removedDigestCount > 0,
  };
}

export type ReconcileDiscoverMutedSeriesParams<T extends ReconcilableBook> = {
  workspaceDiscoverBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  workspaceDigestBooks?: readonly T[];
  unfilteredDiscoverOffset: number;
  filteredDiscoverOffset: number;
  filteredDiscoverLoadedKey: string;
  mutedSeriesMap: ReadonlyMap<string, MutedSeries>;
};

export function reconcileDiscoverMutedSeries<T extends ReconcilableBook>(
  params: ReconcileDiscoverMutedSeriesParams<T>,
): ReconcileDiscoverMutedAuthorsResult<T> {
  const {
    workspaceDiscoverBooks,
    additionalDiscoverBooks,
    filteredDiscoverBooks,
    workspaceDigestBooks,
    unfilteredDiscoverOffset,
    filteredDiscoverOffset,
    filteredDiscoverLoadedKey,
    mutedSeriesMap,
  } = params;
  if (mutedSeriesMap.size === 0) {
    return {
      workspaceDiscoverBooks: [...workspaceDiscoverBooks],
      additionalDiscoverBooks: [...additionalDiscoverBooks],
      filteredDiscoverBooks: [...filteredDiscoverBooks],
      workspaceDigestBooks:
        workspaceDigestBooks !== undefined ? [...workspaceDigestBooks] : undefined,
      unfilteredDiscoverOffset,
      filteredDiscoverOffset,
      removedUnfilteredCount: 0,
      removedFilteredCount: 0,
      removedDigestCount: 0,
      didPrune: false,
    };
  }
  const shouldPrune = (book: T) =>
    book.status === "recommended" && isBookSeriesMuted(book, mutedSeriesMap);

  const removedUnfilteredIds = new Set<number>();
  const nextWorkspaceDiscoverBooks: T[] = [];
  for (const book of workspaceDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextWorkspaceDiscoverBooks.push(book);
    }
  }
  const nextAdditionalDiscoverBooks: T[] = [];
  for (const book of additionalDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextAdditionalDiscoverBooks.push(book);
    }
  }

  const removedFilteredIds = new Set<number>();
  const nextFilteredDiscoverBooks: T[] = [];
  for (const book of filteredDiscoverBooks) {
    if (shouldPrune(book)) {
      removedFilteredIds.add(book.id);
    } else {
      nextFilteredDiscoverBooks.push(book);
    }
  }

  const removedDigestIds = new Set<number>();
  const nextWorkspaceDigestBooks: T[] | undefined =
    workspaceDigestBooks !== undefined
      ? workspaceDigestBooks.filter((book) => {
          if (shouldPrune(book)) {
            removedDigestIds.add(book.id);
            return false;
          }
          return true;
        })
      : undefined;

  const removedUnfilteredCount = removedUnfilteredIds.size;
  const removedFilteredCount = removedFilteredIds.size;
  const nextUnfilteredDiscoverOffset = Math.max(
    0,
    unfilteredDiscoverOffset - removedUnfilteredCount,
  );
  const nextFilteredDiscoverOffset =
    filteredDiscoverLoadedKey !== ""
      ? Math.max(0, filteredDiscoverOffset - removedFilteredCount)
      : filteredDiscoverOffset;

  const removedDigestCount = removedDigestIds.size;
  return {
    workspaceDiscoverBooks: nextWorkspaceDiscoverBooks,
    additionalDiscoverBooks: nextAdditionalDiscoverBooks,
    filteredDiscoverBooks: nextFilteredDiscoverBooks,
    workspaceDigestBooks: nextWorkspaceDigestBooks,
    unfilteredDiscoverOffset: nextUnfilteredDiscoverOffset,
    filteredDiscoverOffset: nextFilteredDiscoverOffset,
    removedUnfilteredCount,
    removedFilteredCount,
    removedDigestCount,
    didPrune:
      removedUnfilteredCount > 0 ||
      removedFilteredCount > 0 ||
      removedDigestCount > 0,
  };
}

export type ReconcileDiscoverMutedGenresParams<T extends ReconcilableBook> = {
  workspaceDiscoverBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  workspaceDigestBooks?: readonly T[];
  unfilteredDiscoverOffset: number;
  filteredDiscoverOffset: number;
  filteredDiscoverLoadedKey: string;
  mutedGenreKeys: ReadonlySet<string>;
};

export function reconcileDiscoverMutedGenres<T extends ReconcilableBook>(
  params: ReconcileDiscoverMutedGenresParams<T>,
): ReconcileDiscoverMutedAuthorsResult<T> {
  const {
    workspaceDiscoverBooks,
    additionalDiscoverBooks,
    filteredDiscoverBooks,
    workspaceDigestBooks,
    unfilteredDiscoverOffset,
    filteredDiscoverOffset,
    filteredDiscoverLoadedKey,
    mutedGenreKeys,
  } = params;
  if (mutedGenreKeys.size === 0) {
    return {
      workspaceDiscoverBooks: [...workspaceDiscoverBooks],
      additionalDiscoverBooks: [...additionalDiscoverBooks],
      filteredDiscoverBooks: [...filteredDiscoverBooks],
      workspaceDigestBooks:
        workspaceDigestBooks !== undefined ? [...workspaceDigestBooks] : undefined,
      unfilteredDiscoverOffset,
      filteredDiscoverOffset,
      removedUnfilteredCount: 0,
      removedFilteredCount: 0,
      removedDigestCount: 0,
      didPrune: false,
    };
  }
  const shouldPrune = (book: T) =>
    book.status === "recommended" && isBookGenreMuted(book, mutedGenreKeys);

  const removedUnfilteredIds = new Set<number>();
  const nextWorkspaceDiscoverBooks: T[] = [];
  for (const book of workspaceDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextWorkspaceDiscoverBooks.push(book);
    }
  }
  const nextAdditionalDiscoverBooks: T[] = [];
  for (const book of additionalDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextAdditionalDiscoverBooks.push(book);
    }
  }

  const removedFilteredIds = new Set<number>();
  const nextFilteredDiscoverBooks: T[] = [];
  for (const book of filteredDiscoverBooks) {
    if (shouldPrune(book)) {
      removedFilteredIds.add(book.id);
    } else {
      nextFilteredDiscoverBooks.push(book);
    }
  }

  const removedDigestIds = new Set<number>();
  const nextWorkspaceDigestBooks: T[] | undefined =
    workspaceDigestBooks !== undefined
      ? workspaceDigestBooks.filter((book) => {
          if (shouldPrune(book)) {
            removedDigestIds.add(book.id);
            return false;
          }
          return true;
        })
      : undefined;

  const removedUnfilteredCount = removedUnfilteredIds.size;
  const removedFilteredCount = removedFilteredIds.size;
  const nextUnfilteredDiscoverOffset = Math.max(
    0,
    unfilteredDiscoverOffset - removedUnfilteredCount,
  );
  const nextFilteredDiscoverOffset =
    filteredDiscoverLoadedKey !== ""
      ? Math.max(0, filteredDiscoverOffset - removedFilteredCount)
      : filteredDiscoverOffset;

  const removedDigestCount = removedDigestIds.size;
  return {
    workspaceDiscoverBooks: nextWorkspaceDiscoverBooks,
    additionalDiscoverBooks: nextAdditionalDiscoverBooks,
    filteredDiscoverBooks: nextFilteredDiscoverBooks,
    workspaceDigestBooks: nextWorkspaceDigestBooks,
    unfilteredDiscoverOffset: nextUnfilteredDiscoverOffset,
    filteredDiscoverOffset: nextFilteredDiscoverOffset,
    removedUnfilteredCount,
    removedFilteredCount,
    removedDigestCount,
    didPrune:
      removedUnfilteredCount > 0 ||
      removedFilteredCount > 0 ||
      removedDigestCount > 0,
  };
}

export type ReconcileDiscoverContentWarningsParams<
  T extends ReconcilableBook,
> = {
  workspaceDiscoverBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  workspaceDigestBooks?: readonly T[];
  unfilteredDiscoverOffset: number;
  filteredDiscoverOffset: number;
  filteredDiscoverLoadedKey: string;
  contentWarningTerms: readonly (ContentWarningTerm | string)[];
  contentWarningMode: ContentWarningMode | string | null | undefined;
  bookContentWarningsOverrides?: Readonly<Record<number, string | null>>;
};

export function reconcileDiscoverContentWarnings<T extends ReconcilableBook>(
  params: ReconcileDiscoverContentWarningsParams<T>,
): ReconcileDiscoverMutedAuthorsResult<T> {
  const {
    workspaceDiscoverBooks,
    additionalDiscoverBooks,
    filteredDiscoverBooks,
    workspaceDigestBooks,
    unfilteredDiscoverOffset,
    filteredDiscoverOffset,
    filteredDiscoverLoadedKey,
    contentWarningTerms,
    contentWarningMode,
    bookContentWarningsOverrides,
  } = params;
  if (
    normalizeContentWarningMode(contentWarningMode) !== "hide" ||
    contentWarningTerms.length === 0
  ) {
    return {
      workspaceDiscoverBooks: [...workspaceDiscoverBooks],
      additionalDiscoverBooks: [...additionalDiscoverBooks],
      filteredDiscoverBooks: [...filteredDiscoverBooks],
      workspaceDigestBooks:
        workspaceDigestBooks !== undefined
          ? [...workspaceDigestBooks]
          : undefined,
      unfilteredDiscoverOffset,
      filteredDiscoverOffset,
      removedUnfilteredCount: 0,
      removedFilteredCount: 0,
      removedDigestCount: 0,
      didPrune: false,
    };
  }
  const shouldPrune = (book: T) => {
    if (book.status !== "recommended") return false;
    const effectiveBook =
      bookContentWarningsOverrides &&
      Object.prototype.hasOwnProperty.call(
        bookContentWarningsOverrides,
        book.id,
      )
        ? { ...book, content_warnings: bookContentWarningsOverrides[book.id] }
        : book;
    return matchedContentWarnings(effectiveBook, contentWarningTerms).length > 0;
  };

  const removedUnfilteredIds = new Set<number>();
  const nextWorkspaceDiscoverBooks: T[] = [];
  for (const book of workspaceDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextWorkspaceDiscoverBooks.push(book);
    }
  }
  const nextAdditionalDiscoverBooks: T[] = [];
  for (const book of additionalDiscoverBooks) {
    if (shouldPrune(book)) {
      removedUnfilteredIds.add(book.id);
    } else {
      nextAdditionalDiscoverBooks.push(book);
    }
  }

  const removedFilteredIds = new Set<number>();
  const nextFilteredDiscoverBooks: T[] = [];
  for (const book of filteredDiscoverBooks) {
    if (shouldPrune(book)) {
      removedFilteredIds.add(book.id);
    } else {
      nextFilteredDiscoverBooks.push(book);
    }
  }

  const removedDigestIds = new Set<number>();
  const nextWorkspaceDigestBooks: T[] | undefined =
    workspaceDigestBooks !== undefined
      ? workspaceDigestBooks.filter((book) => {
          if (shouldPrune(book)) {
            removedDigestIds.add(book.id);
            return false;
          }
          return true;
        })
      : undefined;

  const removedUnfilteredCount = removedUnfilteredIds.size;
  const removedFilteredCount = removedFilteredIds.size;
  const nextUnfilteredDiscoverOffset = Math.max(
    0,
    unfilteredDiscoverOffset - removedUnfilteredCount,
  );
  const nextFilteredDiscoverOffset =
    filteredDiscoverLoadedKey !== ""
      ? Math.max(0, filteredDiscoverOffset - removedFilteredCount)
      : filteredDiscoverOffset;

  const removedDigestCount = removedDigestIds.size;
  return {
    workspaceDiscoverBooks: nextWorkspaceDiscoverBooks,
    additionalDiscoverBooks: nextAdditionalDiscoverBooks,
    filteredDiscoverBooks: nextFilteredDiscoverBooks,
    workspaceDigestBooks: nextWorkspaceDigestBooks,
    unfilteredDiscoverOffset: nextUnfilteredDiscoverOffset,
    filteredDiscoverOffset: nextFilteredDiscoverOffset,
    removedUnfilteredCount,
    removedFilteredCount,
    removedDigestCount,
    didPrune:
      removedUnfilteredCount > 0 ||
      removedFilteredCount > 0 ||
      removedDigestCount > 0,
  };
}

export type DiscoverRunRetryMode =
  | "none"
  | "initial"
  | "refresh"
  | "pagination"
  | "filtered"
  | "filtered-pagination";

function clearNonRecommendedRunId<T extends ReconcilableBook>(book: T): T {
  if (book.status === "recommended" || !book.recommendation_run_id) {
    return book;
  }
  return { ...book, recommendation_run_id: "" };
}

function countDistinctRecommended<T extends ReconcilableBook>(
  ...lists: ReadonlyArray<readonly T[]>
): number {
  const seen = new Set<number>();
  let count = 0;
  for (const list of lists) {
    for (const book of list) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      if (book.status === "recommended") count += 1;
    }
  }
  return count;
}

function preserveNonRecommendedCursor(
  priorOffset: number,
  priorRecommendedCount: number,
  nextRecommendedCount: number,
): number {
  return (
    nextRecommendedCount + Math.max(0, priorOffset - priorRecommendedCount)
  );
}

function isAbortError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    (error as { name?: unknown }).name === "AbortError"
  );
}

export function replaceRecommendedWorkspaceBooks<T extends ReconcilableBook>(
  workspaceBooks: readonly T[],
  nextRecommendedItems: readonly T[],
  extraNonRecommendedSources: ReadonlyArray<readonly T[]> = [],
): T[] {
  const normalizedIncoming = nextRecommendedItems.map(clearNonRecommendedRunId);
  const seenIds = new Set(normalizedIncoming.map((book) => book.id));
  const preservedNonRecommended: T[] = [];
  for (const source of [workspaceBooks, ...extraNonRecommendedSources]) {
    for (const book of source) {
      if (book.status === "recommended" || seenIds.has(book.id)) continue;
      seenIds.add(book.id);
      preservedNonRecommended.push(clearNonRecommendedRunId(book));
    }
  }
  return [...normalizedIncoming, ...preservedNonRecommended];
}

export function overlayDigestRunIds<T extends ReconcilableBook>(
  digestBooks: readonly T[],
  workspaceBooks: readonly T[],
): T[] {
  if (digestBooks.length === 0) return [];
  const runByBookId = new Map<number, string>();
  for (const book of workspaceBooks) {
    if (book.status === "recommended" && book.recommendation_run_id) {
      runByBookId.set(book.id, book.recommendation_run_id);
    }
  }
  if (runByBookId.size === 0) return [...digestBooks];
  return digestBooks.map((book) => {
    if (book.status !== "recommended") {
      return clearNonRecommendedRunId(book);
    }
    const freshRunId = runByBookId.get(book.id);
    return !book.recommendation_run_id && freshRunId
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
  pendingOverrideIds?: ReadonlySet<number>;
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  nextBooks: readonly T[];
  nextDecisions: readonly T[];
  nextRunId: string;
  nextRecommendationsHasMore: boolean;
  nextRecommendedCandidates?: number;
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

function retainPendingOverrides(
  overrides: Readonly<Record<number, string>>,
  pendingIds?: ReadonlySet<number>,
): Record<number, string> {
  if (!pendingIds || pendingIds.size === 0) return {};
  const retained: Record<number, string> = {};
  for (const id of pendingIds) {
    if (overrides[id] !== undefined) {
      retained[id] = overrides[id];
    }
  }
  return retained;
}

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
    pendingOverrideIds,
    unfilteredDiscoverOffset,
    unfilteredDiscoverHasMore,
    nextBooks,
    nextDecisions,
    nextRunId,
    nextRecommendationsHasMore,
    nextRecommendedCandidates,
  } = params;

  if (previousBooksSnapshot === null) {
    return null;
  }

  const nextRetainedOverrides = retainPendingOverrides(
    bookStatusOverrides,
    pendingOverrideIds,
  );

  if (!nextRunId) {
    // Non-Discover and client-invalidation reloads omit a fresh Discover run
    // (such as metadata-only `view=sources` reloads). Clear stale overrides
    // (retaining only active in-flight actions) so fresh server truth in
    // `nextBooks` / `nextDecisions` is never shadowed, while preserving any
    // active Discover session's remaining recommended slate.
    const preservedRunId =
      activeRunIdOverride !== null ? activeRunIdOverride : priorRunId;

    const nextRecommendedCount = countDistinctRecommended(nextBooks);
    const hasAvailableRecommended =
      nextRecommendedCount > 0 ||
      (typeof nextRecommendedCandidates === "number" &&
        nextRecommendedCandidates > 0);

    if (!preservedRunId) {
      return {
        activeRunIdOverride,
        discoverSessionInitializedOverride:
          unfilteredDiscoverOffset === 0 && hasAvailableRecommended
            ? false
            : discoverSessionInitializedOverride,
        workspaceBooks: nextBooks.map(clearNonRecommendedRunId),
        additionalDiscoverBooks: [],
        bookStatusOverrides: nextRetainedOverrides,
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
      nextRetainedOverrides[book.id] ?? book.status;

    const preservedWorkspaceRecommended = workspaceBooks.filter(
      (book) =>
        book.status === "recommended" &&
        effectiveBeforeReload(book) === "recommended" &&
        !serverNonRecommendedIds.has(book.id),
    );
    const preservedIds = new Set(
      preservedWorkspaceRecommended.map((book) => book.id),
    );
    const preservedAdditionalDiscover = additionalDiscoverBooks.filter(
      (book) =>
        !preservedIds.has(book.id) &&
        book.status === "recommended" &&
        effectiveBeforeReload(book) === "recommended" &&
        !serverNonRecommendedIds.has(book.id),
    );

    if (
      countDistinctRecommended(previousBooksSnapshot) === 0 &&
      !unfilteredDiscoverHasMore &&
      preservedWorkspaceRecommended.length === 0 &&
      preservedAdditionalDiscover.length === 0 &&
      hasAvailableRecommended
    ) {
      return {
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: false,
        workspaceBooks: nextBooks.map(clearNonRecommendedRunId),
        additionalDiscoverBooks: [],
        bookStatusOverrides: nextRetainedOverrides,
        unfilteredDiscoverOffset: nextRecommendedCount,
        unfilteredDiscoverHasMore: nextRecommendationsHasMore,
      };
    }
    const freshNonRecommended = nextBooks
      .filter(
        (book) => book.status !== "recommended" && !preservedIds.has(book.id),
      )
      .map(clearNonRecommendedRunId);

    const reconciledWorkspaceBooks = [
      ...preservedWorkspaceRecommended,
      ...freshNonRecommended,
    ];
    const liveRecommendedCount = countDistinctRecommended(
      reconciledWorkspaceBooks,
      preservedAdditionalDiscover,
    );

    return {
      activeRunIdOverride: preservedRunId,
      discoverSessionInitializedOverride: true,
      workspaceBooks: reconciledWorkspaceBooks,
      additionalDiscoverBooks: preservedAdditionalDiscover,
      bookStatusOverrides: nextRetainedOverrides,
      unfilteredDiscoverOffset: liveRecommendedCount,
      unfilteredDiscoverHasMore,
    };
  }

  const normalizedNextBooks = nextBooks.map(clearNonRecommendedRunId);
  return {
    activeRunIdOverride: null,
    discoverSessionInitializedOverride: true,
    workspaceBooks: normalizedNextBooks,
    additionalDiscoverBooks: [],
    bookStatusOverrides: nextRetainedOverrides,
    unfilteredDiscoverOffset: countDistinctRecommended(normalizedNextBooks),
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
  visibleBooksCount?: number;
  excludedIds?: Iterable<number>;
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
    discoverVisibleCount,
    priorFilteredCount,
    pageSize,
    visibleBooksCount,
    excludedIds,
  } = params;
  const priorRecommendedCount = countDistinctRecommended(
    existingBooks,
    additionalDiscoverBooks,
  );
  const priorNonRecommendedCursor = Math.max(
    0,
    params.unfilteredDiscoverOffset - priorRecommendedCount,
  );
  const incomingNonRecommendedCount = incomingItems.filter(
    (book) => book.status !== "recommended",
  ).length;

  const seenIds = new Set<number>();
  for (const book of existingBooks) seenIds.add(book.id);
  for (const book of additionalDiscoverBooks) seenIds.add(book.id);
  if (excludedIds) {
    for (const id of excludedIds) seenIds.add(id);
  }

  const newItems: T[] = [];
  for (const rawBook of incomingItems) {
    const book = clearNonRecommendedRunId(rawBook);
    if (seenIds.has(book.id)) continue;
    seenIds.add(book.id);
    newItems.push(book);
  }

  const nextAdditional = [...additionalDiscoverBooks, ...newItems];
  const baseLiveOffset =
    countDistinctRecommended(existingBooks, nextAdditional) +
    priorNonRecommendedCursor +
    incomingNonRecommendedCount;
  const stalledDuplicateOnlySlice =
    incomingItems.length > 0 &&
    newItems.length === 0 &&
    baseLiveOffset <= params.unfilteredDiscoverOffset;
  const liveOffset = stalledDuplicateOnlySlice
    ? params.unfilteredDiscoverOffset + incomingItems.length
    : baseLiveOffset;

  const nextRunPatch =
    responseRunId && !activeRunId
      ? {
          activeRunIdOverride: responseRunId,
          discoverSessionInitializedOverride: true,
        }
      : {};

  return {
    ...nextRunPatch,
    additionalDiscoverBooks: nextAdditional,
    unfilteredDiscoverOffset: liveOffset,
    unfilteredDiscoverHasMore: hasMore,
    discoverVisibleCount:
      visibleBooksCount !== undefined
        ? Math.max(pageSize, visibleBooksCount + pageSize)
        : Math.max(
            discoverVisibleCount + pageSize,
            priorFilteredCount + newItems.length,
          ),
  };
}

export function resolveLibrarrDownloadReconciliation(
  payload:
    | { candidate?: { id?: unknown; status?: unknown; saved_at?: unknown } }
    | null
    | undefined,
  options?: { detached?: boolean },
): {
  candidateId?: number;
  candidateStatus?: string;
  candidateSavedAt?: string;
  shouldInvalidate: boolean;
} {
  if (options?.detached) {
    return {
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: false,
    };
  }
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
  const rawSavedAt = payload?.candidate?.saved_at;
  const candidateSavedAt =
    typeof rawSavedAt === "string" && rawSavedAt.trim()
      ? rawSavedAt.trim()
      : undefined;
  return {
    candidateId,
    candidateStatus,
    ...(candidateSavedAt !== undefined ? { candidateSavedAt } : {}),
    shouldInvalidate: candidateId === undefined || !candidateStatus,
  };
}

export type DiscoverSessionContext = {
  profileId: string;
  headers?: HeadersInit;
  activeView: string;
  hasActiveFilter: boolean;
  activeFilterKey: string;
  search: string;
  searchMode?: SearchMode;
  genre?: string;
  genres?: readonly string[];
  length?: BookLengthBucket;
  excludeGenres?: readonly string[];
  sourceId?: number | null;
  seriesMode?: SeriesMode;
  authorFamiliarity?: AuthorFamiliarity;
  similarToRead?: number | null;
  similarToCandidate?: number | null;
  similarToList?: number | null;
  similarToFavorites?: boolean;
  similarToReads?: readonly number[];
  similarToCandidates?: readonly number[];
  notSimilarToReads?: readonly number[];
  notSimilarToCandidates?: readonly number[];
  publishedAfter?: number | null;
  publishedBefore?: number | null;
  releaseStatus?: ReleaseStatus;
  award?: string;
  honorLevel?: HonorLevelFilter;
  translatedOnly?: boolean;
  originalLanguage?: string;
  country?: string;
  publisher?: string;
  imprint?: string;
  countryFamiliarity?: CountryFamiliarity;
  settingPlace?: string;
  settingPeriod?: string;
  moods?: readonly BookMood[];
  pace?: BookPaceFilter;
  moodStrictness?: MoodStrictness;
  sort?: DiscoverSort;
  digestRequested: boolean;
  digestVisible?: boolean;
  ssrRunId: string;
};

export type DiscoverSessionSlices<T extends ReconcilableBook> = {
  workspaceBooks: readonly T[];
  workspaceShortlistBooks?: readonly T[];
  workspaceDecisions: readonly T[];
  workspaceDigestBooks: readonly T[] | undefined;
  additionalDiscoverBooks: readonly T[];
  additionalDecisionBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  queriedDecisionBooks: readonly T[];
  detachedBooks: Map<number, T>;
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  filteredDiscoverOffset: number;
  filteredDiscoverHasMore: boolean;
  filteredDiscoverLoadedKey: string;
  unfilteredDecisionOffset?: number;
  queriedDecisionOffset?: number;
  discoverVisibleCount: number;
  discoverViewCount: number;
  discoverVisibleBooksCount?: number;
  activeRunIdOverride: string | null;
  discoverSessionInitializedOverride: boolean;
  discoverLoading: boolean;
  filteredDiscoverPending: boolean;
  bookStatusOverrides?: Readonly<Record<number, string>>;
  pendingOverrideIds?: ReadonlySet<number>;
  activeFilterMatcher?: (book: T) => boolean;
  queriedDecisionApiStatus?: "decisions" | "rejected" | "waiting" | "dnf";
  hasLoadedQueriedDecisions?: boolean;
  queriedDecisionMatcher?: (book: T) => boolean;
};

export type DiscoverSessionStatePatch<T extends ReconcilableBook> = {
  workspaceBooks: T[];
  workspaceShortlistBooks: T[];
  workspaceDecisions: T[];
  workspaceDigestBooks: T[] | undefined;
  additionalDiscoverBooks: T[];
  additionalDecisionBooks: T[];
  filteredDiscoverBooks: T[];
  queriedDecisionBooks: T[];
  detachedBooks: Map<number, T>;
  bookStatusOverrides: Record<number, string>;
  unfilteredDiscoverOffset: number;
  unfilteredDiscoverHasMore: boolean;
  filteredDiscoverOffset: number;
  filteredDiscoverHasMore: boolean;
  filteredDiscoverLoadedKey: string;
  filteredDiscoverPending: boolean;
  discoverSimilarAnchor: SimilarAnchor | null;
  discoverSemanticSearch: SemanticSearchMeta | null;
  unfilteredDecisionOffset: number;
  queriedDecisionOffset: number;
  discoverVisibleCount: number;
  activeRunIdOverride: string | null;
  discoverSessionInitializedOverride: boolean;
  discoverSessionStarting: boolean;
  discoverLoading: boolean;
  discoverLoadError: string;
  discoverRunRetryMode: DiscoverRunRetryMode;
  recommendationsImmediate: boolean;
};

export type DiscoverRunOutcome<T> =
  | {
      status: "ready";
      items: T[];
      hasMore: boolean;
      recommendationRunId: string;
    }
  | { status: "aborted" }
  | { status: "stale" }
  | { status: "error"; message: string };

export type DiscoverSessionController<T extends ReconcilableBook> = {
  getEpoch: () => number;
  getInFlightFilterKey: () => string;
  recordCommittedDeltas: (
    updates: readonly BookStatusDelta[],
    fallbackSnapshots?: ReadonlyMap<number, T>,
    sliceRunIds?: ReadonlyMap<number, SliceRecommendationRunIds>,
  ) => void;
  beginReload: () => number;
  notifyFreshServerRun: () => void;
  reapplyCommittedDeltasAfter: (requestSeq: number) => void;
  resetForProfile: () => void;
  abortFiltered: () => void;
  destroy: () => void;
  startOrRefreshRun: (forceNew?: boolean) => Promise<DiscoverRunOutcome<T>>;
  fetchInitialFiltered: (
    key: string,
    searchQuery: string,
    selectedGenre: string | readonly string[],
    selectedSourceId?: number | null,
    selectedSimilarToRead?: number | null,
    selectedSimilarToCandidate?: number | null,
    selectedSimilarToList?: number | null,
    selectedExcludeGenres?: readonly string[],
    selectedPublishedAfter?: number | null,
    selectedPublishedBefore?: number | null,
    selectedLength?: BookLengthBucket,
    selectedSeriesMode?: SeriesMode,
    selectedAuthorFamiliarity?: AuthorFamiliarity,
    selectedReleaseStatus?: ReleaseStatus,
    selectedSearchMode?: SearchMode,
    selectedSort?: DiscoverSort,
    selectedAward?: string,
    selectedHonorLevel?: HonorLevelFilter,
    selectedTranslatedOnly?: boolean,
    selectedOriginalLanguage?: string,
    selectedCountry?: string,
    selectedCountryFamiliarity?: CountryFamiliarity,
    selectedSettingPlace?: string,
    selectedSettingPeriod?: string,
    selectedMoods?: readonly BookMood[],
    selectedPace?: BookPaceFilter,
    selectedMoodStrictness?: MoodStrictness,
    selectedSimilarToReads?: readonly number[],
    selectedSimilarToCandidates?: readonly number[],
    selectedNotSimilarToReads?: readonly number[],
    selectedNotSimilarToCandidates?: readonly number[],
    selectedPublisher?: string,
    selectedImprint?: string,
    selectedSimilarToFavorites?: boolean,
  ) => Promise<PagedRecommendationsOutcome<T>>;
  reloadFiltered: () => Promise<PagedRecommendationsOutcome<T> | undefined>;
  loadMore: () => Promise<PagedRecommendationsOutcome<T> | undefined>;
  retry: () => Promise<unknown>;
};

export function createDiscoverSessionController<
  T extends ReconcilableBook,
>(options: {
  pageSize?: number;
  initialLimit?: number;
  fallbackError?: string;
  fetchFn?: typeof fetch;
  onRefreshReady?: () => void;
  getContext: () => DiscoverSessionContext;
  getSlices: () => DiscoverSessionSlices<T>;
  applyState: (patch: Partial<DiscoverSessionStatePatch<T>>) => void;
}): DiscoverSessionController<T> {
  const pageSize = options.pageSize ?? 8;
  const initialLimit = options.initialLimit ?? 24;
  const fallbackError =
    options.fallbackError ?? "Recommendations could not be loaded.";

  let sessionEpoch = 0;
  let runGeneration = 0;
  let sessionClock = 0;
  let runAbortController: AbortController | null = null;
  let paginationAbortController: AbortController | null = null;
  let filterAbortController: AbortController | null = null;
  let inFlightFilterKey = "";
  let filteredContinuationSeed = "";
  let retryMode: DiscoverRunRetryMode = "none";

  const committedDeltas = new Map<
    number,
    {
      id: number;
      status: string;
      seq: number;
      snapshot?: T;
      sliceRunIds?: SliceRecommendationRunIds;
    }
  >();

  function getActiveRunId(
    slices: DiscoverSessionSlices<T>,
    ctx: DiscoverSessionContext,
  ): string {
    return (slices.activeRunIdOverride ?? ctx.ssrRunId ?? "").trim();
  }

  function isSessionInitialized(
    slices: DiscoverSessionSlices<T>,
    ctx: DiscoverSessionContext,
  ): boolean {
    return slices.discoverSessionInitializedOverride || Boolean(ctx.ssrRunId);
  }

  function buildNonRecommendedExcludeIds(
    slices: DiscoverSessionSlices<T>,
  ): Set<number> {
    const excluded = new Set<number>();
    const restored = new Set<number>();
    for (const entry of committedDeltas.values()) {
      if (entry.status === "recommended") {
        restored.add(entry.id);
      } else {
        excluded.add(entry.id);
      }
    }
    for (const list of [
      slices.workspaceBooks,
      slices.workspaceShortlistBooks ?? [],
      slices.workspaceDecisions,
      slices.additionalDiscoverBooks,
      slices.additionalDecisionBooks,
    ]) {
      for (const book of list) {
        if (restored.has(book.id)) continue;
        if (book.status !== "recommended") {
          excluded.add(book.id);
        }
      }
    }
    for (const [id, book] of slices.detachedBooks.entries()) {
      if (restored.has(id)) continue;
      if (book.status !== "recommended") {
        excluded.add(id);
      }
    }
    return excluded;
  }

  function applyDeltasAfterSeq(
    requestSeq: number,
    baseSlices: WorkspaceBookSlices<T>,
    sliceOptions: {
      activeFilteredKey?: string;
      hasLoadedActiveFilter?: boolean;
      activeFilterMatcher?: (book: T) => boolean;
      stripUnfilteredRunIds?: boolean;
      queriedDecisionApiStatus?: "decisions" | "rejected" | "waiting" | "dnf";
      hasLoadedQueriedDecisions?: boolean;
      queriedDecisionMatcher?: (book: T) => boolean;
    },
  ) {
    const newerEntries = [...committedDeltas.values()]
      .filter((entry) => entry.seq > requestSeq)
      .sort((left, right) => left.seq - right.seq);
    if (newerEntries.length === 0) {
      return null;
    }
    const fallbackSnapshots = new Map<number, T>();
    const sliceRunIds = new Map<number, SliceRecommendationRunIds>();
    const updates: BookStatusDelta[] = [];
    for (const entry of newerEntries) {
      updates.push({ id: entry.id, status: entry.status });
      if (entry.snapshot) {
        fallbackSnapshots.set(
          entry.id,
          sliceOptions.stripUnfilteredRunIds && entry.snapshot.recommendation_run_id
            ? { ...entry.snapshot, recommendation_run_id: "" }
            : entry.snapshot,
        );
      }
      if (entry.sliceRunIds) {
        sliceRunIds.set(
          entry.id,
          sliceOptions.stripUnfilteredRunIds
            ? { ...entry.sliceRunIds, unfilteredRunId: "" }
            : entry.sliceRunIds,
        );
      } else if (sliceOptions.stripUnfilteredRunIds) {
        sliceRunIds.set(entry.id, { unfilteredRunId: "" });
      }
    }
    return applyBookStatusDeltas(baseSlices, updates, {
      fallbackSnapshots,
      ...(sliceRunIds.size > 0 ? { sliceRunIds } : {}),
      activeFilteredKey: sliceOptions.activeFilteredKey,
      hasLoadedActiveFilter: sliceOptions.hasLoadedActiveFilter,
      activeFilterMatcher: sliceOptions.activeFilterMatcher,
      queriedDecisionApiStatus: sliceOptions.queriedDecisionApiStatus,
      hasLoadedQueriedDecisions: sliceOptions.hasLoadedQueriedDecisions,
      queriedDecisionMatcher: sliceOptions.queriedDecisionMatcher,
    });
  }

  function recordCommittedDeltas(
    updates: readonly BookStatusDelta[],
    fallbackSnapshots?: ReadonlyMap<number, T>,
    sliceRunIds?: ReadonlyMap<number, SliceRecommendationRunIds>,
  ) {
    if (!updates.length) return;
    const seq = ++sessionClock;
    const slices = options.getSlices();
    const knownById = new Map<number, T>();
    for (const list of [
      slices.workspaceBooks,
      slices.workspaceShortlistBooks ?? [],
      slices.workspaceDigestBooks ?? [],
      slices.workspaceDecisions,
      slices.additionalDiscoverBooks,
      slices.filteredDiscoverBooks,
      slices.additionalDecisionBooks,
      slices.queriedDecisionBooks,
      [...slices.detachedBooks.values()],
    ]) {
      for (const book of list) {
        if (!knownById.has(book.id)) knownById.set(book.id, book);
      }
    }
    for (const item of updates) {
      if (!Number.isInteger(item.id) || item.id <= 0 || !item.status) continue;
      const priorEntry = committedDeltas.get(item.id);
      const prior = priorEntry?.snapshot;
      const fallbackBook = fallbackSnapshots?.get(item.id);
      const rawSnapshot = fallbackBook ?? knownById.get(item.id) ?? prior;
      const explicitSliceIds = sliceRunIds?.get(item.id);
      let resolvedSliceIds = explicitSliceIds ?? priorEntry?.sliceRunIds;
      if (!resolvedSliceIds && fallbackBook?.recommendation_run_id) {
        resolvedSliceIds = {
          unfilteredRunId: fallbackBook.recommendation_run_id,
        };
      }
      committedDeltas.set(item.id, {
        id: item.id,
        status: item.status,
        seq,
        ...(rawSnapshot
          ? {
              snapshot: {
                ...rawSnapshot,
                status: item.status,
                ...(item.status !== "recommended" &&
                "recommendation_run_id" in rawSnapshot
                  ? { recommendation_run_id: "" }
                  : {}),
              },
            }
          : {}),
        ...(resolvedSliceIds ? { sliceRunIds: resolvedSliceIds } : {}),
      });
    }
  }

  function beginReload(): number {
    return ++sessionClock;
  }

  function notifyFreshServerRun() {
    runGeneration += 1;
    if (runAbortController) {
      runAbortController.abort();
      runAbortController = null;
    }
    if (paginationAbortController) {
      paginationAbortController.abort();
      paginationAbortController = null;
    }
    const ctx = options.getContext();
    retryMode = "none";
    options.applyState({
      discoverSessionStarting: false,
      ...(!ctx.hasActiveFilter ? { discoverLoading: false } : {}),
      discoverLoadError: "",
      discoverRunRetryMode: "none",
    });
  }

  function reapplyCommittedDeltasAfter(requestSeq: number) {
    const slices = options.getSlices();
    const priorUnfilteredRecommended = countDistinctRecommended(
      slices.workspaceBooks,
      slices.additionalDiscoverBooks,
    );
    const priorFilteredRecommended = countDistinctRecommended(
      slices.filteredDiscoverBooks,
    );
    const applied = applyDeltasAfterSeq(
      requestSeq,
      {
        serverBooks: slices.workspaceBooks,
        serverShortlistBooks: slices.workspaceShortlistBooks,
        serverDecisions: slices.workspaceDecisions,
        digestReviewBooks: slices.workspaceDigestBooks ?? [],
        additionalDiscoverBooks: slices.additionalDiscoverBooks,
        additionalDecisionBooks: slices.additionalDecisionBooks,
        filteredDiscoverBooks: slices.filteredDiscoverBooks,
        queriedDecisionBooks: slices.queriedDecisionBooks,
        detachedBooks: slices.detachedBooks,
      },
      {
        activeFilteredKey: slices.filteredDiscoverLoadedKey,
        hasLoadedActiveFilter: slices.filteredDiscoverLoadedKey !== "",
        activeFilterMatcher: slices.activeFilterMatcher,
        queriedDecisionApiStatus: slices.queriedDecisionApiStatus,
        hasLoadedQueriedDecisions: slices.hasLoadedQueriedDecisions,
        queriedDecisionMatcher: slices.queriedDecisionMatcher,
      },
    );
    if (!applied) return;
    options.applyState({
      workspaceBooks: applied.serverBooks,
      ...(slices.workspaceShortlistBooks !== undefined
        ? { workspaceShortlistBooks: applied.serverShortlistBooks }
        : {}),
      workspaceDecisions: applied.serverDecisions,
      ...(Array.isArray(slices.workspaceDigestBooks)
        ? { workspaceDigestBooks: applied.digestReviewBooks }
        : {}),
      additionalDiscoverBooks: applied.additionalDiscoverBooks,
      additionalDecisionBooks: applied.additionalDecisionBooks,
      filteredDiscoverBooks: applied.filteredDiscoverBooks,
      queriedDecisionBooks: applied.queriedDecisionBooks,
      detachedBooks: applied.detachedBooks,
      unfilteredDiscoverOffset: preserveNonRecommendedCursor(
        slices.unfilteredDiscoverOffset,
        priorUnfilteredRecommended,
        applied.unfilteredDiscoverOffset,
      ),
      unfilteredDecisionOffset: applied.unfilteredDecisionOffset,
      ...(slices.filteredDiscoverLoadedKey !== ""
        ? {
            filteredDiscoverOffset: preserveNonRecommendedCursor(
              slices.filteredDiscoverOffset,
              priorFilteredRecommended,
              applied.filteredDiscoverOffset,
            ),
          }
        : {}),
      ...(slices.hasLoadedQueriedDecisions
        ? { queriedDecisionOffset: applied.queriedDecisionOffset }
        : {}),
    });
  }

  function resetForProfile() {
    sessionEpoch += 1;
    runGeneration += 1;
    sessionClock += 1;
    committedDeltas.clear();
    runAbortController?.abort();
    runAbortController = null;
    paginationAbortController?.abort();
    paginationAbortController = null;
    filterAbortController?.abort();
    filterAbortController = null;
    inFlightFilterKey = "";
    retryMode = "none";
    options.applyState({
      discoverSessionStarting: false,
      discoverLoading: false,
      filteredDiscoverPending: false,
      discoverLoadError: "",
      discoverRunRetryMode: "none",
    });
  }

  function abortFiltered() {
    filterAbortController?.abort();
    filterAbortController = null;
    inFlightFilterKey = "";
    filteredContinuationSeed = "";
    if (retryMode === "filtered" || retryMode === "filtered-pagination") {
      retryMode = "none";
    }
  }

  function destroy() {
    sessionEpoch += 1;
    runGeneration += 1;
    runAbortController?.abort();
    runAbortController = null;
    paginationAbortController?.abort();
    paginationAbortController = null;
    filterAbortController?.abort();
    filterAbortController = null;
    inFlightFilterKey = "";
  }

  async function startOrRefreshRun(
    forceNew = false,
  ): Promise<DiscoverRunOutcome<T>> {
    const ctx = options.getContext();
    const slices = options.getSlices();
    const currentRunId = getActiveRunId(slices, ctx);
    const initialized = isSessionInitialized(slices, ctx);

    if (!forceNew) {
      if (runAbortController !== null) {
        return { status: "aborted" };
      }
      if ((currentRunId || initialized) && retryMode !== "initial") {
        return { status: "stale" };
      }
    } else {
      runAbortController?.abort();
      runAbortController = null;
      paginationAbortController?.abort();
      paginationAbortController = null;
    }

    const expectedEpoch = sessionEpoch;
    const expectedProfileId = ctx.profileId;
    const expectedRunGen = ++runGeneration;
    const requestSeq = ++sessionClock;
    const nonRecommendedAtRequestStart = buildNonRecommendedExcludeIds(slices);
    const controller = new AbortController();
    runAbortController = controller;
    retryMode = "none";

    options.applyState({
      discoverSessionStarting: true,
      ...(ctx.hasActiveFilter
        ? { filteredDiscoverPending: true }
        : { discoverLoading: false }),
      discoverLoadError: "",
      discoverRunRetryMode: "none",
    });

    try {
      const result = await fetchRecommendationsPage<T>({
        query: {
          status: "recommended",
          limit: initialLimit,
          offset: 0,
        },
        headers: ctx.headers,
        signal: controller.signal,
        fallbackError,
        fetchFn: options.fetchFn,
      });

      if (
        controller.signal.aborted ||
        runAbortController !== controller
      ) {
        return { status: "aborted" };
      }
      const latestCtx = options.getContext();
      if (
        sessionEpoch !== expectedEpoch ||
        runGeneration !== expectedRunGen ||
        latestCtx.profileId !== expectedProfileId
      ) {
        return { status: "stale" };
      }

      const latestSlices = options.getSlices();
      const nonRecommendedBeforeRequest = new Set(nonRecommendedAtRequestStart);
      for (const list of [
        latestSlices.workspaceBooks,
        latestSlices.workspaceShortlistBooks ?? [],
        latestSlices.workspaceDecisions,
        latestSlices.additionalDiscoverBooks,
        latestSlices.additionalDecisionBooks,
        [...latestSlices.detachedBooks.values()],
      ]) {
        for (const book of list) {
          if (book.status === "recommended") continue;
          const delta = committedDeltas.get(book.id);
          if (!delta || delta.seq <= requestSeq) {
            nonRecommendedBeforeRequest.add(book.id);
          }
        }
      }
      for (const entry of committedDeltas.values()) {
        if (entry.seq > requestSeq && entry.status === "recommended") {
          nonRecommendedBeforeRequest.delete(entry.id);
        }
      }
      const filteredIncoming = result.items
        .map(clearNonRecommendedRunId)
        .filter(
          (book) =>
            book.status === "recommended" &&
            !nonRecommendedBeforeRequest.has(book.id),
        );
      const resolvedRunId =
        (filteredIncoming.length > 0 ? result.recommendationRunId : "") ||
        filteredIncoming
          .find((item) => item.status === "recommended" && item.recommendation_run_id)
          ?.recommendation_run_id?.trim() ||
        "";

      const baseWorkspaceBooks = replaceRecommendedWorkspaceBooks(
        latestSlices.workspaceBooks,
        filteredIncoming,
        [latestSlices.additionalDiscoverBooks],
      );
      const baseDigestBooks = Array.isArray(latestSlices.workspaceDigestBooks)
        ? overlayDigestRunIds(latestSlices.workspaceDigestBooks, filteredIncoming)
        : undefined;
      const baseDetached = new Map<number, T>();
      for (const [id, book] of latestSlices.detachedBooks.entries()) {
        if (forceNew && book.status === "recommended") continue;
        baseDetached.set(id, clearNonRecommendedRunId(book));
      }

      const appliedNewer = applyDeltasAfterSeq(
        requestSeq,
        {
          serverBooks: baseWorkspaceBooks,
          serverShortlistBooks: latestSlices.workspaceShortlistBooks,
          serverDecisions: latestSlices.workspaceDecisions,
          digestReviewBooks: baseDigestBooks ?? [],
          additionalDiscoverBooks: [],
          additionalDecisionBooks: latestSlices.additionalDecisionBooks,
          filteredDiscoverBooks: latestSlices.filteredDiscoverBooks,
          queriedDecisionBooks: latestSlices.queriedDecisionBooks,
          detachedBooks: baseDetached,
        },
        {
          activeFilteredKey: latestSlices.filteredDiscoverLoadedKey,
          hasLoadedActiveFilter: latestSlices.filteredDiscoverLoadedKey !== "",
          activeFilterMatcher: latestSlices.activeFilterMatcher,
          stripUnfilteredRunIds: forceNew,
          queriedDecisionApiStatus: latestSlices.queriedDecisionApiStatus,
          hasLoadedQueriedDecisions: latestSlices.hasLoadedQueriedDecisions,
          queriedDecisionMatcher: latestSlices.queriedDecisionMatcher,
        },
      );

      runAbortController = null;
      retryMode = "none";

      const finalWorkspaceBooks = appliedNewer
        ? appliedNewer.serverBooks
        : baseWorkspaceBooks;
      const finalAdditionalDiscover = appliedNewer
        ? appliedNewer.additionalDiscoverBooks
        : [];
      const nextUnfilteredOffset = appliedNewer
        ? appliedNewer.unfilteredDiscoverOffset
        : countDistinctRecommended(finalWorkspaceBooks, finalAdditionalDiscover);

      options.applyState({
        workspaceBooks: finalWorkspaceBooks,
        ...(appliedNewer
          ? {
              ...(latestSlices.workspaceShortlistBooks !== undefined
                ? { workspaceShortlistBooks: appliedNewer.serverShortlistBooks }
                : {}),
              workspaceDecisions: appliedNewer.serverDecisions,
              additionalDecisionBooks: appliedNewer.additionalDecisionBooks,
              filteredDiscoverBooks: appliedNewer.filteredDiscoverBooks,
              queriedDecisionBooks: appliedNewer.queriedDecisionBooks,
              detachedBooks: appliedNewer.detachedBooks,
              ...(latestSlices.filteredDiscoverLoadedKey !== ""
                ? { filteredDiscoverOffset: appliedNewer.filteredDiscoverOffset }
                : {}),
              ...(latestSlices.hasLoadedQueriedDecisions
                ? { queriedDecisionOffset: appliedNewer.queriedDecisionOffset }
                : {}),
            }
          : forceNew
            ? { detachedBooks: baseDetached }
            : {}),
        ...(forceNew && latestSlices.bookStatusOverrides
          ? {
              bookStatusOverrides: retainPendingOverrides(
                latestSlices.bookStatusOverrides,
                latestSlices.pendingOverrideIds,
              ),
            }
          : {}),
        ...(baseDigestBooks !== undefined
          ? {
              workspaceDigestBooks: appliedNewer
                ? appliedNewer.digestReviewBooks
                : baseDigestBooks,
            }
          : {}),
        additionalDiscoverBooks: finalAdditionalDiscover,
        unfilteredDiscoverOffset: nextUnfilteredOffset,
        unfilteredDiscoverHasMore: result.hasMore,
        discoverVisibleCount: pageSize,
        activeRunIdOverride: resolvedRunId || null,
        discoverSessionInitializedOverride: true,
        discoverSessionStarting: false,
        ...(!forceNew && latestCtx.hasActiveFilter && latestCtx.activeView !== "discover"
          ? { filteredDiscoverPending: false }
          : {}),
        discoverLoadError: "",
        discoverRunRetryMode: "none",
        ...(latestCtx.activeView === "discover"
          ? { recommendationsImmediate: true }
          : {}),
      });

      if (forceNew) {
        options.onRefreshReady?.();
      }

      return {
        status: "ready",
        items: filteredIncoming,
        hasMore: result.hasMore,
        recommendationRunId: resolvedRunId,
      };
    } catch (error) {
      if (
        controller.signal.aborted ||
        isAbortError(error) ||
        runAbortController !== controller
      ) {
        return { status: "aborted" };
      }
      const latestCtx = options.getContext();
      if (
        sessionEpoch !== expectedEpoch ||
        runGeneration !== expectedRunGen ||
        latestCtx.profileId !== expectedProfileId
      ) {
        return { status: "stale" };
      }

      runAbortController = null;
      const nextRetryMode: DiscoverRunRetryMode = forceNew
        ? "refresh"
        : "initial";
      retryMode = nextRetryMode;
      const message = clientFetchErrorMessage(error, fallbackError);
      options.applyState({
        discoverSessionStarting: false,
        ...(latestCtx.hasActiveFilter ? { filteredDiscoverPending: false } : {}),
        discoverLoadError: message,
        discoverRunRetryMode: nextRetryMode,
      });
      return { status: "error", message };
    }
  }

  async function fetchInitialFiltered(
    key: string,
    searchQuery: string,
    selectedGenre: string | readonly string[],
    selectedSourceId: number | null = null,
    selectedSimilarToRead: number | null = null,
    selectedSimilarToCandidate: number | null = null,
    selectedSimilarToList: number | null = null,
    selectedExcludeGenres: readonly string[] = [],
    selectedPublishedAfter: number | null = null,
    selectedPublishedBefore: number | null = null,
    selectedLength: BookLengthBucket = "",
    selectedSeriesMode: SeriesMode = "all",
    selectedAuthorFamiliarity: AuthorFamiliarity = "all",
    selectedReleaseStatus: ReleaseStatus = "all",
    selectedSearchMode: SearchMode = "literal",
    selectedSort: DiscoverSort = "score",
    selectedAward = "",
    selectedHonorLevel: HonorLevelFilter = "",
    selectedTranslatedOnly = false,
    selectedOriginalLanguage = "",
    selectedCountry = "",
    selectedCountryFamiliarity: CountryFamiliarity = "all",
    selectedSettingPlace = "",
    selectedSettingPeriod = "",
    selectedMoods: readonly BookMood[] = [],
    selectedPace: BookPaceFilter = "",
    selectedMoodStrictness?: MoodStrictness,
    selectedSimilarToReads?: readonly number[],
    selectedSimilarToCandidates?: readonly number[],
    selectedNotSimilarToReads?: readonly number[],
    selectedNotSimilarToCandidates?: readonly number[],
    selectedPublisher = "",
    selectedImprint = "",
    selectedSimilarToFavorites = false,
  ): Promise<PagedRecommendationsOutcome<T>> {
    const ctx = options.getContext();
    const slices = options.getSlices();
    const expectedEpoch = sessionEpoch;
    const expectedProfileId = ctx.profileId;
    const requestSeq = ++sessionClock;
    const normalizedSourceId =
      typeof selectedSourceId === "number" &&
      Number.isSafeInteger(selectedSourceId) &&
      selectedSourceId > 0
        ? selectedSourceId
        : null;
    const resolvedSimilar = resolveNormalizedSimilarSeeds({
      similarToRead: selectedSimilarToRead,
      similarToCandidate: selectedSimilarToCandidate,
      similarToList: selectedSimilarToList,
      similarToFavorites: selectedSimilarToFavorites,
      similarToReads: selectedSimilarToReads,
      similarToCandidates: selectedSimilarToCandidates,
      notSimilarToReads: selectedNotSimilarToReads,
      notSimilarToCandidates: selectedNotSimilarToCandidates,
    });
    const hasSimilarityFilter = hasAnySimilarSeeds(resolvedSimilar);
    const isSemanticSearch =
      selectedSearchMode === "semantic" &&
      Boolean(searchQuery.trim()) &&
      !hasSimilarityFilter;
    // Reset continuation seed whenever starting a new filtered slate, and do
    // not inherit the unfiltered Discover run seed when scoping to a source,
    // similarity anchor, or semantic query so paginated offsets never mix slates.
    filteredContinuationSeed = "";
    const seedRunId =
      normalizedSourceId !== null || hasSimilarityFilter || isSemanticSearch
        ? ""
        : getActiveRunId(slices, ctx);
    inFlightFilterKey = key;

    try {
      const normalizedSelectedGenres =
        typeof selectedGenre === "string"
          ? selectedGenre.trim()
            ? [selectedGenre.trim()]
            : []
          : selectedGenre;
      return await runPagedRecommendationsRequest<T>({
        query: {
          status: "recommended",
          limit: pageSize,
          offset: 0,
          ...(seedRunId ? { seedRunId } : {}),
          search: searchQuery,
          ...(isSemanticSearch ? { searchMode: "semantic" as const } : {}),
          ...(normalizedSelectedGenres.length > 0
            ? { genres: normalizedSelectedGenres }
            : {}),
          ...(normalizeBookLength(selectedLength)
            ? { length: normalizeBookLength(selectedLength) }
            : {}),
          ...(selectedExcludeGenres.length > 0
            ? { excludeGenres: selectedExcludeGenres }
            : {}),
          ...(normalizedSourceId !== null ? { sourceId: normalizedSourceId } : {}),
          ...(selectedSeriesMode && selectedSeriesMode !== "all"
            ? { seriesMode: selectedSeriesMode }
            : {}),
          ...(selectedAuthorFamiliarity && selectedAuthorFamiliarity !== "all"
            ? { authorFamiliarity: selectedAuthorFamiliarity }
            : {}),
          ...(resolvedSimilar.similarToReads.length > 0
            ? { similarToReads: resolvedSimilar.similarToReads }
            : {}),
          ...(resolvedSimilar.similarToCandidates.length > 0
            ? { similarToCandidates: resolvedSimilar.similarToCandidates }
            : {}),
          ...(resolvedSimilar.notSimilarToReads.length > 0
            ? { notSimilarToReads: resolvedSimilar.notSimilarToReads }
            : {}),
          ...(resolvedSimilar.notSimilarToCandidates.length > 0
            ? { notSimilarToCandidates: resolvedSimilar.notSimilarToCandidates }
            : {}),
          ...(resolvedSimilar.similarToList !== null
            ? { similarToList: resolvedSimilar.similarToList }
            : {}),
          ...(resolvedSimilar.similarToFavorites
            ? { similarToFavorites: true }
            : {}),
          ...(selectedPublishedAfter !== null
            ? { publishedAfter: selectedPublishedAfter }
            : {}),
          ...(selectedPublishedBefore !== null
            ? { publishedBefore: selectedPublishedBefore }
            : {}),
          ...(selectedReleaseStatus && selectedReleaseStatus !== "all"
            ? { releaseStatus: selectedReleaseStatus }
            : {}),
          ...(selectedAward.trim() ? { award: selectedAward.trim() } : {}),
          ...(normalizeHonorLevelFilter(selectedHonorLevel)
            ? { honorLevel: normalizeHonorLevelFilter(selectedHonorLevel) }
            : {}),
          ...(selectedTranslatedOnly ? { translatedOnly: true } : {}),
          ...(selectedOriginalLanguage.trim()
            ? { originalLanguage: selectedOriginalLanguage.trim() }
            : {}),
          ...(selectedCountry.trim() ? { country: selectedCountry.trim() } : {}),
          ...(selectedPublisher.trim() ? { publisher: selectedPublisher.trim() } : {}),
          ...(selectedImprint.trim() ? { imprint: selectedImprint.trim() } : {}),
          ...(selectedCountryFamiliarity && selectedCountryFamiliarity !== "all"
            ? { countryFamiliarity: selectedCountryFamiliarity }
            : {}),
          ...(selectedSettingPlace.trim()
            ? { settingPlace: selectedSettingPlace.trim() }
            : {}),
          ...(selectedSettingPeriod.trim()
            ? { settingPeriod: selectedSettingPeriod.trim() }
            : {}),
          ...(normalizeMoods(selectedMoods).length > 0
            ? { moods: normalizeMoods(selectedMoods) }
            : {}),
          ...(normalizePaceFilter(selectedPace)
            ? { pace: normalizePaceFilter(selectedPace) }
            : {}),
          ...(selectedMoodStrictness &&
          (normalizeMoods(selectedMoods).length > 0 ||
            normalizePaceFilter(selectedPace) !== "" ||
            normalizeBookLength(selectedLength) !== "")
            ? { moodStrictness: normalizeMoodStrictness(selectedMoodStrictness) }
            : {}),
          ...(selectedSort && selectedSort !== "score"
            ? { sort: selectedSort }
            : {}),
        },
        headers: ctx.headers,
        fallbackError,
        fetchFn: options.fetchFn,
        getController: () => filterAbortController,
        setController: (next) => {
          filterAbortController = next;
        },
        setLoading: (loading) => {
          options.applyState({ discoverLoading: loading });
        },
        setError: (message) => {
          options.applyState({ discoverLoadError: message });
        },
        isCurrent: () => {
          const latest = options.getContext();
          return (
            sessionEpoch === expectedEpoch &&
            latest.profileId === expectedProfileId &&
            latest.hasActiveFilter &&
            latest.activeFilterKey === key
          );
        },
        onSuccess: (result) => {
          retryMode = "none";
          const latestCtx = options.getContext();
          const latestSlices = options.getSlices();
          const excludedIds = buildNonRecommendedExcludeIds(latestSlices);
          const nonRecommendedIncomingCount = result.items.filter(
            (book) => book.status !== "recommended",
          ).length;
          const reconciledFiltered = result.items
            .map(clearNonRecommendedRunId)
            .filter(
              (book) =>
                book.status === "recommended" && !excludedIds.has(book.id),
            );
          const appliedNewer = applyDeltasAfterSeq(
            requestSeq,
            {
              serverBooks: latestSlices.workspaceBooks,
              serverShortlistBooks: latestSlices.workspaceShortlistBooks,
              serverDecisions: latestSlices.workspaceDecisions,
              digestReviewBooks: latestSlices.workspaceDigestBooks ?? [],
              additionalDiscoverBooks: latestSlices.additionalDiscoverBooks,
              additionalDecisionBooks: latestSlices.additionalDecisionBooks,
              filteredDiscoverBooks: reconciledFiltered,
              queriedDecisionBooks: latestSlices.queriedDecisionBooks,
              detachedBooks: latestSlices.detachedBooks,
            },
            {
              queriedDecisionApiStatus: latestSlices.queriedDecisionApiStatus,
              hasLoadedQueriedDecisions: latestSlices.hasLoadedQueriedDecisions,
              queriedDecisionMatcher: latestSlices.queriedDecisionMatcher,
              activeFilteredKey: key,
              hasLoadedActiveFilter: true,
              activeFilterMatcher: latestSlices.activeFilterMatcher,
            },
          );
          filteredContinuationSeed = result.recommendationRunId;
          const finalFiltered = appliedNewer
            ? appliedNewer.filteredDiscoverBooks.filter(
                (book) => book.status === "recommended",
              )
            : reconciledFiltered;
          options.applyState({
            ...(appliedNewer
              ? {
                  workspaceBooks: appliedNewer.serverBooks,
                  ...(latestSlices.workspaceShortlistBooks !== undefined
                    ? {
                        workspaceShortlistBooks:
                          appliedNewer.serverShortlistBooks,
                      }
                    : {}),
                  workspaceDecisions: appliedNewer.serverDecisions,
                  ...(Array.isArray(latestSlices.workspaceDigestBooks)
                    ? { workspaceDigestBooks: appliedNewer.digestReviewBooks }
                    : {}),
                  additionalDiscoverBooks: appliedNewer.additionalDiscoverBooks,
                  additionalDecisionBooks: appliedNewer.additionalDecisionBooks,
                  queriedDecisionBooks: appliedNewer.queriedDecisionBooks,
                  detachedBooks: appliedNewer.detachedBooks,
                  unfilteredDiscoverOffset: preserveNonRecommendedCursor(
                    latestSlices.unfilteredDiscoverOffset,
                    countDistinctRecommended(
                      latestSlices.workspaceBooks,
                      latestSlices.additionalDiscoverBooks,
                    ),
                    appliedNewer.unfilteredDiscoverOffset,
                  ),
                  unfilteredDecisionOffset: appliedNewer.unfilteredDecisionOffset,
                  ...(latestSlices.hasLoadedQueriedDecisions
                    ? { queriedDecisionOffset: appliedNewer.queriedDecisionOffset }
                    : {}),
                }
              : {}),
            filteredDiscoverBooks: finalFiltered,
            filteredDiscoverOffset:
              countDistinctRecommended(finalFiltered) +
              nonRecommendedIncomingCount,
            filteredDiscoverHasMore: result.items.length > 0 && result.hasMore,
            filteredDiscoverLoadedKey: key,
            filteredDiscoverPending: false,
            ...(hasSimilarityFilter
              ? { discoverSimilarAnchor: result.similarAnchor ?? null }
              : {}),
            discoverSemanticSearch: isSemanticSearch
              ? (result.semanticSearch ?? null)
              : null,
            discoverRunRetryMode: "none",
            discoverVisibleCount: pageSize,
            ...(latestCtx.activeView === "discover"
              ? { recommendationsImmediate: true }
              : {}),
          });
        },
        onError: () => {
          retryMode = "filtered";
          options.applyState({
            filteredDiscoverBooks: [],
            filteredDiscoverOffset: 0,
            filteredDiscoverHasMore: false,
            filteredDiscoverLoadedKey: key,
            filteredDiscoverPending: false,
            discoverRunRetryMode: "filtered",
          });
        },
      });
    } finally {
      if (inFlightFilterKey === key) {
        inFlightFilterKey = "";
      }
    }
  }

  async function reloadFiltered(): Promise<
    PagedRecommendationsOutcome<T> | undefined
  > {
    const ctx = options.getContext();
    if (!ctx.hasActiveFilter) return undefined;
    options.applyState({
      filteredDiscoverPending: true,
      discoverLoadError: "",
      ...(ctx.activeView === "discover"
        ? { recommendationsImmediate: true }
        : {}),
    });
    return fetchInitialFiltered(
      ctx.activeFilterKey,
      ctx.search.trim(),
      ctx.genres !== undefined
        ? [...ctx.genres]
        : (ctx.genre ?? "").trim(),
      ctx.sourceId ?? null,
      ctx.similarToRead ?? null,
      ctx.similarToCandidate ?? null,
      ctx.similarToList ?? null,
      ctx.excludeGenres ?? [],
      ctx.publishedAfter ?? null,
      ctx.publishedBefore ?? null,
      ctx.length ?? "",
      ctx.seriesMode ?? "all",
      ctx.authorFamiliarity ?? "all",
      ctx.releaseStatus ?? "all",
      ctx.searchMode ?? "literal",
      ctx.sort ?? "score",
      ctx.award ?? "",
      ctx.honorLevel ?? "",
      ctx.translatedOnly ?? false,
      ctx.originalLanguage ?? "",
      ctx.country ?? "",
      ctx.countryFamiliarity ?? "all",
      ctx.settingPlace ?? "",
      ctx.settingPeriod ?? "",
      ctx.moods ?? [],
      ctx.pace ?? "",
      ctx.moodStrictness,
      ctx.similarToReads,
      ctx.similarToCandidates,
      ctx.notSimilarToReads,
      ctx.notSimilarToCandidates,
      ctx.publisher ?? "",
      ctx.imprint ?? "",
      ctx.similarToFavorites ?? false,
    );
  }

  async function loadMore(): Promise<
    PagedRecommendationsOutcome<T> | undefined
  > {
    const ctx = options.getContext();
    const slices = options.getSlices();
    if (
      slices.discoverLoading ||
      slices.filteredDiscoverPending ||
      ctx.digestRequested ||
      ctx.digestVisible
    ) {
      return undefined;
    }
    if (!ctx.hasActiveFilter && runAbortController !== null) {
      return undefined;
    }
    if (slices.discoverVisibleCount < slices.discoverViewCount) {
      retryMode = "none";
      const baseVisible =
        slices.discoverVisibleBooksCount ?? slices.discoverVisibleCount;
      options.applyState({
        discoverVisibleCount: Math.min(
          Math.max(pageSize, baseVisible + pageSize),
          slices.discoverViewCount,
        ),
        discoverLoadError: "",
        discoverRunRetryMode: "none",
        ...(ctx.activeView === "discover"
          ? { recommendationsImmediate: true }
          : {}),
      });
      return undefined;
    }

    const filteredMode = ctx.hasActiveFilter;
    const effectiveHasMore = filteredMode
      ? slices.filteredDiscoverLoadedKey === ctx.activeFilterKey &&
        slices.filteredDiscoverHasMore
      : slices.unfilteredDiscoverHasMore;
    if (!effectiveHasMore) return undefined;

    const expectedEpoch = sessionEpoch;
    const expectedProfileId = ctx.profileId;
    const expectedFilterKey = ctx.activeFilterKey;
    const expectedRunGen = runGeneration;
    const expectedRunId = getActiveRunId(slices, ctx);
    const normalizedSourceId =
      typeof ctx.sourceId === "number" &&
      Number.isSafeInteger(ctx.sourceId) &&
      ctx.sourceId > 0
        ? ctx.sourceId
        : null;
    const resolvedSimilar = resolveNormalizedSimilarSeeds({
      similarToRead: ctx.similarToRead,
      similarToCandidate: ctx.similarToCandidate,
      similarToList: ctx.similarToList,
      similarToFavorites: ctx.similarToFavorites,
      similarToReads: ctx.similarToReads,
      similarToCandidates: ctx.similarToCandidates,
      notSimilarToReads: ctx.notSimilarToReads,
      notSimilarToCandidates: ctx.notSimilarToCandidates,
    });
    const hasSimilarityFilter = hasAnySimilarSeeds(resolvedSimilar);
    const isSemanticSearch =
      ctx.searchMode === "semantic" &&
      Boolean(ctx.search.trim()) &&
      !hasSimilarityFilter;
    const seedRunId = filteredMode
      ? filteredContinuationSeed ||
        (normalizedSourceId !== null || hasSimilarityFilter || isSemanticSearch
          ? ""
          : expectedRunId)
      : expectedRunId;
    const requestSeq = ++sessionClock;
    const offset = filteredMode
      ? slices.filteredDiscoverOffset
      : slices.unfilteredDiscoverOffset;

    return runPagedRecommendationsRequest<T>({
      query: {
        status: "recommended",
        limit: pageSize,
        offset,
        ...(seedRunId ? { seedRunId } : {}),
        ...(filteredMode
          ? {
              search: ctx.search.trim(),
              ...(isSemanticSearch ? { searchMode: "semantic" as const } : {}),
              ...(ctx.genres !== undefined
                ? ctx.genres.length > 0
                  ? { genres: ctx.genres }
                  : {}
                : (ctx.genre ?? "").trim()
                  ? { genre: (ctx.genre ?? "").trim() }
                  : {}),
              ...(normalizeBookLength(ctx.length)
                ? { length: normalizeBookLength(ctx.length) }
                : {}),
              ...((ctx.excludeGenres?.length ?? 0) > 0
                ? { excludeGenres: ctx.excludeGenres }
                : {}),
              ...(normalizedSourceId !== null
                ? { sourceId: normalizedSourceId }
                : {}),
              ...(ctx.seriesMode && ctx.seriesMode !== "all"
                ? { seriesMode: ctx.seriesMode }
                : {}),
              ...(ctx.authorFamiliarity && ctx.authorFamiliarity !== "all"
                ? { authorFamiliarity: ctx.authorFamiliarity }
                : {}),
              ...(resolvedSimilar.similarToReads.length > 0
                ? { similarToReads: resolvedSimilar.similarToReads }
                : {}),
              ...(resolvedSimilar.similarToCandidates.length > 0
                ? { similarToCandidates: resolvedSimilar.similarToCandidates }
                : {}),
              ...(resolvedSimilar.notSimilarToReads.length > 0
                ? { notSimilarToReads: resolvedSimilar.notSimilarToReads }
                : {}),
              ...(resolvedSimilar.notSimilarToCandidates.length > 0
                ? { notSimilarToCandidates: resolvedSimilar.notSimilarToCandidates }
                : {}),
              ...(resolvedSimilar.similarToList !== null
                ? { similarToList: resolvedSimilar.similarToList }
                : {}),
              ...(resolvedSimilar.similarToFavorites
                ? { similarToFavorites: true }
                : {}),
              ...(ctx.publishedAfter !== undefined && ctx.publishedAfter !== null
                ? { publishedAfter: ctx.publishedAfter }
                : {}),
              ...(ctx.publishedBefore !== undefined && ctx.publishedBefore !== null
                ? { publishedBefore: ctx.publishedBefore }
                : {}),
              ...(ctx.releaseStatus && ctx.releaseStatus !== "all"
                ? { releaseStatus: ctx.releaseStatus }
                : {}),
              ...(ctx.award?.trim() ? { award: ctx.award.trim() } : {}),
              ...(normalizeHonorLevelFilter(ctx.honorLevel)
                ? { honorLevel: normalizeHonorLevelFilter(ctx.honorLevel) }
                : {}),
              ...(ctx.translatedOnly ? { translatedOnly: true } : {}),
              ...(ctx.originalLanguage?.trim()
                ? { originalLanguage: ctx.originalLanguage.trim() }
                : {}),
              ...(ctx.country?.trim() ? { country: ctx.country.trim() } : {}),
              ...(ctx.publisher?.trim() ? { publisher: ctx.publisher.trim() } : {}),
              ...(ctx.imprint?.trim() ? { imprint: ctx.imprint.trim() } : {}),
              ...(ctx.countryFamiliarity && ctx.countryFamiliarity !== "all"
                ? { countryFamiliarity: ctx.countryFamiliarity }
                : {}),
              ...(ctx.settingPlace?.trim()
                ? { settingPlace: ctx.settingPlace.trim() }
                : {}),
              ...(ctx.settingPeriod?.trim()
                ? { settingPeriod: ctx.settingPeriod.trim() }
                : {}),
              ...(normalizeMoods(ctx.moods ?? []).length > 0
                ? { moods: normalizeMoods(ctx.moods ?? []) }
                : {}),
              ...(normalizePaceFilter(ctx.pace)
                ? { pace: normalizePaceFilter(ctx.pace) }
                : {}),
              ...(ctx.moodStrictness &&
              (normalizeMoods(ctx.moods ?? []).length > 0 ||
                normalizePaceFilter(ctx.pace) !== "" ||
                normalizeBookLength(ctx.length) !== "")
                ? { moodStrictness: normalizeMoodStrictness(ctx.moodStrictness) }
                : {}),
              ...(ctx.sort && ctx.sort !== "score"
                ? { sort: ctx.sort }
                : {}),
            }
          : {}),
      },
      headers: ctx.headers,
      fallbackError,
      fetchFn: options.fetchFn,
      getController: () =>
        filteredMode ? filterAbortController : paginationAbortController,
      setController: (next) => {
        if (filteredMode) {
          filterAbortController = next;
        } else {
          paginationAbortController = next;
        }
      },
      setLoading: (loading) => {
        options.applyState({ discoverLoading: loading });
      },
      setError: (message) => {
        options.applyState({ discoverLoadError: message });
      },
      isCurrent: () => {
        const latestCtx = options.getContext();
        const latestSlices = options.getSlices();
        if (
          sessionEpoch !== expectedEpoch ||
          latestCtx.profileId !== expectedProfileId
        ) {
          return false;
        }
        if (filteredMode) {
          return (
            latestCtx.hasActiveFilter &&
            latestCtx.activeFilterKey === expectedFilterKey
          );
        }
        return (
          !latestCtx.hasActiveFilter &&
          runGeneration === expectedRunGen &&
          getActiveRunId(latestSlices, latestCtx) === expectedRunId
        );
      },
      onSuccess: (result) => {
        retryMode = "none";
        const latestCtx = options.getContext();
        const latestSlices = options.getSlices();
        const excludedIds = buildNonRecommendedExcludeIds(latestSlices);

        if (filteredMode) {
          const nonRecommendedIncomingCount = result.items.filter(
            (book) => book.status !== "recommended",
          ).length;
          const eligibleIncoming = result.items
            .map(clearNonRecommendedRunId)
            .filter(
              (book) =>
                book.status === "recommended" && !excludedIds.has(book.id),
            );
          const appended = appendPagedBooks({
            current: latestSlices.filteredDiscoverBooks,
            incoming: eligibleIncoming,
            offset,
          });
          const appliedNewer = applyDeltasAfterSeq(
            requestSeq,
            {
              serverBooks: latestSlices.workspaceBooks,
              serverShortlistBooks: latestSlices.workspaceShortlistBooks,
              serverDecisions: latestSlices.workspaceDecisions,
              digestReviewBooks: latestSlices.workspaceDigestBooks ?? [],
              additionalDiscoverBooks: latestSlices.additionalDiscoverBooks,
              additionalDecisionBooks: latestSlices.additionalDecisionBooks,
              filteredDiscoverBooks: appended.items,
              queriedDecisionBooks: latestSlices.queriedDecisionBooks,
              detachedBooks: latestSlices.detachedBooks,
            },
            {
              queriedDecisionApiStatus: latestSlices.queriedDecisionApiStatus,
              hasLoadedQueriedDecisions: latestSlices.hasLoadedQueriedDecisions,
              queriedDecisionMatcher: latestSlices.queriedDecisionMatcher,
              activeFilteredKey: expectedFilterKey,
              hasLoadedActiveFilter: true,
              activeFilterMatcher: latestSlices.activeFilterMatcher,
            },
          );
          filteredContinuationSeed ||= result.recommendationRunId;
          const finalFiltered = appliedNewer
            ? appliedNewer.filteredDiscoverBooks.filter(
                (book) => book.status === "recommended",
              )
            : appended.items;
          const newRecommendedAdded =
            appended.items.length - latestSlices.filteredDiscoverBooks.length;
          const triagedDuringLoad = appended.items.length - finalFiltered.length;
          const baseNextFilteredOffset = Math.max(
            countDistinctRecommended(finalFiltered),
            offset +
              newRecommendedAdded +
              nonRecommendedIncomingCount -
              triagedDuringLoad,
          );
          const stalledFilteredDuplicateOnlySlice =
            result.items.length > 0 &&
            newRecommendedAdded === 0 &&
            nonRecommendedIncomingCount === 0 &&
            baseNextFilteredOffset <= offset;
          const nextFilteredOffset = stalledFilteredDuplicateOnlySlice
            ? Math.max(
                countDistinctRecommended(finalFiltered),
                offset + result.items.length - triagedDuringLoad,
              )
            : baseNextFilteredOffset;
          options.applyState({
            ...(appliedNewer
              ? {
                  workspaceBooks: appliedNewer.serverBooks,
                  ...(latestSlices.workspaceShortlistBooks !== undefined
                    ? {
                        workspaceShortlistBooks:
                          appliedNewer.serverShortlistBooks,
                      }
                    : {}),
                  workspaceDecisions: appliedNewer.serverDecisions,
                  ...(Array.isArray(latestSlices.workspaceDigestBooks)
                    ? { workspaceDigestBooks: appliedNewer.digestReviewBooks }
                    : {}),
                  additionalDiscoverBooks: appliedNewer.additionalDiscoverBooks,
                  additionalDecisionBooks: appliedNewer.additionalDecisionBooks,
                  queriedDecisionBooks: appliedNewer.queriedDecisionBooks,
                  detachedBooks: appliedNewer.detachedBooks,
                  unfilteredDiscoverOffset: preserveNonRecommendedCursor(
                    latestSlices.unfilteredDiscoverOffset,
                    countDistinctRecommended(
                      latestSlices.workspaceBooks,
                      latestSlices.additionalDiscoverBooks,
                    ),
                    appliedNewer.unfilteredDiscoverOffset,
                  ),
                  unfilteredDecisionOffset: appliedNewer.unfilteredDecisionOffset,
                  ...(latestSlices.hasLoadedQueriedDecisions
                    ? { queriedDecisionOffset: appliedNewer.queriedDecisionOffset }
                    : {}),
                }
              : {}),
            filteredDiscoverBooks: finalFiltered,
            filteredDiscoverOffset: nextFilteredOffset,
            filteredDiscoverHasMore: result.items.length > 0 && result.hasMore,
            ...(isSemanticSearch && result.semanticSearch !== undefined
              ? { discoverSemanticSearch: result.semanticSearch }
              : {}),
            discoverRunRetryMode: "none",
            discoverVisibleCount:
              latestSlices.discoverVisibleBooksCount !== undefined
                ? Math.max(
                    pageSize,
                    latestSlices.discoverVisibleBooksCount + pageSize,
                  )
                : latestSlices.discoverVisibleCount + pageSize,
            ...(latestCtx.activeView === "discover"
              ? { recommendationsImmediate: true }
              : {}),
          });
          return;
        }

        const merged = mergeDiscoverPaginationSlice({
          existingBooks: latestSlices.workspaceBooks,
          additionalDiscoverBooks: latestSlices.additionalDiscoverBooks,
          incomingItems: result.items,
          hasMore: result.hasMore,
          responseRunId: result.recommendationRunId,
          activeRunId: expectedRunId,
          unfilteredDiscoverOffset: offset,
          discoverVisibleCount: latestSlices.discoverVisibleCount,
          priorFilteredCount: latestSlices.discoverViewCount,
          pageSize,
          visibleBooksCount: latestSlices.discoverVisibleBooksCount,
          excludedIds,
        });

        const appliedNewer = applyDeltasAfterSeq(
          requestSeq,
          {
            serverBooks: latestSlices.workspaceBooks,
            serverShortlistBooks: latestSlices.workspaceShortlistBooks,
            serverDecisions: latestSlices.workspaceDecisions,
            digestReviewBooks: latestSlices.workspaceDigestBooks ?? [],
            additionalDiscoverBooks: merged.additionalDiscoverBooks,
            additionalDecisionBooks: latestSlices.additionalDecisionBooks,
            filteredDiscoverBooks: latestSlices.filteredDiscoverBooks,
            queriedDecisionBooks: latestSlices.queriedDecisionBooks,
            detachedBooks: latestSlices.detachedBooks,
          },
          {
            activeFilteredKey: latestSlices.filteredDiscoverLoadedKey,
            hasLoadedActiveFilter: latestSlices.filteredDiscoverLoadedKey !== "",
            activeFilterMatcher: latestSlices.activeFilterMatcher,
            queriedDecisionApiStatus: latestSlices.queriedDecisionApiStatus,
            hasLoadedQueriedDecisions: latestSlices.hasLoadedQueriedDecisions,
            queriedDecisionMatcher: latestSlices.queriedDecisionMatcher,
          },
        );

        const priorNonRecommendedCursor = Math.max(
          0,
          latestSlices.unfilteredDiscoverOffset -
            countDistinctRecommended(
              latestSlices.workspaceBooks,
              latestSlices.additionalDiscoverBooks,
            ),
        );
        const incomingNonRecommendedCount = result.items.filter(
          (book) => book.status !== "recommended",
        ).length;
        const stallOffsetAdvance =
          result.items.length > 0 &&
          merged.additionalDiscoverBooks.length ===
            latestSlices.additionalDiscoverBooks.length &&
          incomingNonRecommendedCount === 0
            ? result.items.length
            : 0;
        const extraNonRecommendedCursor =
          priorNonRecommendedCursor +
          incomingNonRecommendedCount +
          stallOffsetAdvance;
        const reconciledUnfilteredOffset = appliedNewer
          ? appliedNewer.unfilteredDiscoverOffset + extraNonRecommendedCursor
          : merged.unfilteredDiscoverOffset;

        options.applyState({
          ...(merged.activeRunIdOverride !== undefined
            ? { activeRunIdOverride: merged.activeRunIdOverride }
            : {}),
          ...(merged.discoverSessionInitializedOverride !== undefined
            ? {
                discoverSessionInitializedOverride:
                  merged.discoverSessionInitializedOverride,
              }
            : {}),
          ...(appliedNewer
            ? {
                workspaceBooks: appliedNewer.serverBooks,
                ...(latestSlices.workspaceShortlistBooks !== undefined
                  ? {
                      workspaceShortlistBooks:
                        appliedNewer.serverShortlistBooks,
                    }
                  : {}),
                workspaceDecisions: appliedNewer.serverDecisions,
                ...(Array.isArray(latestSlices.workspaceDigestBooks)
                  ? { workspaceDigestBooks: appliedNewer.digestReviewBooks }
                  : {}),
                additionalDiscoverBooks: appliedNewer.additionalDiscoverBooks,
                additionalDecisionBooks: appliedNewer.additionalDecisionBooks,
                filteredDiscoverBooks: appliedNewer.filteredDiscoverBooks,
                queriedDecisionBooks: appliedNewer.queriedDecisionBooks,
                detachedBooks: appliedNewer.detachedBooks,
                unfilteredDiscoverOffset: reconciledUnfilteredOffset,
                unfilteredDecisionOffset: appliedNewer.unfilteredDecisionOffset,
                ...(latestSlices.filteredDiscoverLoadedKey !== ""
                  ? {
                      filteredDiscoverOffset: preserveNonRecommendedCursor(
                        latestSlices.filteredDiscoverOffset,
                        countDistinctRecommended(
                          latestSlices.filteredDiscoverBooks,
                        ),
                        appliedNewer.filteredDiscoverOffset,
                      ),
                    }
                  : {}),
                ...(latestSlices.hasLoadedQueriedDecisions
                  ? { queriedDecisionOffset: appliedNewer.queriedDecisionOffset }
                  : {}),
              }
            : {
                additionalDiscoverBooks: merged.additionalDiscoverBooks,
                unfilteredDiscoverOffset: merged.unfilteredDiscoverOffset,
              }),
          unfilteredDiscoverHasMore:
            result.items.length > 0 && merged.unfilteredDiscoverHasMore,
          discoverRunRetryMode: "none",
          discoverVisibleCount: merged.discoverVisibleCount,
          ...(latestCtx.activeView === "discover"
            ? { recommendationsImmediate: true }
            : {}),
        });
      },
      onError: () => {
        const nextRetryMode: DiscoverRunRetryMode = filteredMode
          ? "filtered-pagination"
          : "pagination";
        retryMode = nextRetryMode;
        options.applyState({
          discoverRunRetryMode: nextRetryMode,
        });
      },
    });
  }

  async function retry(): Promise<unknown> {
    const ctx = options.getContext();
    const slices = options.getSlices();
    if (retryMode === "refresh") {
      return startOrRefreshRun(true);
    }
    if (retryMode === "initial") {
      return startOrRefreshRun(false);
    }
    if (ctx.hasActiveFilter) {
      if (retryMode === "filtered") {
        return reloadFiltered();
      }
      if (
        retryMode === "filtered-pagination" ||
        retryMode === "pagination" ||
        (slices.filteredDiscoverLoadedKey === ctx.activeFilterKey &&
          slices.filteredDiscoverOffset > 0)
      ) {
        return loadMore();
      }
      return reloadFiltered();
    }
    if (!getActiveRunId(slices, ctx) && !isSessionInitialized(slices, ctx)) {
      return startOrRefreshRun(false);
    }
    return loadMore();
  }

  return {
    getEpoch: () => sessionEpoch,
    getInFlightFilterKey: () => inFlightFilterKey,
    recordCommittedDeltas,
    beginReload,
    notifyFreshServerRun,
    reapplyCommittedDeltasAfter,
    resetForProfile,
    abortFiltered,
    destroy,
    startOrRefreshRun,
    fetchInitialFiltered,
    reloadFiltered,
    loadMore,
    retry,
  };
}
