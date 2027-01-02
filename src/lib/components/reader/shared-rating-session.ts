import { tick } from "svelte";
import {
  clientFetchErrorMessage,
  payloadErrorMessage,
} from "#lib/client-errors.js";
import {
  createReadingHistoryDateController,
  formatDateConfirmation,
  formatDateRollbackError,
  formatLocalIsoDate,
  resolveBrowserTimeZone,
  type DateOverridePatch,
} from "#lib/reading-history-dates.js";
import {
  createReadingHistoryRatingController,
  formatRatingConfirmation,
  type ReadingHistoryCommittedPatch,
} from "#lib/reading-history-ratings.js";
import type { BookFormat } from "#lib/book-format.js";
import type { BookLoan } from "#lib/book-loans.js";
import type { CopyCondition, InventoryStatus } from "#lib/shelf-acquisition.js";
import { normalizeBookAwards, type BookAward } from "#lib/book-awards.js";
import {
  normalizeBookCompanionLinks,
  type BookCompanionLink,
} from "#lib/book-companion-links.js";
import {
  normalizeBookComponents,
  type BookComponent,
} from "#lib/book-components.js";
import type { BookCopy } from "#lib/book-copies.js";
import { normalizeMoods, normalizePace, type BookMood, type BookPace } from "#lib/mood-pace.js";
import {
  areReviewDimensionsEqual,
  normalizeReviewDimensions,
  type ReviewDimensions,
} from "#lib/review-dimensions.js";
import type { ReadingHistoryItem } from "./types.js";

export type CommittedReadingHistoryPatch = Partial<
  Pick<
    ReadingHistoryItem,
    "rating" | "read_at" | "review" | "source" | "completions"
  >
>;

function extractCommittedReadingHistoryPatch(
  item: Partial<ReadingHistoryItem> | undefined,
  origin: "rating" | "date" | "review",
): CommittedReadingHistoryPatch {
  if (!item) return {};
  const patch: CommittedReadingHistoryPatch = {};
  const canReconcileMultiCompletion =
    origin === "date" &&
    Array.isArray(item.completions) &&
    item.completions.length > 1;
  if ((origin === "rating" || canReconcileMultiCompletion) && "rating" in item) {
    patch.rating = item.rating ?? null;
  }
  if (origin === "date" && "read_at" in item) {
    patch.read_at = item.read_at ?? null;
  }
  if (
    (origin === "review" || canReconcileMultiCompletion) &&
    typeof item.review === "string"
  ) {
    patch.review = item.review;
  }
  if (typeof item.source === "string" && item.source) {
    patch.source = item.source;
  }
  if (Array.isArray(item.completions)) {
    patch.completions = item.completions;
  }
  return patch;
}

function hasCommittedPatchFields(patch: CommittedReadingHistoryPatch): boolean {
  return (
    "rating" in patch ||
    "read_at" in patch ||
    "review" in patch ||
    "source" in patch ||
    "completions" in patch
  );
}

export type CachedReadingHistoryEntry = {
  items: ReadingHistoryItem[];
  state: "idle" | "loading" | "ready" | "error";
  error: string;
  needsScoreRefresh: boolean;
  appliedScoreRefreshVersion: number;
  isPanelMounted: boolean;
};

type CachedItemsListener = (items: ReadingHistoryItem[]) => void;

const readingHistoryCache = new WeakMap<object, CachedReadingHistoryEntry>();
const cacheItemListeners = new WeakMap<object, Set<CachedItemsListener>>();

export function getOrCreateReadingHistoryCacheEntry(
  cacheKey: object,
): CachedReadingHistoryEntry {
  let entry = readingHistoryCache.get(cacheKey);
  if (!entry) {
    entry = {
      items: [],
      state: "idle",
      error: "",
      needsScoreRefresh: false,
      appliedScoreRefreshVersion: 0,
      isPanelMounted: false,
    };
    readingHistoryCache.set(cacheKey, entry);
  }
  return entry;
}

export function notifyCachedReadingHistoryItems(cacheKey: object) {
  const entry = readingHistoryCache.get(cacheKey);
  const listeners = cacheItemListeners.get(cacheKey);
  if (!entry || !listeners) return;
  for (const listener of listeners) {
    listener(entry.items);
  }
}

export function subscribeCachedReadingHistoryItems(
  cacheKey: object,
  listener: CachedItemsListener,
): () => void {
  const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
  let listeners = cacheItemListeners.get(cacheKey);
  if (!listeners) {
    listeners = new Set();
    cacheItemListeners.set(cacheKey, listeners);
  }
  listeners.add(listener);
  listener(entry.items);
  return () => {
    listeners?.delete(listener);
  };
}

export function markCachedReadingHistoryRating(
  cacheKey: object,
  id: number,
  rating: number | null,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id === id && item.rating !== rating) {
      if (!nextItems) {
        nextItems = entry.items.slice();
      }
      nextItems[i] = { ...item, rating };
    }
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryItem(
  cacheKey: object,
  id: number,
  patch: Partial<ReadingHistoryItem>,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id === id) {
      if (!nextItems) {
        nextItems = entry.items.slice();
      }
      nextItems[i] = { ...item, ...patch };
    }
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function transformCachedReadingHistoryTags(
  cacheKey: object,
  transform: (tags: string[]) => string[],
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    const current = Array.isArray(item.tags) ? item.tags : [];
    const updated = transform(current);
    const changed =
      updated.length !== current.length ||
      updated.some((tag, index) => tag !== current[index]);
    if (changed) {
      if (!nextItems) {
        nextItems = entry.items.slice();
      }
      nextItems[i] = { ...item, tags: updated };
    }
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistorySource(
  cacheKey: object,
  id: number,
  source: string,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || !source || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id === id && item.source !== source) {
      if (!nextItems) {
        nextItems = entry.items.slice();
      }
      nextItems[i] = { ...item, source };
    }
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryDate(
  cacheKey: object,
  id: number,
  patch: DateOverridePatch,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const nextSource = patch.source !== undefined ? patch.source : item.source;
    if (item.read_at === patch.read_at && item.source === nextSource) continue;
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      read_at: patch.read_at,
      ...(patch.source !== undefined ? { source: patch.source } : {}),
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export type ReviewOverridePatch = {
  review: string;
  source?: string;
};

export function markCachedReadingHistoryReview(
  cacheKey: object,
  id: number,
  patch: ReviewOverridePatch,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const currentReview = item.review ?? "";
    const nextSource = patch.source !== undefined ? patch.source : item.source;
    if (currentReview === patch.review && item.source === nextSource) continue;
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      review: patch.review,
      ...(patch.source !== undefined ? { source: patch.source } : {}),
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export type ExclusionOverridePatch = {
  exclude_from_recommendations: boolean;
  source?: string;
};

export function markCachedReadingHistoryExclusion(
  cacheKey: object,
  id: number,
  patch: ExclusionOverridePatch,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const currentExcluded = Boolean(item.exclude_from_recommendations);
    const nextSource = patch.source !== undefined ? patch.source : item.source;
    if (
      currentExcluded === patch.exclude_from_recommendations &&
      item.source === nextSource
    ) {
      continue;
    }
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      exclude_from_recommendations: patch.exclude_from_recommendations,
      ...(patch.source !== undefined ? { source: patch.source } : {}),
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export type FavoriteOverridePatch = {
  is_favorite: boolean;
  source?: string;
};

export function markCachedReadingHistoryFavorite(
  cacheKey: object,
  id: number,
  patch: FavoriteOverridePatch,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const currentFavorite = Boolean(item.is_favorite);
    const nextSource = patch.source !== undefined ? patch.source : item.source;
    if (currentFavorite === patch.is_favorite && item.source === nextSource) {
      continue;
    }
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      is_favorite: patch.is_favorite,
      ...(patch.source !== undefined ? { source: patch.source } : {}),
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryTags(
  cacheKey: object,
  id: number,
  tags: string[],
  source?: string,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const currentTags = item.tags ?? [];
    const nextSource = source !== undefined ? source : item.source;
    const tagsEqual =
      currentTags.length === tags.length &&
      currentTags.every((tag, idx) => tag === tags[idx]);
    if (tagsEqual && item.source === nextSource) continue;
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      tags: [...tags],
      ...(source !== undefined ? { source } : {}),
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryMetadata(
  cacheKey: object,
  id: number,
  patch: {
    owned?: boolean;
    book_format?: BookFormat | null;
    isbn?: string | null;
    narrator?: string | null;
    translator?: string | null;
    original_language?: string | null;
    country?: string | null;
    publisher?: string | null;
    imprint?: string | null;
    audio_minutes?: number | null;
    shelf_location?: string | null;
    acquisition_source?: string | null;
    acquired_at?: string | null;
    purchase_price?: string | null;
    copy_condition?: CopyCondition | null;
    inventory_status?: InventoryStatus | null;
    last_verified_at?: string | null;
    recommended_by?: string | null;
    moods?: BookMood[];
    pace?: BookPace | null;
    review_dimensions?: ReviewDimensions;
    active_loan?: BookLoan | null;
    awards?: BookAward[];
    copies?: BookCopy[];
    copy_count?: number;
    components?: BookComponent[];
    companion_links?: BookCompanionLink[];
    content_warnings?: string | null;
    cover_url?: string | null;
  },
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    if (item.id !== id) continue;
    const nextOwned =
      patch.owned !== undefined ? Boolean(patch.owned) : Boolean(item.owned);
    const nextFormat =
      patch.book_format !== undefined
        ? patch.book_format
        : (item.book_format ?? null);
    const nextIsbn =
      patch.isbn !== undefined ? patch.isbn : (item.isbn ?? null);
    const nextNarrator =
      patch.narrator !== undefined ? patch.narrator : (item.narrator ?? null);
    const nextTranslator =
      patch.translator !== undefined
        ? patch.translator
        : (item.translator ?? null);
    const nextOriginalLanguage =
      patch.original_language !== undefined
        ? patch.original_language
        : (item.original_language ?? null);
    const nextCountry =
      patch.country !== undefined ? patch.country : (item.country ?? null);
    const nextPublisher =
      patch.publisher !== undefined
        ? patch.publisher
        : (item.publisher ?? null);
    const nextImprint =
      patch.imprint !== undefined ? patch.imprint : (item.imprint ?? null);
    const nextAudioMinutes =
      patch.audio_minutes !== undefined
        ? patch.audio_minutes
        : (item.audio_minutes ?? null);
    const nextShelfLocation =
      patch.shelf_location !== undefined
        ? patch.shelf_location
        : (item.shelf_location ?? null);
    const nextAcquisitionSource =
      patch.acquisition_source !== undefined
        ? patch.acquisition_source
        : (item.acquisition_source ?? null);
    const nextAcquiredAt =
      patch.acquired_at !== undefined
        ? patch.acquired_at
        : (item.acquired_at ?? null);
    const nextPurchasePrice =
      patch.purchase_price !== undefined
        ? patch.purchase_price
        : (item.purchase_price ?? null);
    const nextCopyCondition =
      patch.copy_condition !== undefined
        ? patch.copy_condition
        : (item.copy_condition ?? null);
    const nextInventoryStatus =
      patch.inventory_status !== undefined
        ? patch.inventory_status
        : (item.inventory_status ?? null);
    const nextLastVerifiedAt =
      patch.last_verified_at !== undefined
        ? patch.last_verified_at
        : (item.last_verified_at ?? null);
    const nextRecommendedBy =
      patch.recommended_by !== undefined
        ? patch.recommended_by
        : (item.recommended_by ?? null);
    const existingMoods = normalizeMoods(item.moods);
    const nextMoods =
      patch.moods !== undefined ? normalizeMoods(patch.moods) : existingMoods;
    const existingPace = normalizePace(item.pace);
    const nextPace =
      patch.pace !== undefined ? normalizePace(patch.pace) : existingPace;
    const existingReviewDimensions = normalizeReviewDimensions(
      item.review_dimensions,
    );
    const nextReviewDimensions =
      patch.review_dimensions !== undefined
        ? normalizeReviewDimensions(patch.review_dimensions)
        : existingReviewDimensions;
    const reviewDimensionsUnchanged = areReviewDimensionsEqual(
      existingReviewDimensions,
      nextReviewDimensions,
    );
    const moodsUnchanged =
      existingMoods.length === nextMoods.length &&
      existingMoods.every((mood, index) => mood === nextMoods[index]);
    const nextActiveLoan =
      patch.active_loan !== undefined
        ? patch.active_loan
        : (item.active_loan ?? null);
    const existingAwards = normalizeBookAwards(item.awards);
    const nextAwards =
      patch.awards !== undefined
        ? normalizeBookAwards(patch.awards)
        : existingAwards;
    const awardsUnchanged =
      existingAwards.length === nextAwards.length &&
      existingAwards.every(
        (award, index) =>
          award.id === nextAwards[index]?.id &&
          award.award_name === nextAwards[index]?.award_name &&
          award.award_year === nextAwards[index]?.award_year &&
          award.honor_level === nextAwards[index]?.honor_level &&
          award.category === nextAwards[index]?.category,
      );
    const nextContentWarnings =
      patch.content_warnings !== undefined
        ? patch.content_warnings
        : (item.content_warnings ?? null);
    const nextCoverUrl =
      patch.cover_url !== undefined
        ? patch.cover_url
        : (item.cover_url ?? null);
    const nextCopies =
      patch.copies !== undefined ? patch.copies : (item.copies ?? []);
    const nextCopyCount =
      patch.copy_count !== undefined
        ? patch.copy_count
        : patch.copies !== undefined
          ? patch.copies.length
          : (item.copy_count ?? nextCopies.length);
    const copiesUnchanged =
      patch.copies === undefined && patch.copy_count === undefined;
    const nextComponents =
      patch.components !== undefined
        ? normalizeBookComponents(patch.components)
        : normalizeBookComponents(item.components);
    const componentsUnchanged = patch.components === undefined;
    const nextCompanionLinks =
      patch.companion_links !== undefined
        ? normalizeBookCompanionLinks(patch.companion_links)
        : normalizeBookCompanionLinks(item.companion_links);
    const companionLinksUnchanged = patch.companion_links === undefined;
    if (
      Boolean(item.owned) === nextOwned &&
      (item.book_format ?? null) === nextFormat &&
      (item.isbn ?? null) === nextIsbn &&
      (item.narrator ?? null) === nextNarrator &&
      (item.translator ?? null) === nextTranslator &&
      (item.original_language ?? null) === nextOriginalLanguage &&
      (item.country ?? null) === nextCountry &&
      (item.publisher ?? null) === nextPublisher &&
      (item.imprint ?? null) === nextImprint &&
      (item.audio_minutes ?? null) === nextAudioMinutes &&
      (item.shelf_location ?? null) === nextShelfLocation &&
      (item.acquisition_source ?? null) === nextAcquisitionSource &&
      (item.acquired_at ?? null) === nextAcquiredAt &&
      (item.purchase_price ?? null) === nextPurchasePrice &&
      (item.copy_condition ?? null) === nextCopyCondition &&
      (item.inventory_status ?? null) === nextInventoryStatus &&
      (item.last_verified_at ?? null) === nextLastVerifiedAt &&
      (item.recommended_by ?? null) === nextRecommendedBy &&
      moodsUnchanged &&
      existingPace === nextPace &&
      reviewDimensionsUnchanged &&
      (item.active_loan ?? null) === nextActiveLoan &&
      awardsUnchanged &&
      copiesUnchanged &&
      componentsUnchanged &&
      companionLinksUnchanged &&
      (item.content_warnings ?? null) === nextContentWarnings &&
      (item.cover_url ?? null) === nextCoverUrl
    ) {
      continue;
    }
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      owned: nextOwned,
      book_format: nextFormat,
      isbn: nextIsbn,
      narrator: nextNarrator,
      translator: nextTranslator,
      original_language: nextOriginalLanguage,
      country: nextCountry,
      publisher: nextPublisher,
      imprint: nextImprint,
      audio_minutes: nextAudioMinutes,
      shelf_location: nextShelfLocation,
      acquisition_source: nextAcquisitionSource,
      acquired_at: nextAcquiredAt,
      purchase_price: nextPurchasePrice,
      copy_condition: nextCopyCondition,
      inventory_status: nextInventoryStatus,
      last_verified_at: nextLastVerifiedAt,
      recommended_by: nextRecommendedBy,
      moods: nextMoods,
      pace: nextPace,
      review_dimensions: nextReviewDimensions,
      active_loan: nextActiveLoan,
      awards: nextAwards,
      copies: nextCopies,
      copy_count: nextCopyCount,
      components: nextComponents,
      companion_links: nextCompanionLinks,
      content_warnings: nextContentWarnings,
      cover_url: nextCoverUrl,
    };
  }
  if (!nextItems) return;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
}

export type BulkReadingHistoryCachePatch = {
  id: number;
  tags?: string[];
  exclude_from_recommendations?: boolean;
  is_favorite?: boolean;
  original_language?: string | null;
  country?: string | null;
  shelf_location?: string | null;
  source?: string;
};

export function patchCachedReadingHistoryBulk(
  cacheKey: object,
  patches: readonly BulkReadingHistoryCachePatch[],
): boolean {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0 || patches.length === 0) return false;
  const patchById = new Map<number, BulkReadingHistoryCachePatch>();
  for (const patch of patches) {
    patchById.set(patch.id, patch);
  }
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    const patch = patchById.get(item.id);
    if (!patch) continue;
    const currentTags = item.tags ?? [];
    const nextTags = patch.tags !== undefined ? patch.tags : currentTags;
    const tagsEqual =
      patch.tags === undefined ||
      (currentTags.length === nextTags.length &&
        currentTags.every((tag, idx) => tag === nextTags[idx]));
    const currentExcluded = Boolean(item.exclude_from_recommendations);
    const nextExcluded =
      patch.exclude_from_recommendations !== undefined
        ? patch.exclude_from_recommendations
        : currentExcluded;
    const currentFavorite = Boolean(item.is_favorite);
    const nextFavorite =
      patch.is_favorite !== undefined ? patch.is_favorite : currentFavorite;
    const currentOriginalLanguage = item.original_language ?? null;
    const nextOriginalLanguage =
      patch.original_language !== undefined
        ? patch.original_language
        : currentOriginalLanguage;
    const currentCountry = item.country ?? null;
    const nextCountry =
      patch.country !== undefined ? patch.country : currentCountry;
    const currentShelfLocation = item.shelf_location ?? null;
    const nextShelfLocation =
      patch.shelf_location !== undefined
        ? patch.shelf_location
        : currentShelfLocation;
    const nextSource = patch.source !== undefined ? patch.source : item.source;
    if (
      tagsEqual &&
      currentExcluded === nextExcluded &&
      currentFavorite === nextFavorite &&
      currentOriginalLanguage === nextOriginalLanguage &&
      currentCountry === nextCountry &&
      currentShelfLocation === nextShelfLocation &&
      item.source === nextSource
    ) {
      continue;
    }
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      ...(patch.tags !== undefined ? { tags: [...patch.tags] } : {}),
      ...(patch.exclude_from_recommendations !== undefined
        ? { exclude_from_recommendations: patch.exclude_from_recommendations }
        : {}),
      ...(patch.is_favorite !== undefined
        ? { is_favorite: patch.is_favorite }
        : {}),
      ...(patch.original_language !== undefined
        ? { original_language: patch.original_language }
        : {}),
      ...(patch.country !== undefined ? { country: patch.country } : {}),
      ...(patch.shelf_location !== undefined
        ? { shelf_location: patch.shelf_location }
        : {}),
      ...(patch.source !== undefined ? { source: patch.source } : {}),
    };
  }
  if (!nextItems) return false;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
  return true;
}

export function renameCachedReadingHistoryShelfLocation(
  cacheKey: object,
  rewrite: (current: string | null | undefined) => string | null | undefined,
): boolean {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return false;
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    const currentShelf = item.shelf_location ?? null;
    const nextShelf = rewrite(currentShelf) ?? null;
    const shelfChanged = nextShelf !== currentShelf;
    let nextCopies: NonNullable<ReadingHistoryItem["copies"]> | null = null;
    if (Array.isArray(item.copies) && item.copies.length > 0) {
      for (let j = 0; j < item.copies.length; j += 1) {
        const copy = item.copies[j];
        const currentCopyShelf = copy.shelf_location ?? null;
        const nextCopyShelf = rewrite(currentCopyShelf) ?? null;
        if (nextCopyShelf === currentCopyShelf) continue;
        if (!nextCopies) {
          nextCopies = item.copies.slice();
        }
        nextCopies[j] = {
          ...copy,
          shelf_location: nextCopyShelf,
        };
      }
    }
    if (!shelfChanged && !nextCopies) continue;
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      ...(shelfChanged ? { shelf_location: nextShelf } : {}),
      ...(nextCopies ? { copies: nextCopies } : {}),
    };
  }
  if (!nextItems) return false;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
  return true;
}

export function applyShelfAuditToCachedReadingHistory(
  cacheKey: object,
  updatedReads: ReadonlyArray<{
    id: number;
    shelf_location: string | null;
    inventory_status: ReadingHistoryItem["inventory_status"];
    last_verified_at: string | null;
    copies: ReadingHistoryItem["copies"];
    copy_count?: number;
  }>,
): boolean {
  if (updatedReads.length === 0) return false;
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.items.length === 0) return false;
  const byId = new Map(updatedReads.map((item) => [item.id, item]));
  let nextItems: ReadingHistoryItem[] | null = null;
  for (let i = 0; i < entry.items.length; i += 1) {
    const item = entry.items[i];
    const patch = byId.get(item.id);
    if (!patch) continue;
    if (!nextItems) {
      nextItems = entry.items.slice();
    }
    nextItems[i] = {
      ...item,
      shelf_location: patch.shelf_location,
      inventory_status: patch.inventory_status,
      last_verified_at: patch.last_verified_at,
      copies: patch.copies,
      copy_count: patch.copy_count ?? patch.copies?.length ?? item.copy_count,
    };
  }
  if (!nextItems) return false;
  entry.items = nextItems;
  notifyCachedReadingHistoryItems(cacheKey);
  return true;
}

export function markCachedReadingHistoryScoreRefreshNeeded(cacheKey: object) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.state !== "ready" || entry.isPanelMounted) return;
  entry.needsScoreRefresh = true;
}

export function removeCachedReadingHistoryItem(cacheKey: object, id: number) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry) return;
  const beforeLen = entry.items.length;
  entry.items = entry.items.filter((item) => item.id !== id);
  if (entry.items.length === beforeLen) return;
  if (entry.state === "ready" && !entry.isPanelMounted) {
    entry.needsScoreRefresh = true;
  }
  notifyCachedReadingHistoryItems(cacheKey);
}

type RatingListener = (state: {
  overrides: Record<number, number | null>;
  pendingIds: Set<number>;
}) => void;

type ItemRatingListener = (id: number, rating: number | null) => void;
type ItemSourceListener = (id: number, source: string) => void;
type ItemCommittedListener = (
  id: number,
  patch: CommittedReadingHistoryPatch,
) => void;
type ItemRemovedListener = (id: number) => void;
type ScoreRefreshListener = () => void;

type SharedRatingSession = {
  controller: ReturnType<typeof createReadingHistoryRatingController>;
  getOverrides: () => Record<number, number | null>;
  getPendingIds: () => Set<number>;
  reconcileHistoryIfChanged: (nextHistory: unknown) => void;
  notifyItemRemoved: (id: number) => void;
  setHandlers: (handlers: {
    getProfileHeaders: () => Record<string, string>;
    getCacheKey?: () => object;
    announceSuccess: (message: string) => void;
    announceError: (message: string) => void;
    onItemRated?: (id: number, rating: number | null) => void;
    beginScoreMutation?: (actionKey: string) => {
      seq: number;
      finish: () => void;
    };
    onScoreJobQueued?: (
      actionKey: string,
      payload: unknown,
      trackedSeq?: number,
    ) => void;
  }) => void;
  subscribeState: (listener: RatingListener) => () => void;
  subscribeItemRating: (listener: ItemRatingListener) => () => void;
  subscribeItemSource: (listener: ItemSourceListener) => () => void;
  subscribeItemCommitted: (listener: ItemCommittedListener) => () => void;
  subscribeItemRemoved: (listener: ItemRemovedListener) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
};

type RatingSessionHandlers = Parameters<SharedRatingSession["setHandlers"]>[0];
type SharedSessionBaseHandlers = Omit<RatingSessionHandlers, "onItemRated">;
type DateSessionHandlers = SharedSessionBaseHandlers & {
  getBrowserTimeZone: () => string;
  refreshLocalToday: () => string;
  onItemDateChanged?: (id: number, patch: DateOverridePatch) => void;
};

type ReadingHistoryMutationPayload<TItem> = {
  item?: TItem;
  job_id?: string | null;
  message?: string;
  detail?: string;
};

function createListenerSet<TArgs extends unknown[]>() {
  const listeners = new Set<(...args: TArgs) => void>();
  return {
    subscribe: (listener: (...args: TArgs) => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    emit: (...args: TArgs) => {
      for (const listener of listeners) {
        listener(...args);
      }
    },
  };
}

function createSharedSessionCore<
  TOverride,
  THandlers extends SharedSessionBaseHandlers,
>(
  actionKey: string,
  defaultHandlers: THandlers,
  skipInitialHistoryReconcile = false,
) {
  let overrides: Record<number, TOverride> = {};
  let pendingIds = new Set<number>();
  let hasInitializedHistoryRef = !skipInitialHistoryReconcile;
  let previousHistoryRef: unknown = null;
  const activeCacheKeys = new Map<number, object>();
  let handlers = defaultHandlers;

  const stateListeners = new Set<
    (state: { overrides: Record<number, TOverride>; pendingIds: Set<number> }) => void
  >();
  const scoreRefreshListeners = createListenerSet<[]>();

  const emitState = () => {
    for (const listener of stateListeners) {
      listener({ overrides, pendingIds });
    }
  };

  const resolveCacheKey = (id: number): object | undefined =>
    activeCacheKeys.get(id) ?? handlers.getCacheKey?.();

  return {
    getHandlers: () => handlers,
    resolveCacheKey,
    onStateChange: (nextState: {
      overrides: Record<number, TOverride>;
      pendingIds: Set<number>;
    }) => {
      overrides = nextState.overrides;
      pendingIds = nextState.pendingIds;
      for (const id of pendingIds) {
        if (!activeCacheKeys.has(id)) {
          const cacheKey = handlers.getCacheKey?.();
          if (cacheKey) activeCacheKeys.set(id, cacheKey);
        }
      }
      for (const id of [...activeCacheKeys.keys()]) {
        if (!pendingIds.has(id)) {
          activeCacheKeys.delete(id);
        }
      }
      emitState();
    },
    evictOverride: (id: number) => {
      if (id in overrides) {
        const nextOverrides = { ...overrides };
        delete nextOverrides[id];
        overrides = nextOverrides;
        emitState();
      }
    },
    putHistoryItem: async <TItem>(
      id: number,
      buildBody: () => Record<string, unknown>,
      saveErrorMessage: string,
    ): Promise<ReadingHistoryMutationPayload<TItem>> => {
      const mutationFence = handlers.beginScoreMutation?.(actionKey);
      try {
        const body = buildBody();
        const response = await fetch(`/api/reading-history/${id}`, {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...handlers.getProfileHeaders(),
          },
          body: JSON.stringify(body),
        });
        const payload = (await response
          .json()
          .catch(() => ({}))) as ReadingHistoryMutationPayload<TItem>;
        if (!response.ok) {
          throw new Error(payloadErrorMessage(payload, saveErrorMessage));
        }
        handlers.onScoreJobQueued?.(actionKey, payload, mutationFence?.seq);
        return payload;
      } finally {
        mutationFence?.finish();
      }
    },
    completeMutation: (
      id: number,
      confirmationMessage: string,
      hooks?: {
        beforeScoreRefreshMark?: (cacheKey: object | undefined) => void;
        beforeAnnounce?: () => void;
      },
    ) => {
      const cacheKey = resolveCacheKey(id);
      hooks?.beforeScoreRefreshMark?.(cacheKey);
      if (cacheKey) markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
      hooks?.beforeAnnounce?.();
      handlers.announceSuccess(confirmationMessage);
      scoreRefreshListeners.emit();
    },
    handleRollbackError: (
      id: number,
      serverMutatedBeforeFailure: boolean,
      error: unknown,
      fallbackErrorMessage: string,
      onServerMutated?: (cacheKey: object | undefined) => void,
      formatError?: (error: unknown) => string,
    ) => {
      if (serverMutatedBeforeFailure) {
        const cacheKey = resolveCacheKey(id);
        onServerMutated?.(cacheKey);
        if (cacheKey) markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
        scoreRefreshListeners.emit();
      }
      handlers.announceError(
        formatError?.(error) ??
          (error instanceof Error ? error.message : fallbackErrorMessage),
      );
    },
    buildSession: <
      TController extends { reconcileServerHistory: () => void },
      TExtensions extends Record<string, unknown>,
    >(
      controller: TController,
      extensions: TExtensions,
    ) => ({
      controller,
      getOverrides: () => overrides,
      getPendingIds: () => pendingIds,
      reconcileHistoryIfChanged: (nextHistory: unknown) => {
        if (!hasInitializedHistoryRef) {
          hasInitializedHistoryRef = true;
          previousHistoryRef = nextHistory;
          return;
        }
        if (previousHistoryRef === nextHistory) return;
        previousHistoryRef = nextHistory;
        controller.reconcileServerHistory();
      },
      setHandlers: (nextHandlers: THandlers) => {
        handlers = nextHandlers;
      },
      subscribeState: (
        listener: (state: {
          overrides: Record<number, TOverride>;
          pendingIds: Set<number>;
        }) => void,
      ) => {
        stateListeners.add(listener);
        listener({ overrides, pendingIds });
        return () => {
          stateListeners.delete(listener);
        };
      },
      subscribeScoreRefresh: scoreRefreshListeners.subscribe,
      ...extensions,
    }),
  };
}

function createSharedHistorySession<TOverride>() {
  return <THandlers extends SharedSessionBaseHandlers, TSession>(
    actionKey: string,
    createDefaultHandlers: () => THandlers,
    setup: (
      core: ReturnType<typeof createSharedSessionCore<TOverride, THandlers>>,
    ) => TSession,
    skipInitialHistoryReconcile = false,
  ): ((sessionKey: object) => TSession) => {
    const sessions = new WeakMap<object, TSession>();
    return (sessionKey: object) => {
      let session = sessions.get(sessionKey);
      if (!session) {
        session = setup(
          createSharedSessionCore<TOverride, THandlers>(
            actionKey,
            createDefaultHandlers(),
            skipInitialHistoryReconcile,
          ),
        );
        sessions.set(sessionKey, session);
      }
      return session;
    };
  };
}

const ratingSessionErrorFallback =
  "Rating could not be saved. Your change was reverted.";

const resolveSharedRatingSession = createSharedHistorySession<number | null>()(
  "history-rating",
  (): RatingSessionHandlers => ({
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  }),
  (core): SharedRatingSession => {
    const itemListeners =
      createListenerSet<[id: number, rating: number | null]>();
    const sourceListeners = createListenerSet<[id: number, source: string]>();
    const itemCommittedListeners =
      createListenerSet<[id: number, patch: CommittedReadingHistoryPatch]>();
    const itemRemovedListeners = createListenerSet<[id: number]>();

    const syncCommittedItem = (
      cacheKey: object | undefined,
      id: number,
      source: string | undefined,
      committedPatch: ReadingHistoryCommittedPatch | undefined,
    ) => {
      const patch: CommittedReadingHistoryPatch = {
        ...((committedPatch as CommittedReadingHistoryPatch | undefined) ?? {}),
        ...(source ? { source } : {}),
      };
      if (hasCommittedPatchFields(patch)) {
        if (cacheKey) markCachedReadingHistoryItem(cacheKey, id, patch);
        itemCommittedListeners.emit(id, patch);
      }
      if (source) {
        sourceListeners.emit(id, source);
      }
    };

    const controller = createReadingHistoryRatingController({
      saveRating: async (id, nextRating) => {
        const payload = await core.putHistoryItem<Partial<ReadingHistoryItem>>(
          id,
          () => ({ rating: nextRating }),
          ratingSessionErrorFallback,
        );
        const committedPatch = extractCommittedReadingHistoryPatch(
          payload.item,
          "rating",
        );
        const savedRating =
          "rating" in committedPatch
            ? (committedPatch.rating ?? null)
            : nextRating;
        committedPatch.rating = savedRating;
        return {
          rating: savedRating,
          ...(committedPatch.source ? { source: committedPatch.source } : {}),
          committedPatch,
          job_id: payload.job_id ?? null,
        };
      },
      onStateChange: core.onStateChange,
      onItemRatingChange: (id, rating) => {
        const cacheKey = core.resolveCacheKey(id);
        if (cacheKey) markCachedReadingHistoryRating(cacheKey, id, rating);
        core.getHandlers().onItemRated?.(id, rating);
        itemListeners.emit(id, rating);
      },
      onCommittedSuccess: ({ id, title, rating, source, committedPatch }) => {
        core.completeMutation(id, formatRatingConfirmation(title, rating), {
          beforeScoreRefreshMark: (cacheKey) =>
            syncCommittedItem(cacheKey, id, source, committedPatch),
        });
      },
      onRollbackError: ({
        id,
        serverMutatedBeforeFailure,
        committedSource,
        committedPatch,
        error,
      }) => {
        core.handleRollbackError(
          id,
          serverMutatedBeforeFailure,
          error,
          ratingSessionErrorFallback,
          (cacheKey) =>
            syncCommittedItem(cacheKey, id, committedSource, committedPatch),
        );
      },
      afterDomUpdate: () => tick(),
    });

    return core.buildSession(controller, {
      notifyItemRemoved: (id: number) => {
        core.evictOverride(id);
        itemRemovedListeners.emit(id);
      },
      subscribeItemRating: itemListeners.subscribe,
      subscribeItemSource: sourceListeners.subscribe,
      subscribeItemCommitted: itemCommittedListeners.subscribe,
      subscribeItemRemoved: itemRemovedListeners.subscribe,
    });
  },
);

export function getSharedRatingSession(sessionKey: object): SharedRatingSession {
  return resolveSharedRatingSession(sessionKey);
}

type DateCommittedResult = {
  id: number;
  title: string;
  read_at: string | null;
  source?: string;
  committedPatch?: ReadingHistoryCommittedPatch;
};

const resolveSharedDateSession = createSharedHistorySession<DateOverridePatch>()(
  "history-date",
  (): DateSessionHandlers => ({
    getProfileHeaders: () => ({} as Record<string, string>),
    getBrowserTimeZone: () => resolveBrowserTimeZone(),
    refreshLocalToday: () => formatLocalIsoDate(),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  }),
  (core) => {
    const itemListeners =
      createListenerSet<[id: number, patch: DateOverridePatch]>();
    const itemCommittedListeners =
      createListenerSet<[id: number, patch: CommittedReadingHistoryPatch]>();
    const committedListeners =
      createListenerSet<[result: DateCommittedResult]>();

    const syncCommittedItem = (
      cacheKey: object | undefined,
      id: number,
      source: string | undefined,
      committedPatch: ReadingHistoryCommittedPatch | undefined,
    ) => {
      const patch: CommittedReadingHistoryPatch = {
        ...((committedPatch as CommittedReadingHistoryPatch | undefined) ?? {}),
        ...(source ? { source } : {}),
      };
      if (hasCommittedPatchFields(patch)) {
        if (cacheKey) markCachedReadingHistoryItem(cacheKey, id, patch);
        itemCommittedListeners.emit(id, patch);
      }
    };

    const controller = createReadingHistoryDateController({
      saveDate: async (id, nextReadAt) => {
        const payload = await core.putHistoryItem<
          Partial<ReadingHistoryItem> & { id: number }
        >(
          id,
          () => {
            const handlers = core.getHandlers();
            handlers.refreshLocalToday();
            const tz =
              handlers.getBrowserTimeZone() || resolveBrowserTimeZone();
            return { read_at: nextReadAt, ...(tz ? { timezone: tz } : {}) };
          },
          "Completion date could not be saved.",
        );
        const committed = payload.item;
        const committedPatch = extractCommittedReadingHistoryPatch(
          committed,
          "date",
        );
        const savedReadAt =
          "read_at" in committedPatch
            ? (committedPatch.read_at ?? null)
            : nextReadAt;
        committedPatch.read_at = savedReadAt;
        return {
          read_at: savedReadAt,
          ...(committedPatch.source ? { source: committedPatch.source } : {}),
          committedPatch,
        };
      },
      onStateChange: core.onStateChange,
      onItemDateChange: (id, patch) => {
        const cacheKey = core.resolveCacheKey(id);
        if (cacheKey) markCachedReadingHistoryDate(cacheKey, id, patch);
        core.getHandlers().onItemDateChanged?.(id, patch);
        itemListeners.emit(id, patch);
      },
      onCommittedSuccess: (result) => {
        core.completeMutation(
          result.id,
          formatDateConfirmation(result.title, result.read_at),
          {
            beforeScoreRefreshMark: (cacheKey) =>
              syncCommittedItem(
                cacheKey,
                result.id,
                result.source,
                result.committedPatch,
              ),
            beforeAnnounce: () => committedListeners.emit(result),
          },
        );
      },
      onRollbackError: ({
        id,
        title,
        serverMutatedBeforeFailure,
        committedPatch,
        error,
      }) => {
        core.handleRollbackError(
          id,
          serverMutatedBeforeFailure,
          error,
          "Completion date could not be saved. Your change was reverted.",
          (cacheKey) =>
            syncCommittedItem(
              cacheKey,
              id,
              committedPatch?.source,
              committedPatch,
            ),
          (rollbackError) => formatDateRollbackError(title, rollbackError),
        );
      },
      afterDomUpdate: () => tick(),
    });

    return core.buildSession(controller, {
      subscribeItemDate: itemListeners.subscribe,
      subscribeItemCommitted: itemCommittedListeners.subscribe,
      subscribeCommitted: committedListeners.subscribe,
    });
  },
  true,
);

export function getSharedDateSession(sessionKey: object) {
  return resolveSharedDateSession(sessionKey);
}

export type ReviewSessionState = {
  drafts: Record<number, string>;
  errors: Record<number, string>;
  pendingIds: ReadonlySet<number>;
};

type ReviewSessionListener = (state: ReviewSessionState) => void;

type ReviewCacheBucket = {
  drafts: Record<number, string>;
  errors: Record<number, string>;
  pendingIds: Set<number>;
  listeners: Set<ReviewSessionListener>;
  itemCommittedListeners: Set<ItemCommittedListener>;
};

type ReviewSessionHandlers = {
  getProfileHeaders: () => Record<string, string>;
  getCacheKey?: () => object | undefined;
  announceSuccess: (message: string) => void;
  announceError: (message: string) => void;
};

export type SharedReviewSession = {
  setHandlers: (handlers: ReviewSessionHandlers) => void;
  getState: (cacheKey: object) => ReviewSessionState;
  subscribeState: (
    cacheKey: object,
    listener: ReviewSessionListener,
  ) => () => void;
  subscribeItemCommitted: (
    cacheKey: object,
    listener: ItemCommittedListener,
  ) => () => void;
  setDraft: (cacheKey: object, id: number, draft: string) => void;
  clearDraft: (cacheKey: object, id: number) => void;
  setError: (cacheKey: object, id: number, message: string) => void;
  clearError: (cacheKey: object, id: number) => void;
  evictItem: (cacheKey: object, id: number) => void;
  saveReview: (params: {
    cacheKey: object;
    id: number;
    title: string;
    review: string;
    draft?: string;
    profileHeaders?: Record<string, string>;
  }) => Promise<boolean>;
};

const reviewCacheBuckets = new WeakMap<object, ReviewCacheBucket>();
const reviewSessions = new WeakMap<object, SharedReviewSession>();

function getOrCreateReviewBucket(cacheKey: object): ReviewCacheBucket {
  let bucket = reviewCacheBuckets.get(cacheKey);
  if (!bucket) {
    bucket = {
      drafts: {},
      errors: {},
      pendingIds: new Set<number>(),
      listeners: new Set<ReviewSessionListener>(),
      itemCommittedListeners: new Set<ItemCommittedListener>(),
    };
    reviewCacheBuckets.set(cacheKey, bucket);
  }
  return bucket;
}

function emitReviewBucket(bucket: ReviewCacheBucket) {
  const snapshot: ReviewSessionState = {
    drafts: bucket.drafts,
    errors: bucket.errors,
    pendingIds: bucket.pendingIds,
  };
  for (const listener of bucket.listeners) {
    listener(snapshot);
  }
}

export function getSharedReviewSession(
  sessionKey: object,
): SharedReviewSession {
  let session = reviewSessions.get(sessionKey);
  if (session) return session;

  let handlers: ReviewSessionHandlers = {
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };

  session = {
    setHandlers: (nextHandlers) => {
      handlers = nextHandlers;
    },
    getState: (cacheKey) => {
      const bucket = getOrCreateReviewBucket(cacheKey);
      return {
        drafts: bucket.drafts,
        errors: bucket.errors,
        pendingIds: bucket.pendingIds,
      };
    },
    subscribeState: (cacheKey, listener) => {
      const bucket = getOrCreateReviewBucket(cacheKey);
      bucket.listeners.add(listener);
      listener({
        drafts: bucket.drafts,
        errors: bucket.errors,
        pendingIds: bucket.pendingIds,
      });
      return () => {
        bucket.listeners.delete(listener);
      };
    },
    subscribeItemCommitted: (cacheKey, listener) => {
      const bucket = getOrCreateReviewBucket(cacheKey);
      bucket.itemCommittedListeners.add(listener);
      return () => {
        bucket.itemCommittedListeners.delete(listener);
      };
    },
    setDraft: (cacheKey, id, draft) => {
      const bucket = getOrCreateReviewBucket(cacheKey);
      if (bucket.pendingIds.has(id)) return;
      if (
        Object.prototype.hasOwnProperty.call(bucket.drafts, id) &&
        bucket.drafts[id] === draft
      ) {
        return;
      }
      bucket.drafts = {
        ...bucket.drafts,
        [id]: draft,
      };
      emitReviewBucket(bucket);
    },
    clearDraft: (cacheKey, id) => {
      const bucket = reviewCacheBuckets.get(cacheKey);
      if (!bucket || !(id in bucket.drafts)) return;
      const nextDrafts = { ...bucket.drafts };
      delete nextDrafts[id];
      bucket.drafts = nextDrafts;
      emitReviewBucket(bucket);
    },
    setError: (cacheKey, id, message) => {
      const bucket = getOrCreateReviewBucket(cacheKey);
      if (bucket.errors[id] === message) return;
      bucket.errors = {
        ...bucket.errors,
        [id]: message,
      };
      emitReviewBucket(bucket);
    },
    clearError: (cacheKey, id) => {
      const bucket = reviewCacheBuckets.get(cacheKey);
      if (!bucket || !(id in bucket.errors)) return;
      const nextErrors = { ...bucket.errors };
      delete nextErrors[id];
      bucket.errors = nextErrors;
      emitReviewBucket(bucket);
    },
    evictItem: (cacheKey, id) => {
      const bucket = reviewCacheBuckets.get(cacheKey);
      if (!bucket) return;
      let changed = false;
      if (id in bucket.drafts) {
        const nextDrafts = { ...bucket.drafts };
        delete nextDrafts[id];
        bucket.drafts = nextDrafts;
        changed = true;
      }
      if (id in bucket.errors) {
        const nextErrors = { ...bucket.errors };
        delete nextErrors[id];
        bucket.errors = nextErrors;
        changed = true;
      }
      if (bucket.pendingIds.has(id)) {
        const nextPending = new Set(bucket.pendingIds);
        nextPending.delete(id);
        bucket.pendingIds = nextPending;
        changed = true;
      }
      if (changed) {
        emitReviewBucket(bucket);
      }
    },
    saveReview: async ({
      cacheKey: requestCacheKey,
      id,
      title,
      review,
      draft,
      profileHeaders,
    }) => {
      const bucket = getOrCreateReviewBucket(requestCacheKey);
      if (bucket.pendingIds.has(id)) return false;

      if (id in bucket.errors) {
        const nextErrors = { ...bucket.errors };
        delete nextErrors[id];
        bucket.errors = nextErrors;
      }
      if (draft !== undefined) {
        bucket.drafts = {
          ...bucket.drafts,
          [id]: draft,
        };
      }
      const nextPending = new Set(bucket.pendingIds);
      nextPending.add(id);
      bucket.pendingIds = nextPending;
      emitReviewBucket(bucket);

      const requestHeaders = profileHeaders ?? handlers.getProfileHeaders();
      try {
        const response = await fetch(`/api/reading-history/${id}`, {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...requestHeaders,
          },
          body: JSON.stringify({ review }),
        });
        const payload = (await response.json().catch(() => ({}))) as {
          item?: Partial<ReadingHistoryItem>;
          message?: string;
          detail?: string;
        };
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(payload, "Personal review could not be saved."),
          );
        }
        const committedPatch = extractCommittedReadingHistoryPatch(
          payload.item,
          "review",
        );
        const committedReview =
          typeof committedPatch.review === "string"
            ? committedPatch.review
            : review;
        committedPatch.review = committedReview;
        markCachedReadingHistoryItem(requestCacheKey, id, committedPatch);
        for (const listener of bucket.itemCommittedListeners) {
          listener(id, committedPatch);
        }
        if (id in bucket.drafts) {
          const nextDrafts = { ...bucket.drafts };
          delete nextDrafts[id];
          bucket.drafts = nextDrafts;
        }
        if (id in bucket.errors) {
          const nextErrors = { ...bucket.errors };
          delete nextErrors[id];
          bucket.errors = nextErrors;
        }
        const remainingPending = new Set(bucket.pendingIds);
        remainingPending.delete(id);
        bucket.pendingIds = remainingPending;
        emitReviewBucket(bucket);
        if (handlers.getCacheKey?.() === requestCacheKey) {
          handlers.announceSuccess(
            committedReview
              ? `Saved personal review for ${title}.`
              : `Cleared personal review for ${title}.`,
          );
        }
        return true;
      } catch (error) {
        const errorMessage = clientFetchErrorMessage(
          error,
          "Personal review could not be saved.",
        );
        bucket.errors = {
          ...bucket.errors,
          [id]: errorMessage,
        };
        const remainingPending = new Set(bucket.pendingIds);
        remainingPending.delete(id);
        bucket.pendingIds = remainingPending;
        emitReviewBucket(bucket);
        if (handlers.getCacheKey?.() === requestCacheKey) {
          handlers.announceError(errorMessage);
        }
        return false;
      }
    },
  };

  reviewSessions.set(sessionKey, session);
  return session;
}

export type ExclusionSessionState = {
  errors: Record<number, string>;
  pendingIds: ReadonlySet<number>;
};

type ExclusionSessionListener = (state: ExclusionSessionState) => void;

type ExclusionCacheBucket = {
  errors: Record<number, string>;
  pendingIds: Set<number>;
  listeners: Set<ExclusionSessionListener>;
};

type ExclusionSessionHandlers = {
  getProfileHeaders: () => Record<string, string>;
  getCacheKey?: () => object | undefined;
  announceSuccess: (message: string) => void;
  announceError: (message: string) => void;
  beginScoreMutation?: (actionKey: string) => {
    seq: number;
    finish: () => void;
  };
  onScoreJobQueued?: (
    actionKey: string,
    payload: unknown,
    trackedSeq?: number,
  ) => void;
};

export type SharedExclusionSession = {
  setHandlers: (handlers: ExclusionSessionHandlers) => void;
  getState: (cacheKey: object) => ExclusionSessionState;
  subscribeState: (
    cacheKey: object,
    listener: ExclusionSessionListener,
  ) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
  clearError: (cacheKey: object, id: number) => void;
  evictItem: (cacheKey: object, id: number) => void;
  toggleExclusion: (params: {
    cacheKey: object;
    id: number;
    title: string;
    previousExcluded: boolean;
    profileHeaders?: Record<string, string>;
  }) => Promise<boolean>;
};

const exclusionCacheBuckets = new WeakMap<object, ExclusionCacheBucket>();
const exclusionSessions = new WeakMap<object, SharedExclusionSession>();

function getOrCreateExclusionBucket(cacheKey: object): ExclusionCacheBucket {
  let bucket = exclusionCacheBuckets.get(cacheKey);
  if (!bucket) {
    bucket = {
      errors: {},
      pendingIds: new Set<number>(),
      listeners: new Set<ExclusionSessionListener>(),
    };
    exclusionCacheBuckets.set(cacheKey, bucket);
  }
  return bucket;
}

function emitExclusionBucket(bucket: ExclusionCacheBucket) {
  const snapshot: ExclusionSessionState = {
    errors: bucket.errors,
    pendingIds: bucket.pendingIds,
  };
  for (const listener of bucket.listeners) {
    listener(snapshot);
  }
}

export function getSharedExclusionSession(
  sessionKey: object,
): SharedExclusionSession {
  let session = exclusionSessions.get(sessionKey);
  if (session) return session;

  let handlers: ExclusionSessionHandlers = {
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };
  const scoreRefreshListeners = createListenerSet<[]>();

  session = {
    setHandlers: (nextHandlers) => {
      handlers = nextHandlers;
    },
    getState: (cacheKey) => {
      const bucket = getOrCreateExclusionBucket(cacheKey);
      return {
        errors: bucket.errors,
        pendingIds: bucket.pendingIds,
      };
    },
    subscribeState: (cacheKey, listener) => {
      const bucket = getOrCreateExclusionBucket(cacheKey);
      bucket.listeners.add(listener);
      listener({
        errors: bucket.errors,
        pendingIds: bucket.pendingIds,
      });
      return () => {
        bucket.listeners.delete(listener);
      };
    },
    subscribeScoreRefresh: scoreRefreshListeners.subscribe,
    clearError: (cacheKey, id) => {
      const bucket = exclusionCacheBuckets.get(cacheKey);
      if (!bucket || !(id in bucket.errors)) return;
      const nextErrors = { ...bucket.errors };
      delete nextErrors[id];
      bucket.errors = nextErrors;
      emitExclusionBucket(bucket);
    },
    evictItem: (cacheKey, id) => {
      const bucket = exclusionCacheBuckets.get(cacheKey);
      if (!bucket) return;
      let changed = false;
      if (id in bucket.errors) {
        const nextErrors = { ...bucket.errors };
        delete nextErrors[id];
        bucket.errors = nextErrors;
        changed = true;
      }
      if (bucket.pendingIds.has(id)) {
        const nextPending = new Set(bucket.pendingIds);
        nextPending.delete(id);
        bucket.pendingIds = nextPending;
        changed = true;
      }
      if (changed) {
        emitExclusionBucket(bucket);
      }
    },
    toggleExclusion: async ({
      cacheKey: requestCacheKey,
      id,
      title,
      previousExcluded,
      profileHeaders,
    }) => {
      const bucket = getOrCreateExclusionBucket(requestCacheKey);
      if (bucket.pendingIds.has(id)) return false;

      const nextExcluded = !previousExcluded;
      const actionKey = `reading-history-exclude-${id}`;

      if (id in bucket.errors) {
        const nextErrors = { ...bucket.errors };
        delete nextErrors[id];
        bucket.errors = nextErrors;
      }
      const nextPending = new Set(bucket.pendingIds);
      nextPending.add(id);
      bucket.pendingIds = nextPending;
      emitExclusionBucket(bucket);

      markCachedReadingHistoryExclusion(requestCacheKey, id, {
        exclude_from_recommendations: nextExcluded,
      });

      const requestHeaders = profileHeaders ?? handlers.getProfileHeaders();
      const trackedMutation = handlers.beginScoreMutation?.(actionKey);
      try {
        const response = await fetch(`/api/reading-history/${id}`, {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...requestHeaders,
          },
          body: JSON.stringify({ exclude_from_recommendations: nextExcluded }),
        });
        const payload = (await response.json().catch(() => ({}))) as {
          item?: {
            exclude_from_recommendations?: boolean;
            source?: string;
          };
          job_id?: string | null;
          message?: string;
          detail?: string;
        };
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(
              payload,
              "Recommendation exclusion could not be saved.",
            ),
          );
        }
        const committedExcluded =
          typeof payload.item?.exclude_from_recommendations === "boolean"
            ? payload.item.exclude_from_recommendations
            : nextExcluded;
        const committedSource =
          typeof payload.item?.source === "string" && payload.item.source
            ? payload.item.source
            : undefined;
        markCachedReadingHistoryExclusion(requestCacheKey, id, {
          exclude_from_recommendations: committedExcluded,
          ...(committedSource ? { source: committedSource } : {}),
        });
        markCachedReadingHistoryScoreRefreshNeeded(requestCacheKey);
        if (id in bucket.errors) {
          const nextErrors = { ...bucket.errors };
          delete nextErrors[id];
          bucket.errors = nextErrors;
        }
        const remainingPending = new Set(bucket.pendingIds);
        remainingPending.delete(id);
        bucket.pendingIds = remainingPending;
        emitExclusionBucket(bucket);
        if (handlers.getCacheKey?.() === requestCacheKey) {
          handlers.onScoreJobQueued?.(actionKey, payload, trackedMutation?.seq);
          scoreRefreshListeners.emit();
          handlers.announceSuccess(
            committedExcluded
              ? `Excluded ${title} from recommendations.`
              : `Included ${title} in recommendations.`,
          );
        }
        return true;
      } catch (error) {
        const errorMessage = clientFetchErrorMessage(
          error,
          "Recommendation exclusion could not be saved.",
        );
        markCachedReadingHistoryExclusion(requestCacheKey, id, {
          exclude_from_recommendations: previousExcluded,
        });
        bucket.errors = {
          ...bucket.errors,
          [id]: errorMessage,
        };
        const remainingPending = new Set(bucket.pendingIds);
        remainingPending.delete(id);
        bucket.pendingIds = remainingPending;
        emitExclusionBucket(bucket);
        if (handlers.getCacheKey?.() === requestCacheKey) {
          handlers.announceError(errorMessage);
        }
        return false;
      } finally {
        trackedMutation?.finish();
      }
    },
  };

  exclusionSessions.set(sessionKey, session);
  return session;
}
