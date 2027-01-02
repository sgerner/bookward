import { MAX_COUNTRY_LENGTH, MAX_ORIGINAL_LANGUAGE_LENGTH } from "./world-coverage.js";
import {
  MAX_IMPRINT_LENGTH,
  MAX_PUBLISHER_LENGTH,
} from "./publisher-metadata.js";
import { MAX_SETTING_FACET_LENGTH } from "./setting-facets.js";
import {
  clientFetchErrorMessage,
  payloadErrorMessage,
} from "./client-errors.js";
import {
  compareRecentReadsOrder,
  parseCalendarDateParts,
  parsePartialCalendarDate,
} from "./reading-history-dates.js";
import {
  normalizeDiscoverSort,
  normalizeShortlistSort,
  type DiscoverSort,
  type ShortlistSort,
} from "./shortlist-picker.js";
import {
  arePersonalTagListsEqual,
  normalizePersonalTagFilterLists,
} from "./personal-tags.js";
import type { ReviewDimensions } from "./review-dimensions.js";
import {
  normalizeBookFormatFilter,
  parseOwnedFlagQuery,
  type BookFormatFilter,
} from "./book-format.js";
import { type DnfReason } from "./dnf-reasons.js";
import {
  isBookDeferred,
  type DeferReason,
  type DeferReturnStatus,
} from "./deferrals.js";
import {
  parseOnHoldFlagQuery,
  parseOnLoanFlagQuery,
} from "./book-loans.js";
import {
  MAX_AWARD_NAME_LENGTH,
  normalizeHonorLevelFilter,
  type HonorLevelFilter,
} from "./book-awards.js";
import {
  compareByEffectiveClassification,
  type ClassificationSourceItem,
} from "./call-numbers.js";
import {
  DEFAULT_MOOD_STRICTNESS,
  normalizeMoodStrictness,
  normalizeMoods,
  normalizePaceFilter,
  type BookMood,
  type BookPaceFilter,
  type MoodStrictness,
} from "./mood-pace.js";
import {
  parseSemanticSearchMeta,
  type SearchMode,
  type SemanticSearchMeta,
} from "./semantic-search.js";
import {
  normalizeShortlistChallengeFilter,
  type ShortlistChallengeFilter,
} from "./reading-challenges.js";
import {
  formatSimilarSeedsKey,
  hasAnySimilarSeeds,
  isMultiSeedSimilar,
  readUrlSimilarSeeds,
  resolveNormalizedSimilarSeeds,
  type NormalizedSimilarSeeds,
} from "./similar-seeds.js";

export type {
  SemanticSearchFallbackReason,
  SemanticSearchMeta,
  SearchMode,
} from "./semantic-search.js";

export type View = "discover" | "saved" | "decisions" | "sources" | "settings";
export type DecisionFilter = "all" | "waiting" | "rejected" | "dnf" | "read";
export type SeriesMode = "all" | "standalone" | "started_series" | "series_starter";
export type AuthorFamiliarity =
  | "all"
  | "read_authors"
  | "new_authors"
  | "followed_authors";
export type CountryFamiliarity = "all" | "new_countries" | "read_countries";
export type ReleaseStatus = "all" | "published" | "upcoming";
export function readSearchMode(value: unknown): SearchMode {
  if (typeof value !== "string") return "literal";
  return value.trim().toLowerCase() === "semantic" ? "semantic" : "literal";
}

export type { DiscoverSort };
export { normalizeDiscoverSort };

export function readDiscoverSort(value: string | null | undefined): DiscoverSort {
  return normalizeDiscoverSort(value);
}
export type HydratedOverviewSlices = {
  discover: boolean;
  saved: boolean;
  decisions: boolean;
  history: boolean;
};
export type HydrationTarget = "discover" | "saved" | "decisions" | "settings";
export type ReadingHistorySort =
  | "recent"
  | "oldest"
  | "score_high"
  | "score_low"
  | "rating_high"
  | "rating_low"
  | "title"
  | "author"
  | "ddc"
  | "lcc"
  | "call_number";

export type SimilarAnchorSeed = {
  entity_type: "read" | "candidate";
  entity_id: number;
  title: string;
  author: string;
  cache_status: "cached" | "uncached" | "not_found";
};

export type SimilarAnchor = {
  entity_type: "read" | "candidate" | "list" | "blend" | "favorites";
  entity_id: number;
  title: string;
  author: string;
  cache_status: "cached" | "uncached" | "not_found";
  seed_count?: number;
  total_seed_count?: number;
  positive_anchors?: SimilarAnchorSeed[];
  negative_anchors?: SimilarAnchorSeed[];
};

export type DiscoverSimilarSelection =
  | {
      entityType: "read" | "candidate" | "list";
      entityId: number;
    }
  | {
      entityType: "favorites";
      entityId?: number;
    };

export type DiscoverSimilarSeedPatch = {
  similarToReads?: readonly number[];
  similarToCandidates?: readonly number[];
  notSimilarToReads?: readonly number[];
  notSimilarToCandidates?: readonly number[];
  similarToList?: number | null;
  similarToFavorites?: boolean;
};

export type BookLengthBucket = "" | "short" | "medium" | "long";

export function normalizeBookLength(value: unknown): BookLengthBucket {
  if (typeof value !== "string") return "";
  const normalized = value.trim().toLowerCase();
  if (
    normalized === "short" ||
    normalized === "medium" ||
    normalized === "long"
  ) {
    return normalized;
  }
  return "";
}

export function matchesBookLength(
  pageCount: number | null | undefined,
  length: BookLengthBucket,
): boolean {
  const normalized = normalizeBookLength(length);
  if (!normalized) return true;
  if (typeof pageCount !== "number" || !Number.isFinite(pageCount) || pageCount <= 0) {
    return false;
  }
  if (normalized === "short") return pageCount < 300;
  if (normalized === "medium") return pageCount >= 300 && pageCount <= 499;
  return pageCount >= 500;
}

export const MAX_INCLUDE_GENRES = 20;
export const MAX_INCLUDE_GENRE_LENGTH = 100;
export const MAX_EXCLUDE_GENRES = 20;
export const MAX_EXCLUDE_GENRE_LENGTH = 100;
export const MAX_URL_SEARCH_QUERY_LENGTH = 200;
export const MIN_PUBLICATION_YEAR = 1000;
export const MAX_PUBLICATION_YEAR = 2100;

export type UrlViewState = {
  view: View;
  decisionFilter: DecisionFilter;
  digestMode: boolean;
  discoverSourceId?: number | null;
  similarToRead?: number | null;
  similarToCandidate?: number | null;
  similarToList?: number | null;
  similarToFavorites?: boolean;
  similarToReads?: number[];
  similarToCandidates?: number[];
  notSimilarToReads?: number[];
  notSimilarToCandidates?: number[];
  searchQuery?: string;
  discoverSearch?: string;
  savedSearch?: string;
  genre?: string;
  genres?: string[];
  discoverGenre?: string;
  discoverGenres?: string[];
  savedGenre?: string;
  savedGenres?: string[];
  discoverSort?: DiscoverSort;
  shortlistSort?: ShortlistSort;
  excludeGenres?: string[];
  discoverExcludedGenres?: string[];
  savedExcludedGenres?: string[];
  publishedAfter?: number | null;
  publishedBefore?: number | null;
  discoverPublishedAfter?: number | null;
  discoverPublishedBefore?: number | null;
  savedPublishedAfter?: number | null;
  savedPublishedBefore?: number | null;
  releaseStatus?: ReleaseStatus;
  discoverReleaseStatus?: ReleaseStatus;
  savedReleaseStatus?: ReleaseStatus;
  seriesMode?: SeriesMode;
  discoverSeriesMode?: SeriesMode;
  savedSeriesMode?: SeriesMode;
  authorFamiliarity?: AuthorFamiliarity;
  discoverAuthorFamiliarity?: AuthorFamiliarity;
  savedAuthorFamiliarity?: AuthorFamiliarity;
  length?: BookLengthBucket;
  discoverLength?: BookLengthBucket;
  savedLength?: BookLengthBucket;
  award?: string;
  discoverAward?: string;
  savedAward?: string;
  honorLevel?: HonorLevelFilter;
  discoverHonorLevel?: HonorLevelFilter;
  savedHonorLevel?: HonorLevelFilter;
  tag?: string;
  savedTag?: string;
  tags?: string[];
  savedTags?: string[];
  excludeTags?: string[];
  savedExcludeTags?: string[];
  ownedOnly?: boolean;
  savedOwnedOnly?: boolean;
  onLoanOnly?: boolean;
  savedOnLoanOnly?: boolean;
  onHoldOnly?: boolean;
  savedOnHoldOnly?: boolean;
  bookFormat?: BookFormatFilter;
  savedBookFormat?: BookFormatFilter;
  challengeFilter?: ShortlistChallengeFilter;
  savedChallengeFilter?: ShortlistChallengeFilter;
  moods?: BookMood[];
  discoverMoods?: BookMood[];
  savedMoods?: BookMood[];
  pace?: BookPaceFilter;
  discoverPace?: BookPaceFilter;
  savedPace?: BookPaceFilter;
  moodStrictness?: MoodStrictness;
  discoverMoodStrictness?: MoodStrictness;
  savedMoodStrictness?: MoodStrictness;
  translatedOnly?: boolean;
  discoverTranslatedOnly?: boolean;
  savedTranslatedOnly?: boolean;
  originalLanguage?: string;
  discoverOriginalLanguage?: string;
  savedOriginalLanguage?: string;
  country?: string;
  discoverCountry?: string;
  savedCountry?: string;
  publisher?: string;
  discoverPublisher?: string;
  savedPublisher?: string;
  imprint?: string;
  discoverImprint?: string;
  savedImprint?: string;
  countryFamiliarity?: CountryFamiliarity;
  discoverCountryFamiliarity?: CountryFamiliarity;
  savedCountryFamiliarity?: CountryFamiliarity;
  settingPlace?: string;
  discoverSettingPlace?: string;
  savedSettingPlace?: string;
  settingPeriod?: string;
  discoverSettingPeriod?: string;
  savedSettingPeriod?: string;
};

export type UrlLike = {
  href: string;
  pathname: string;
  search: string;
  hash: string;
  searchParams: {
    get(name: string): string | null;
    getAll?(name: string): string[];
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

export const READING_HISTORY_SCORE_BATCH_SIZE = 200;
const LEGACY_READING_HISTORY_SCORE_BATCH_SIZE = 20;
export const INVALID_READING_HISTORY_SCORE_IDS_MESSAGE =
  "Invalid reading history score IDs.";

export type ParsedReadingHistoryScoreIds =
  | { ok: true; ids: number[] }
  | { ok: false; message: string };

export function parseReadingHistoryScoreIds(
  rawValues: readonly string[],
  maxIds = READING_HISTORY_SCORE_BATCH_SIZE,
): ParsedReadingHistoryScoreIds {
  const tokens: string[] = [];
  for (const raw of rawValues) {
    if (typeof raw !== "string") {
      return { ok: false, message: INVALID_READING_HISTORY_SCORE_IDS_MESSAGE };
    }
    const parts = raw.split(",");
    if (parts.length === 0 || parts.some((part) => !part.trim())) {
      return { ok: false, message: INVALID_READING_HISTORY_SCORE_IDS_MESSAGE };
    }
    for (const part of parts) {
      tokens.push(part.trim());
    }
  }
  if (tokens.length < 1 || tokens.length > maxIds) {
    return { ok: false, message: INVALID_READING_HISTORY_SCORE_IDS_MESSAGE };
  }
  const parsed: number[] = [];
  for (const token of tokens) {
    if (!/^[1-9]\d*$/.test(token)) {
      return { ok: false, message: INVALID_READING_HISTORY_SCORE_IDS_MESSAGE };
    }
    const numeric = Number(token);
    if (!Number.isSafeInteger(numeric) || numeric < 1) {
      return { ok: false, message: INVALID_READING_HISTORY_SCORE_IDS_MESSAGE };
    }
    parsed.push(numeric);
  }
  return { ok: true, ids: [...new Set(parsed)] };
}

export function isScoreReadingHistorySort(sort: ReadingHistorySort): boolean {
  return sort === "score_high" || sort === "score_low";
}

export type ReadingHistoryScoreIdBatchOutcome =
  | { status: "stale" }
  | {
      status: "stopped";
      remainingIds: number[];
      buffered: Map<number, ReadingHistoryScorePatch>;
    }
  | {
      status: "ready";
      buffered: Map<number, ReadingHistoryScorePatch>;
    }
  | {
      status: "error";
      message: string;
      remainingIds: number[];
      buffered: Map<number, ReadingHistoryScorePatch>;
    };

export async function runReadingHistoryScoreIdBatches(params: {
  ids: readonly number[];
  initialBuffer?: ReadonlyMap<number, ReadingHistoryScorePatch>;
  batchSize?: number;
  isCurrent?: () => boolean;
  shouldContinue?: () => boolean;
  fetchBatch: (
    ids: readonly number[],
  ) => Promise<ReadingHistoryScoreBatchResponse>;
  onBatch?: (progress: {
    requestedIds: readonly number[];
    scores: readonly ReadingHistoryScorePatch[];
    buffered: Map<number, ReadingHistoryScorePatch>;
  }) => void;
}): Promise<ReadingHistoryScoreIdBatchOutcome> {
  const targetIds = [
    ...new Set(
      params.ids.filter((id) => Number.isSafeInteger(id) && id > 0),
    ),
  ];
  let cursor = 0;
  let activeBatchSize = params.batchSize ?? READING_HISTORY_SCORE_BATCH_SIZE;
  let buffered = new Map(params.initialBuffer ?? []);

  while (cursor < targetIds.length) {
    if (params.isCurrent && !params.isCurrent()) {
      return { status: "stale" };
    }
    if (params.shouldContinue && !params.shouldContinue()) {
      return {
        status: "stopped",
        remainingIds: targetIds.slice(cursor),
        buffered,
      };
    }

    const batchIds = targetIds.slice(cursor, cursor + activeBatchSize);
    let response: ReadingHistoryScoreBatchResponse;
    try {
      response = await params.fetchBatch(batchIds);
    } catch (error) {
      if (params.isCurrent && !params.isCurrent()) {
        return { status: "stale" };
      }
      return {
        status: "error",
        message: clientFetchErrorMessage(
          error,
          "Reading history scores could not be loaded.",
        ),
        remainingIds: targetIds.slice(cursor),
        buffered,
      };
    }

    if (params.isCurrent && !params.isCurrent()) {
      return { status: "stale" };
    }

    if (
      !response.ok &&
      response.status === 400 &&
      batchIds.length > LEGACY_READING_HISTORY_SCORE_BATCH_SIZE &&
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
        remainingIds: targetIds.slice(cursor),
        buffered,
      };
    }

    const nextBuffer = new Map(buffered);
    for (const score of response.scores) {
      nextBuffer.set(score.id, score);
    }
    buffered = nextBuffer;
    cursor += batchIds.length;
    params.onBatch?.({
      requestedIds: batchIds,
      scores: response.scores,
      buffered,
    });
  }

  if (params.isCurrent && !params.isCurrent()) {
    return { status: "stale" };
  }

  return {
    status: "ready",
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
  "waiting",
  "rejected",
  "dnf",
  "read",
]);
const VALID_SERIES_MODES = new Set<SeriesMode>([
  "all",
  "standalone",
  "started_series",
  "series_starter",
]);
const VALID_AUTHOR_FAMILIARITIES = new Set<AuthorFamiliarity>([
  "all",
  "read_authors",
  "new_authors",
  "followed_authors",
]);
const VALID_COUNTRY_FAMILIARITIES = new Set<CountryFamiliarity>([
  "all",
  "new_countries",
  "read_countries",
]);
const VALID_RELEASE_STATUSES = new Set<ReleaseStatus>([
  "all",
  "published",
  "upcoming",
]);
const RELEASE_DATE_DAY_PATTERN = /^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])/;
const RELEASE_DATE_MONTH_PATTERN = /^(\d{4})-(\d{2})$/;
const RELEASE_DATE_YEAR_PATTERN = /^(\d{4})$/;

const SERIES_STARTER_NUMERIC_PATTERN = /^\d+(?:\.\d+)?$/;

export function isSeriesStarter(book: {
  is_standalone?: boolean | null;
  is_series_starter?: boolean | null;
  series_label?: string | null;
  series_name?: string | null;
  series_volume?: string | null;
}): boolean {
  const isStandalone =
    typeof book.is_standalone === "boolean"
      ? book.is_standalone
      : !book.series_label && !book.series_name && !book.series_volume;
  if (isStandalone) return false;
  if (book.is_series_starter === false) return false;
  const raw =
    typeof book.series_volume === "string" ? book.series_volume.trim() : "";
  if (!raw || !SERIES_STARTER_NUMERIC_PATTERN.test(raw)) return false;
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed === 1;
}

export function readSeriesMode(value: string | null | undefined): SeriesMode {
  const cleaned = value?.trim().toLowerCase() ?? "";
  return VALID_SERIES_MODES.has(cleaned as SeriesMode)
    ? (cleaned as SeriesMode)
    : "all";
}

export function readAuthorFamiliarity(
  value: string | null | undefined,
): AuthorFamiliarity {
  const cleaned = value?.trim().toLowerCase() ?? "";
  return VALID_AUTHOR_FAMILIARITIES.has(cleaned as AuthorFamiliarity)
    ? (cleaned as AuthorFamiliarity)
    : "all";
}

export function readCountryFamiliarity(
  value: string | null | undefined,
): CountryFamiliarity {
  const cleaned = value?.trim().toLowerCase() ?? "";
  return VALID_COUNTRY_FAMILIARITIES.has(cleaned as CountryFamiliarity)
    ? (cleaned as CountryFamiliarity)
    : "all";
}

export function readReleaseStatus(
  value: string | null | undefined,
): ReleaseStatus {
  const cleaned = value?.trim().toLowerCase() ?? "";
  return VALID_RELEASE_STATUSES.has(cleaned as ReleaseStatus)
    ? (cleaned as ReleaseStatus)
    : "all";
}

function normalizeFirstPublicationYear(
  value: number | null | undefined,
): number | null {
  return typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value >= MIN_PUBLICATION_YEAR &&
    value <= MAX_PUBLICATION_YEAR
    ? value
    : null;
}

function classifyReleaseDateStatus(
  publishedOn: string | null | undefined,
  kind: string,
  today: Date,
  requiredYear: number | null = null,
): "published" | "upcoming" | null {
  if (kind === "source" || typeof publishedOn !== "string") return null;
  const raw = publishedOn.trim();
  if (!raw) return null;
  const refYear = today.getFullYear();
  const refMonth = today.getMonth() + 1;
  const refDay = today.getDate();

  const dayMatch = RELEASE_DATE_DAY_PATTERN.exec(raw);
  if (dayMatch) {
    const year = Number(dayMatch[1]);
    const month = Number(dayMatch[2]);
    const day = Number(dayMatch[3]);
    if (
      year < MIN_PUBLICATION_YEAR ||
      year > MAX_PUBLICATION_YEAR ||
      month < 1 ||
      month > 12 ||
      day < 1 ||
      day > 31
    ) {
      return null;
    }
    if (requiredYear !== null && year !== requiredYear) {
      return null;
    }
    const parsed = new Date(year, month - 1, day);
    if (
      parsed.getFullYear() !== year ||
      parsed.getMonth() !== month - 1 ||
      parsed.getDate() !== day
    ) {
      return null;
    }
    if (kind === "year") {
      return year > refYear ? "upcoming" : "published";
    }
    if (kind === "month") {
      return year > refYear || (year === refYear && month > refMonth)
        ? "upcoming"
        : "published";
    }
    return year > refYear ||
      (year === refYear &&
        (month > refMonth || (month === refMonth && day > refDay)))
      ? "upcoming"
      : "published";
  }

  const monthMatch = RELEASE_DATE_MONTH_PATTERN.exec(raw);
  if (monthMatch) {
    const year = Number(monthMatch[1]);
    const month = Number(monthMatch[2]);
    if (
      year < MIN_PUBLICATION_YEAR ||
      year > MAX_PUBLICATION_YEAR ||
      month < 1 ||
      month > 12
    ) {
      return null;
    }
    if (requiredYear !== null && year !== requiredYear) {
      return null;
    }
    if (kind === "year") {
      return year > refYear ? "upcoming" : "published";
    }
    return year > refYear || (year === refYear && month > refMonth)
      ? "upcoming"
      : "published";
  }

  const yearMatch = RELEASE_DATE_YEAR_PATTERN.exec(raw);
  if (yearMatch) {
    const year = Number(yearMatch[1]);
    if (year < MIN_PUBLICATION_YEAR || year > MAX_PUBLICATION_YEAR) {
      return null;
    }
    if (requiredYear !== null && year !== requiredYear) {
      return null;
    }
    return year > refYear ? "upcoming" : "published";
  }

  return null;
}

export function classifyBookReleaseStatus(
  publishedOn: string | null | undefined,
  publishedKind: string | null | undefined = null,
  today: Date = new Date(),
  firstPublicationYear: number | null | undefined = null,
): "published" | "upcoming" | null {
  const refYear = today.getFullYear();
  const kind =
    typeof publishedKind === "string"
      ? publishedKind.trim().toLowerCase()
      : "";
  const verifiedYear = normalizeFirstPublicationYear(firstPublicationYear);
  if (verifiedYear !== null) {
    if (verifiedYear < refYear) return "published";
    if (verifiedYear > refYear) return "upcoming";
    if (kind !== "source") {
      const refined = classifyReleaseDateStatus(
        publishedOn,
        kind,
        today,
        verifiedYear,
      );
      if (refined !== null) return refined;
    }
    return "published";
  }
  if (kind === "source") return null;
  return classifyReleaseDateStatus(publishedOn, kind, today);
}

export function isBookUpcomingRelease(
  publishedOn: string | null | undefined,
  publishedKind: string | null | undefined = null,
  today: Date = new Date(),
  firstPublicationYear: number | null | undefined = null,
): boolean {
  return (
    classifyBookReleaseStatus(
      publishedOn,
      publishedKind,
      today,
      firstPublicationYear,
    ) === "upcoming"
  );
}

export function matchesBookReleaseStatus(
  publishedOn: string | null | undefined,
  publishedKind: string | null | undefined,
  releaseStatus: ReleaseStatus,
  today: Date = new Date(),
  firstPublicationYear: number | null | undefined = null,
): boolean {
  const normalized = readReleaseStatus(releaseStatus);
  if (normalized === "all") return true;
  return (
    classifyBookReleaseStatus(
      publishedOn,
      publishedKind,
      today,
      firstPublicationYear,
    ) === normalized
  );
}

export const MAX_BOOK_CHECK_QUERY_LENGTH = 300;

export type BookCheckQueryParam = {
  kind: "isbn" | "q";
  value: string;
};

export function readBookCheckQuery(
  searchParams: { get(name: string): string | null },
): BookCheckQueryParam | null {
  const rawIsbn = searchParams.get("check_isbn")?.trim() ?? "";
  if (rawIsbn) {
    return {
      kind: "isbn",
      value: rawIsbn.slice(0, MAX_BOOK_CHECK_QUERY_LENGTH),
    };
  }
  const rawQuery = searchParams.get("check_q")?.trim() ?? "";
  if (rawQuery) {
    return {
      kind: "q",
      value: rawQuery.slice(0, MAX_BOOK_CHECK_QUERY_LENGTH),
    };
  }
  return null;
}

export function readView(value: string | null): View {
  return value && VALID_VIEWS.has(value as View) ? (value as View) : "discover";
}

export function readDecisionFilter(value: string | null): DecisionFilter {
  // Links saved before Snooze replaced "Maybe later".
  if (value === "maybe_later") return "waiting";
  return value && VALID_DECISION_FILTERS.has(value as DecisionFilter)
    ? (value as DecisionFilter)
    : "all";
}

export function readSourceId(value: string | null): number | null {
  const trimmed = value?.trim() ?? "";
  if (!/^[1-9]\d*$/.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export const readDiscoverSourceId = readSourceId;

const PUBLICATION_YEAR_EXACT_PATTERN = /^\d{4}$/;
const PUBLICATION_YEAR_PREFIX_PATTERN = /^\s*(\d{4})(?:$|[^\d])/;

export function readPublicationYear(
  value: string | number | null | undefined,
): number | null {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) &&
      value >= MIN_PUBLICATION_YEAR &&
      value <= MAX_PUBLICATION_YEAR
      ? value
      : null;
  }
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!PUBLICATION_YEAR_EXACT_PATTERN.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) &&
    parsed >= MIN_PUBLICATION_YEAR &&
    parsed <= MAX_PUBLICATION_YEAR
    ? parsed
    : null;
}

export function parseBookPublicationYear(
  value: string | null | undefined,
  publishedKind: string | null | undefined = null,
  firstPublicationYear: number | null | undefined = null,
): number | null {
  const verifiedYear = normalizeFirstPublicationYear(firstPublicationYear);
  if (verifiedYear !== null) return verifiedYear;
  const kind =
    typeof publishedKind === "string"
      ? publishedKind.trim().toLowerCase()
      : "";
  if (kind === "source") return null;
  if (typeof value !== "string") return null;
  const match = PUBLICATION_YEAR_PREFIX_PATTERN.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  return Number.isSafeInteger(year) &&
    year >= MIN_PUBLICATION_YEAR &&
    year <= MAX_PUBLICATION_YEAR
    ? year
    : null;
}

export function normalizePublicationYearBounds(
  publishedAfter: string | number | null | undefined,
  publishedBefore: string | number | null | undefined,
): { publishedAfter: number | null; publishedBefore: number | null } {
  const after = readPublicationYear(publishedAfter);
  const before = readPublicationYear(publishedBefore);
  if (after !== null && before !== null && after > before) {
    return { publishedAfter: null, publishedBefore: null };
  }
  return { publishedAfter: after, publishedBefore: before };
}

export function normalizeExcludeGenres(
  values: readonly string[] | null | undefined,
): string[] {
  if (!values || values.length === 0) return [];
  const seen = new Set<string>();
  const cleaned: string[] = [];
  for (const raw of values) {
    if (typeof raw !== "string") continue;
    const trimmed = raw.trim();
    if (!trimmed || trimmed.length > MAX_EXCLUDE_GENRE_LENGTH) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    cleaned.push(trimmed);
    if (cleaned.length >= MAX_EXCLUDE_GENRES) break;
  }
  return cleaned;
}

export function normalizeIncludeGenres(
  values: readonly string[] | null | undefined,
): string[] {
  if (!values || values.length === 0) return [];
  const seen = new Set<string>();
  const cleaned: string[] = [];
  for (const raw of values) {
    if (typeof raw !== "string") continue;
    const trimmed = raw.trim();
    if (!trimmed || trimmed.length > MAX_INCLUDE_GENRE_LENGTH) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    cleaned.push(trimmed);
    if (cleaned.length >= MAX_INCLUDE_GENRES) break;
  }
  return cleaned;
}

export function readIncludeGenres(searchParams: UrlLike["searchParams"]): string[] {
  const rawValues =
    typeof searchParams.getAll === "function"
      ? searchParams.getAll("genre")
      : (() => {
          const single = searchParams.get("genre");
          return single !== null ? [single] : [];
        })();
  return normalizeIncludeGenres(rawValues);
}

export function resolveIncludeGenres(
  genres?: readonly string[] | null,
  legacyGenre?: string | null,
): string[] {
  if (genres !== undefined && genres !== null) {
    return normalizeIncludeGenres(genres);
  }
  if (legacyGenre && legacyGenre.trim()) {
    return normalizeIncludeGenres([legacyGenre]);
  }
  return [];
}

export function buildDiscoverGenreKey(
  genres: readonly string[] | null | undefined,
  legacyGenre?: string | null,
): string {
  return resolveIncludeGenres(genres, legacyGenre)
    .map((item) => item.toLowerCase())
    .sort()
    .join("\u001f");
}

export function readExcludeGenres(searchParams: UrlLike["searchParams"]): string[] {
  const rawValues =
    typeof searchParams.getAll === "function"
      ? searchParams.getAll("exclude_genre")
      : (() => {
          const single = searchParams.get("exclude_genre");
          return single !== null ? [single] : [];
        })();
  return normalizeExcludeGenres(rawValues);
}

export function readTagFilters(searchParams: UrlLike["searchParams"]): {
  tags: string[];
  excludeTags: string[];
} {
  const rawTags =
    typeof searchParams.getAll === "function"
      ? searchParams.getAll("tag")
      : (() => {
          const single = searchParams.get("tag");
          return single !== null ? [single] : [];
        })();
  const rawExcludeTags =
    typeof searchParams.getAll === "function"
      ? searchParams.getAll("exclude_tag")
      : (() => {
          const single = searchParams.get("exclude_tag");
          return single !== null ? [single] : [];
        })();
  return normalizePersonalTagFilterLists(rawTags, rawExcludeTags);
}

export function buildDiscoverExcludeKey(
  excludeGenres: readonly string[] | null | undefined,
): string {
  return normalizeExcludeGenres(excludeGenres)
    .map((item) => item.toLowerCase())
    .join("\u001f");
}

export function buildDiscoverFilterKey(params: {
  search?: string | null;
  searchMode?: SearchMode | null;
  genre?: string | null;
  genres?: readonly string[] | null;
  sourceId?: number | null;
  similarToRead?: number | null;
  similarToCandidate?: number | null;
  similarToList?: number | null;
  similarToFavorites?: boolean;
  similarToReads?: readonly number[] | null;
  similarToCandidates?: readonly number[] | null;
  notSimilarToReads?: readonly number[] | null;
  notSimilarToCandidates?: readonly number[] | null;
  similarKey?: string | null;
  excludeGenres?: readonly string[] | null;
  yearKey?: string | null;
  lengthKey?: string | null;
  seriesKey?: string | null;
  authorFamiliarityKey?: string | null;
  releaseStatusKey?: string | null;
  awardKey?: string | null;
  honorLevelKey?: string | null;
  sortKey?: string | null;
  ownedOnly?: boolean | null;
  bookFormat?: BookFormatFilter | string | null;
  challengeFilter?: ShortlistChallengeFilter | string | null;
  onLoanOnly?: boolean | null;
  onHoldOnly?: boolean | null;
  translatedOnly?: boolean | null;
  originalLanguage?: string | null;
  country?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  countryFamiliarity?: CountryFamiliarity | string | null;
  settingPlace?: string | null;
  settingPeriod?: string | null;
  moods?: readonly string[] | null;
  pace?: BookPaceFilter | string | null;
  moodStrictness?: MoodStrictness | string | null;
}): string {
  const search = (params.search ?? "").trim().toLowerCase();
  const searchMode = readSearchMode(params.searchMode);
  const genre = buildDiscoverGenreKey(params.genres, params.genre);
  const sourceId = params.sourceId ?? "";
  const resolvedSimilar = resolveNormalizedSimilarSeeds({
    similarToRead: params.similarToRead,
    similarToCandidate: params.similarToCandidate,
    similarToList: params.similarToList,
    similarToFavorites: params.similarToFavorites === true,
    similarToReads: params.similarToReads ?? undefined,
    similarToCandidates: params.similarToCandidates ?? undefined,
    notSimilarToReads: params.notSimilarToReads ?? undefined,
    notSimilarToCandidates: params.notSimilarToCandidates ?? undefined,
  });
  const similar =
    params.similarKey !== undefined && params.similarKey !== null
      ? params.similarKey
      : formatSimilarSeedsKey(resolvedSimilar);
  const excludeKey = buildDiscoverExcludeKey(params.excludeGenres);
  const yearKey = params.yearKey ?? ":";
  const lengthKey = params.lengthKey ?? "";
  const seriesKey = params.seriesKey ?? "";
  const authorFamiliarityKey = params.authorFamiliarityKey ?? "";
  const releaseStatusKey = params.releaseStatusKey ?? "";
  const awardKey = (params.awardKey ?? "").trim().toLowerCase();
  const honorLevelKey = normalizeHonorLevelFilter(params.honorLevelKey);
  const sortKey = params.sortKey ?? "";
  const ownedKey = params.ownedOnly ? "1" : "";
  const formatKey = normalizeBookFormatFilter(params.bookFormat);
  const challengeKey = normalizeShortlistChallengeFilter(params.challengeFilter);
  const translatedKey = params.translatedOnly ? "1" : "";
  const languageKey = (params.originalLanguage ?? "").trim().toLowerCase();
  const countryKey = (params.country ?? "").trim().toLowerCase();
  const publisherKey = (params.publisher ?? "").trim().toLowerCase();
  const imprintKey = (params.imprint ?? "").trim().toLowerCase();
  const countryFamiliarityKey =
    readCountryFamiliarity(params.countryFamiliarity) !== "all"
      ? readCountryFamiliarity(params.countryFamiliarity)
      : "";
  const settingPlaceKey = (params.settingPlace ?? "").trim().toLowerCase();
  const settingPeriodKey = (params.settingPeriod ?? "").trim().toLowerCase();
  const worldSuffix =
    translatedKey || languageKey || countryKey || countryFamiliarityKey
      ? `\u0000${translatedKey}\u0000${languageKey}\u0000${countryKey}${countryFamiliarityKey ? `\u0000cf:${countryFamiliarityKey}` : ""}`
      : "";
  const publisherSuffix =
    publisherKey || imprintKey
      ? `\u0000pub:${publisherKey}\u0000imp:${imprintKey}`
      : "";
  const settingSuffix =
    settingPlaceKey || settingPeriodKey
      ? `\u0000sp:${settingPlaceKey}\u0000st:${settingPeriodKey}`
      : "";
  const moodsKey = normalizeMoods(params.moods ?? []).join(",");
  const paceKey = normalizePaceFilter(params.pace);
  const strictnessKey = params.moodStrictness
    ? normalizeMoodStrictness(params.moodStrictness)
    : "";
  const moodSuffix =
    moodsKey || paceKey || strictnessKey
      ? `\u0000m:${moodsKey}\u0000p:${paceKey}\u0000ms:${strictnessKey}`
      : "";
  const baseKey = `${search}\u0000${genre}\u0000${sourceId}\u0000${similar}\u0000${excludeKey}\u0000${yearKey}\u0000${lengthKey}\u0000${seriesKey}\u0000${authorFamiliarityKey}\u0000${releaseStatusKey}\u0000${awardKey}\u0000${honorLevelKey}\u0000${sortKey}\u0000${ownedKey}\u0000${formatKey}${worldSuffix}${publisherSuffix}${settingSuffix}${moodSuffix}`;
  const loanSuffix = `${params.onLoanOnly ? "\u0000loan" : ""}${params.onHoldOnly ? "\u0000hold" : ""}${challengeKey ? `\u0000ch:${challengeKey}` : ""}`;
  return search && searchMode === "semantic"
    ? `${baseKey}${loanSuffix}\u0000semantic`
    : `${baseKey}${loanSuffix}`;
}

function areGenreListsEqual(
  left: readonly string[] | undefined,
  right: readonly string[] | undefined,
): boolean {
  const a = left ?? [];
  const b = right ?? [];
  if (a.length !== b.length) return false;
  for (let idx = 0; idx < a.length; idx += 1) {
    if (a[idx].trim().toLowerCase() !== b[idx].trim().toLowerCase()) {
      return false;
    }
  }
  return true;
}

export function readUrlViewState(
  url: UrlLike,
  digestReviewRequested = false,
): UrlViewState & {
  discoverSourceId: number | null;
  similarToRead: number | null;
  similarToCandidate: number | null;
  similarToList: number | null;
  searchQuery?: string;
  searchMode?: SearchMode;
  genre?: string;
  genres?: string[];
  discoverSort?: DiscoverSort;
  shortlistSort?: ShortlistSort;
  excludeGenres?: string[];
  publishedAfter?: number | null;
  publishedBefore?: number | null;
  seriesMode?: SeriesMode;
  authorFamiliarity?: AuthorFamiliarity;
  length?: BookLengthBucket;
} {
  const explicitView = url.searchParams.get("view")?.trim() || null;
  const view = explicitView
    ? readView(explicitView)
    : readBookCheckQuery(url.searchParams)
      ? "sources"
      : readView(null);
  const decisionFilter =
    view === "decisions"
      ? readDecisionFilter(url.searchParams.get("filter"))
      : "all";
  const digestRequested = url.searchParams.get("digest") === "1";
  const hasDigestPeriod = url.searchParams.has("digest_period");
  const rawDigestPeriod = url.searchParams.get("digest_period")?.trim() ?? "";
  const staleDigestPeriod =
    hasDigestPeriod && (!rawDigestPeriod || !digestReviewRequested);
  const digestMode = digestRequested && !staleDigestPeriod;
  const discoverSourceId =
    view === "discover" && !digestMode
      ? readSourceId(url.searchParams.get("source"))
      : null;
  const normalizedSimilarSeeds: NormalizedSimilarSeeds =
    view === "discover" && !digestMode
      ? readUrlSimilarSeeds(url.searchParams)
      : {
          similarToReads: [],
          similarToCandidates: [],
          notSimilarToReads: [],
          notSimilarToCandidates: [],
          similarToList: null,
          similarToFavorites: false,
        };
  const rawSimilarToRead = normalizedSimilarSeeds.similarToReads[0] ?? null;
  const rawSimilarToCandidate =
    normalizedSimilarSeeds.similarToCandidates[0] ?? null;
  const rawSimilarToList = normalizedSimilarSeeds.similarToList;
  const rawSimilarToFavorites = normalizedSimilarSeeds.similarToFavorites;
  const hasSimilarAnchor = hasAnySimilarSeeds(normalizedSimilarSeeds);
  const hasMultiSimilar = isMultiSeedSimilar(normalizedSimilarSeeds);
  const supportsViewFilters = (view === "discover" && !digestMode) || view === "saved";
  const searchQuery = supportsViewFilters
    ? (url.searchParams.get("q")?.trim() ?? "").slice(0, MAX_URL_SEARCH_QUERY_LENGTH)
    : "";
  const searchMode: SearchMode =
    supportsViewFilters && !hasSimilarAnchor
      ? readSearchMode(url.searchParams.get("search_mode"))
      : "literal";
  const genres = supportsViewFilters ? readIncludeGenres(url.searchParams) : [];
  const genre = genres[0] ?? "";
  const rawDiscoverSort: DiscoverSort =
    view === "discover" && !digestMode
      ? normalizeDiscoverSort(url.searchParams.get("sort"))
      : "score";
  const discoverSort: DiscoverSort =
    rawDiscoverSort === "contrast" && hasSimilarAnchor
      ? "score"
      : rawDiscoverSort;
  const shortlistSort: ShortlistSort =
    view === "saved"
      ? normalizeShortlistSort(url.searchParams.get("sort"))
      : "score";
  const excludeGenres = supportsViewFilters
    ? readExcludeGenres(url.searchParams)
    : [];
  const { publishedAfter, publishedBefore } = supportsViewFilters
    ? normalizePublicationYearBounds(
        url.searchParams.get("published_after"),
        url.searchParams.get("published_before"),
      )
    : { publishedAfter: null, publishedBefore: null };
  const releaseStatus: ReleaseStatus = supportsViewFilters
    ? readReleaseStatus(url.searchParams.get("release_status"))
    : "all";
  const seriesMode: SeriesMode = supportsViewFilters
    ? readSeriesMode(url.searchParams.get("series"))
    : "all";
  const authorFamiliarity: AuthorFamiliarity = supportsViewFilters
    ? readAuthorFamiliarity(url.searchParams.get("author_familiarity"))
    : "all";
  const length: BookLengthBucket = supportsViewFilters
    ? normalizeBookLength(url.searchParams.get("length"))
    : "";
  const award = supportsViewFilters
    ? (url.searchParams.get("award")?.trim() ?? "").slice(0, MAX_AWARD_NAME_LENGTH)
    : "";
  const honorLevel: HonorLevelFilter = supportsViewFilters
    ? normalizeHonorLevelFilter(url.searchParams.get("honor_level"))
    : "";
  const tagFilters =
    view === "saved"
      ? readTagFilters(url.searchParams)
      : { tags: [], excludeTags: [] };
  const tags = tagFilters.tags;
  const excludeTags = tagFilters.excludeTags;
  const tag = tags[0] ?? "";
  const ownedOnly =
    view === "saved"
      ? parseOwnedFlagQuery(url.searchParams.get("owned_only"))
      : false;
  const bookFormat: BookFormatFilter =
    view === "saved"
      ? normalizeBookFormatFilter(url.searchParams.get("book_format"))
      : "";
  const challengeFilter: ShortlistChallengeFilter =
    view === "saved"
      ? normalizeShortlistChallengeFilter(url.searchParams.get("challenge"))
      : "";
  const onLoanOnly =
    view === "saved"
      ? parseOnLoanFlagQuery(url.searchParams.get("on_loan_only"))
      : false;
  const onHoldOnly =
    view === "saved"
      ? parseOnHoldFlagQuery(url.searchParams.get("on_hold_only"))
      : false;
  const rawMoodValues = supportsViewFilters
    ? typeof url.searchParams.getAll === "function"
      ? url.searchParams.getAll("mood")
      : (() => {
          const single = url.searchParams.get("mood");
          return single ? [single] : [];
        })()
    : [];
  const moods: BookMood[] = supportsViewFilters
    ? normalizeMoods(
        rawMoodValues.flatMap((entry) => entry.split(",")),
      )
    : [];
  const pace: BookPaceFilter = supportsViewFilters
    ? normalizePaceFilter(url.searchParams.get("pace"))
    : "";
  const moodStrictness: MoodStrictness = supportsViewFilters
    ? normalizeMoodStrictness(url.searchParams.get("mood_strictness"))
    : DEFAULT_MOOD_STRICTNESS;
  const translatedOnly =
    supportsViewFilters &&
    url.searchParams.get("translated_only") === "true";
  const originalLanguage = supportsViewFilters
    ? (url.searchParams.get("original_language")?.trim() ?? "").slice(
        0,
        MAX_ORIGINAL_LANGUAGE_LENGTH,
      )
    : "";
  const country = supportsViewFilters
    ? (url.searchParams.get("country")?.trim() ?? "").slice(0, MAX_COUNTRY_LENGTH)
    : "";
  const publisher = supportsViewFilters
    ? (url.searchParams.get("publisher")?.trim() ?? "").slice(0, MAX_PUBLISHER_LENGTH)
    : "";
  const imprint = supportsViewFilters
    ? (url.searchParams.get("imprint")?.trim() ?? "").slice(0, MAX_IMPRINT_LENGTH)
    : "";
  const countryFamiliarity: CountryFamiliarity = supportsViewFilters
    ? readCountryFamiliarity(url.searchParams.get("country_familiarity"))
    : "all";
  const settingPlace = supportsViewFilters
    ? (url.searchParams.get("setting_place")?.trim() ?? "").slice(0, MAX_SETTING_FACET_LENGTH)
    : "";
  const settingPeriod = supportsViewFilters
    ? (url.searchParams.get("setting_period")?.trim() ?? "").slice(0, MAX_SETTING_FACET_LENGTH)
    : "";
  return {
    view,
    decisionFilter,
    digestMode,
    discoverSourceId,
    similarToRead: rawSimilarToRead,
    similarToCandidate: rawSimilarToCandidate,
    similarToList: rawSimilarToList,
    ...(rawSimilarToFavorites ? { similarToFavorites: true } : {}),
    ...(hasMultiSimilar && normalizedSimilarSeeds.similarToReads.length > 0
      ? { similarToReads: normalizedSimilarSeeds.similarToReads }
      : {}),
    ...(hasMultiSimilar && normalizedSimilarSeeds.similarToCandidates.length > 0
      ? { similarToCandidates: normalizedSimilarSeeds.similarToCandidates }
      : {}),
    ...(normalizedSimilarSeeds.notSimilarToReads.length > 0
      ? { notSimilarToReads: normalizedSimilarSeeds.notSimilarToReads }
      : {}),
    ...(normalizedSimilarSeeds.notSimilarToCandidates.length > 0
      ? { notSimilarToCandidates: normalizedSimilarSeeds.notSimilarToCandidates }
      : {}),
    ...(searchQuery ? { searchQuery } : {}),
    ...(searchMode === "semantic" ? { searchMode } : {}),
    ...(genre ? { genre } : {}),
    ...(genres.length > 0 ? { genres } : {}),
    ...(discoverSort !== "score" ? { discoverSort } : {}),
    ...(shortlistSort !== "score" ? { shortlistSort } : {}),
    ...(excludeGenres.length > 0 ? { excludeGenres } : {}),
    ...(publishedAfter !== null ? { publishedAfter } : {}),
    ...(publishedBefore !== null ? { publishedBefore } : {}),
    ...(releaseStatus !== "all" ? { releaseStatus } : {}),
    ...(seriesMode !== "all" ? { seriesMode } : {}),
    ...(authorFamiliarity !== "all" ? { authorFamiliarity } : {}),
    ...(length ? { length } : {}),
    ...(award ? { award } : {}),
    ...(honorLevel ? { honorLevel } : {}),
    ...(tag ? { tag } : {}),
    ...(tags.length > 0 ? { tags } : {}),
    ...(excludeTags.length > 0 ? { excludeTags } : {}),
    ...(ownedOnly ? { ownedOnly } : {}),
    ...(bookFormat ? { bookFormat } : {}),
    ...(challengeFilter ? { challengeFilter } : {}),
    ...(onLoanOnly ? { onLoanOnly } : {}),
    ...(onHoldOnly ? { onHoldOnly } : {}),
    ...(moods.length > 0 ? { moods } : {}),
    ...(pace ? { pace } : {}),
    ...(moodStrictness !== DEFAULT_MOOD_STRICTNESS ? { moodStrictness } : {}),
    ...(translatedOnly ? { translatedOnly } : {}),
    ...(originalLanguage ? { originalLanguage } : {}),
    ...(country ? { country } : {}),
    ...(publisher ? { publisher } : {}),
    ...(imprint ? { imprint } : {}),
    ...(countryFamiliarity !== "all" ? { countryFamiliarity } : {}),
    ...(settingPlace ? { settingPlace } : {}),
    ...(settingPeriod ? { settingPeriod } : {}),
  };
}

export function buildViewUrl(
  currentUrl: UrlLike,
  next: {
    view: View;
    decisionFilter?: DecisionFilter;
    digestMode?: boolean;
    discoverSourceId?: number | null;
    similarToRead?: number | null;
    similarToCandidate?: number | null;
    similarToList?: number | null;
    similarToFavorites?: boolean;
    similarToReads?: readonly number[];
    similarToCandidates?: readonly number[];
    notSimilarToReads?: readonly number[];
    notSimilarToCandidates?: readonly number[];
    searchQuery?: string;
    searchMode?: SearchMode;
    genre?: string;
    genres?: readonly string[];
    discoverSort?: DiscoverSort;
    shortlistSort?: ShortlistSort;
    excludeGenres?: readonly string[];
    publishedAfter?: number | null;
    publishedBefore?: number | null;
    releaseStatus?: ReleaseStatus;
    seriesMode?: SeriesMode;
    authorFamiliarity?: AuthorFamiliarity;
    length?: BookLengthBucket;
    award?: string;
    honorLevel?: HonorLevelFilter;
    tag?: string;
    tags?: readonly string[];
    excludeTags?: readonly string[];
    ownedOnly?: boolean;
    bookFormat?: BookFormatFilter;
    challengeFilter?: ShortlistChallengeFilter;
    onLoanOnly?: boolean;
    onHoldOnly?: boolean;
    moods?: readonly BookMood[];
    pace?: BookPaceFilter;
    moodStrictness?: MoodStrictness;
    translatedOnly?: boolean;
    originalLanguage?: string;
    country?: string;
    publisher?: string;
    imprint?: string;
    countryFamiliarity?: CountryFamiliarity;
    settingPlace?: string;
    settingPeriod?: string;
    clearDigestPeriod?: boolean;
  },
): URL {
  const url = new URL(currentUrl.href);
  const digestMode = Boolean(next.digestMode);
  if (next.view === "discover" && !digestMode) {
    url.searchParams.delete("view");
  } else {
    url.searchParams.set("view", next.view);
  }

  if (digestMode) {
    url.searchParams.set("digest", "1");
    const rawPeriod = url.searchParams.get("digest_period")?.trim() ?? "";
    if (next.clearDigestPeriod === true || !rawPeriod) {
      url.searchParams.delete("digest_period");
    } else if (url.searchParams.get("digest_period") !== rawPeriod) {
      url.searchParams.set("digest_period", rawPeriod);
    }
  } else {
    url.searchParams.delete("digest");
    if (next.clearDigestPeriod !== false) {
      url.searchParams.delete("digest_period");
    }
  }

  const filter = next.view === "decisions" ? (next.decisionFilter ?? "all") : "all";
  if (filter === "all") {
    url.searchParams.delete("filter");
  } else {
    url.searchParams.set("filter", filter);
  }

  const discoverSourceId =
    next.view === "discover" &&
    !digestMode &&
    typeof next.discoverSourceId === "number" &&
    Number.isSafeInteger(next.discoverSourceId) &&
    next.discoverSourceId > 0
      ? next.discoverSourceId
      : null;
  if (discoverSourceId !== null) {
    url.searchParams.set("source", String(discoverSourceId));
  } else {
    url.searchParams.delete("source");
  }

  const resolvedSimilar =
    next.view === "discover" && !digestMode
      ? resolveNormalizedSimilarSeeds({
          similarToRead: next.similarToRead,
          similarToCandidate: next.similarToCandidate,
          similarToList: next.similarToList,
          similarToFavorites: next.similarToFavorites,
          similarToReads: next.similarToReads,
          similarToCandidates: next.similarToCandidates,
          notSimilarToReads: next.notSimilarToReads,
          notSimilarToCandidates: next.notSimilarToCandidates,
        })
      : {
          similarToReads: [],
          similarToCandidates: [],
          notSimilarToReads: [],
          notSimilarToCandidates: [],
          similarToList: null,
          similarToFavorites: false,
        };
  const similarToRead = resolvedSimilar.similarToReads[0] ?? null;
  const similarToCandidate = resolvedSimilar.similarToCandidates[0] ?? null;
  const similarToList = resolvedSimilar.similarToList;
  const similarToFavorites = resolvedSimilar.similarToFavorites;
  url.searchParams.delete("similar_to_read");
  url.searchParams.delete("similar_to_candidate");
  url.searchParams.delete("similar_to_list");
  url.searchParams.delete("similar_to_favorites");
  url.searchParams.delete("not_similar_to_read");
  url.searchParams.delete("not_similar_to_candidate");
  if (similarToFavorites) {
    url.searchParams.set("similar_to_favorites", "1");
  } else if (similarToList !== null) {
    url.searchParams.set("similar_to_list", String(similarToList));
  } else {
    for (const readId of resolvedSimilar.similarToReads) {
      url.searchParams.append("similar_to_read", String(readId));
    }
    for (const candidateId of resolvedSimilar.similarToCandidates) {
      url.searchParams.append("similar_to_candidate", String(candidateId));
    }
    for (const readId of resolvedSimilar.notSimilarToReads) {
      url.searchParams.append("not_similar_to_read", String(readId));
    }
    for (const candidateId of resolvedSimilar.notSimilarToCandidates) {
      url.searchParams.append("not_similar_to_candidate", String(candidateId));
    }
  }

  url.searchParams.delete("q");
  url.searchParams.delete("search_mode");
  url.searchParams.delete("genre");
  url.searchParams.delete("sort");
  url.searchParams.delete("exclude_genre");
  url.searchParams.delete("published_after");
  url.searchParams.delete("published_before");
  url.searchParams.delete("release_status");
  url.searchParams.delete("series");
  url.searchParams.delete("author_familiarity");
  url.searchParams.delete("length");
  url.searchParams.delete("award");
  url.searchParams.delete("honor_level");
  url.searchParams.delete("tag");
  url.searchParams.delete("exclude_tag");
  url.searchParams.delete("owned_only");
  url.searchParams.delete("book_format");
  url.searchParams.delete("challenge");
  url.searchParams.delete("on_loan_only");
  url.searchParams.delete("on_hold_only");
  url.searchParams.delete("mood");
  url.searchParams.delete("pace");
  url.searchParams.delete("mood_strictness");
  url.searchParams.delete("check_isbn");
  url.searchParams.delete("check_q");
  if ((next.view === "discover" && !digestMode) || next.view === "saved") {
    const normalizedSearch = (next.searchQuery ?? "")
      .trim()
      .slice(0, MAX_URL_SEARCH_QUERY_LENGTH);
    if (normalizedSearch) {
      url.searchParams.set("q", normalizedSearch);
    }
    const normalizedSearchMode =
      similarToRead === null &&
      similarToCandidate === null &&
      similarToList === null &&
      !similarToFavorites
        ? readSearchMode(next.searchMode)
        : "literal";
    if (normalizedSearchMode === "semantic") {
      url.searchParams.set("search_mode", "semantic");
    }
    for (const genre of resolveIncludeGenres(next.genres, next.genre)) {
      url.searchParams.append("genre", genre);
    }
    if (next.view === "discover" && !digestMode) {
      const normalizedDiscoverSort = normalizeDiscoverSort(next.discoverSort);
      if (normalizedDiscoverSort !== "score") {
        url.searchParams.set("sort", normalizedDiscoverSort);
      }
    } else if (next.view === "saved") {
      const normalizedSort = normalizeShortlistSort(next.shortlistSort);
      if (normalizedSort !== "score") {
        url.searchParams.set("sort", normalizedSort);
      }
    }
    for (const genre of normalizeExcludeGenres(next.excludeGenres)) {
      url.searchParams.append("exclude_genre", genre);
    }
    const { publishedAfter, publishedBefore } = normalizePublicationYearBounds(
      next.publishedAfter,
      next.publishedBefore,
    );
    if (publishedAfter !== null) {
      url.searchParams.set("published_after", String(publishedAfter));
    }
    if (publishedBefore !== null) {
      url.searchParams.set("published_before", String(publishedBefore));
    }
    const normalizedReleaseStatus = readReleaseStatus(next.releaseStatus);
    if (normalizedReleaseStatus !== "all") {
      url.searchParams.set("release_status", normalizedReleaseStatus);
    }
    const normalizedSeriesMode = readSeriesMode(next.seriesMode);
    if (normalizedSeriesMode !== "all") {
      url.searchParams.set("series", normalizedSeriesMode);
    }
    const normalizedAuthorFamiliarity = readAuthorFamiliarity(
      next.authorFamiliarity,
    );
    if (normalizedAuthorFamiliarity !== "all") {
      url.searchParams.set("author_familiarity", normalizedAuthorFamiliarity);
    }
    const normalizedLength = normalizeBookLength(next.length);
    if (normalizedLength) {
      url.searchParams.set("length", normalizedLength);
    }
    const normalizedAward = (next.award ?? "")
      .trim()
      .slice(0, MAX_AWARD_NAME_LENGTH);
    if (normalizedAward) {
      url.searchParams.set("award", normalizedAward);
    }
    const normalizedHonorLevel = normalizeHonorLevelFilter(next.honorLevel);
    if (normalizedHonorLevel) {
      url.searchParams.set("honor_level", normalizedHonorLevel);
    }
    if (next.view === "saved") {
      const normalizedTagFilters = normalizePersonalTagFilterLists(
        next.tags !== undefined ? next.tags : next.tag ? [next.tag] : [],
        next.excludeTags,
      );
      for (const includedTag of normalizedTagFilters.tags) {
        url.searchParams.append("tag", includedTag);
      }
      for (const excludedTag of normalizedTagFilters.excludeTags) {
        url.searchParams.append("exclude_tag", excludedTag);
      }
      if (next.ownedOnly) {
        url.searchParams.set("owned_only", "1");
      }
      const normalizedBookFormat = normalizeBookFormatFilter(next.bookFormat);
      if (normalizedBookFormat) {
        url.searchParams.set("book_format", normalizedBookFormat);
      }
      const normalizedChallengeFilter = normalizeShortlistChallengeFilter(
        next.challengeFilter,
      );
      if (normalizedChallengeFilter) {
        url.searchParams.set("challenge", normalizedChallengeFilter);
      }
      if (next.onLoanOnly) {
        url.searchParams.set("on_loan_only", "1");
      }
      if (next.onHoldOnly) {
        url.searchParams.set("on_hold_only", "1");
      }
    }
    for (const mood of normalizeMoods(next.moods)) {
      url.searchParams.append("mood", mood);
    }
    const normalizedPace = normalizePaceFilter(next.pace);
    if (normalizedPace) {
      url.searchParams.set("pace", normalizedPace);
    }
    const normalizedMoodStrictness = normalizeMoodStrictness(
      next.moodStrictness,
    );
    if (normalizedMoodStrictness !== DEFAULT_MOOD_STRICTNESS) {
      url.searchParams.set("mood_strictness", normalizedMoodStrictness);
    }
  }
  for (const name of [
    "translated_only",
    "original_language",
    "country",
    "publisher",
    "imprint",
    "country_familiarity",
    "setting_place",
    "setting_period",
  ]) {
    url.searchParams.delete(name);
  }
  if (next.view === "saved" || (next.view === "discover" && !digestMode)) {
    if (next.translatedOnly) url.searchParams.set("translated_only", "true");
    const originalLanguage = next.originalLanguage?.trim();
    if (originalLanguage) {
      url.searchParams.set("original_language", originalLanguage);
    }
    const country = next.country?.trim();
    if (country) url.searchParams.set("country", country);
    const publisher = next.publisher?.trim();
    if (publisher) url.searchParams.set("publisher", publisher);
    const imprint = next.imprint?.trim();
    if (imprint) url.searchParams.set("imprint", imprint);
    const normalizedCountryFamiliarity = readCountryFamiliarity(
      next.countryFamiliarity,
    );
    if (normalizedCountryFamiliarity !== "all") {
      url.searchParams.set("country_familiarity", normalizedCountryFamiliarity);
    }
    const settingPlace = next.settingPlace?.trim();
    if (settingPlace) url.searchParams.set("setting_place", settingPlace);
    const settingPeriod = next.settingPeriod?.trim();
    if (settingPeriod) url.searchParams.set("setting_period", settingPeriod);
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

export function normalizeHydratedSlices(
  hydrated?: Partial<HydratedOverviewSlices> | null,
): HydratedOverviewSlices {
  if (!hydrated || typeof hydrated !== "object") {
    return {
      discover: true,
      saved: true,
      decisions: true,
      history: true,
    };
  }
  return {
    discover: hydrated.discover === true,
    saved: hydrated.saved === true,
    decisions: hydrated.decisions === true,
    history: hydrated.history === true,
  };
}

export function resolveNeededHydrationTarget(params: {
  activeView: View;
  decisionFilter: DecisionFilter;
  hydrated: HydratedOverviewSlices;
  restoreFenced?: boolean;
  digestRequested?: boolean;
}): HydrationTarget | null {
  if (params.restoreFenced) return null;
  if (
    params.activeView === "discover" &&
    !params.digestRequested &&
    !params.hydrated.discover
  ) {
    return "discover";
  }
  if (params.activeView === "saved" && !params.hydrated.saved) {
    return "saved";
  }
  if (
    params.activeView === "decisions" &&
    params.decisionFilter !== "read" &&
    !params.hydrated.decisions
  ) {
    return "decisions";
  }
  if (params.activeView === "settings" && !params.hydrated.history) {
    return "settings";
  }
  return null;
}

export function buildActiveWorkspaceReloadUrl(params: {
  baseUrl: UrlLike;
  activeView: View;
  decisionFilter: DecisionFilter;
  digestMode: boolean;
  discoverSourceId?: number | null;
  similarToRead?: number | null;
  similarToCandidate?: number | null;
  similarToList?: number | null;
  similarToFavorites?: boolean;
  similarToReads?: readonly number[];
  similarToCandidates?: readonly number[];
  notSimilarToReads?: readonly number[];
  notSimilarToCandidates?: readonly number[];
  searchQuery?: string;
  genre?: string;
  genres?: readonly string[];
  discoverSort?: DiscoverSort;
  shortlistSort?: ShortlistSort;
  excludeGenres?: readonly string[];
  publishedAfter?: number | null;
  publishedBefore?: number | null;
  releaseStatus?: ReleaseStatus;
  award?: string;
  honorLevel?: HonorLevelFilter;
  seriesMode?: SeriesMode;
  authorFamiliarity?: AuthorFamiliarity;
  length?: BookLengthBucket;
  tag?: string;
  tags?: readonly string[];
  excludeTags?: readonly string[];
  ownedOnly?: boolean;
  bookFormat?: BookFormatFilter;
  challengeFilter?: ShortlistChallengeFilter;
  onLoanOnly?: boolean;
  onHoldOnly?: boolean;
  moods?: readonly BookMood[];
  pace?: BookPaceFilter;
  moodStrictness?: MoodStrictness;
  translatedOnly?: boolean;
  originalLanguage?: string;
  country?: string;
  publisher?: string;
  imprint?: string;
  countryFamiliarity?: CountryFamiliarity;
  settingPlace?: string;
  settingPeriod?: string;
  preserveDigestPeriod?: boolean;
}): URL {
  return buildViewUrl(params.baseUrl, {
    view: params.activeView,
    decisionFilter: params.decisionFilter,
    digestMode: params.digestMode,
    discoverSourceId: params.discoverSourceId,
    similarToRead: params.similarToRead,
    similarToCandidate: params.similarToCandidate,
    similarToList: params.similarToList,
    similarToFavorites: params.similarToFavorites,
    similarToReads: params.similarToReads,
    similarToCandidates: params.similarToCandidates,
    notSimilarToReads: params.notSimilarToReads,
    notSimilarToCandidates: params.notSimilarToCandidates,
    searchQuery: params.searchQuery,
    genre: params.genre,
    genres: params.genres,
    discoverSort: params.discoverSort,
    shortlistSort: params.shortlistSort,
    excludeGenres: params.excludeGenres,
    publishedAfter: params.publishedAfter,
    publishedBefore: params.publishedBefore,
    releaseStatus: params.releaseStatus,
    award: params.award,
    honorLevel: params.honorLevel,
    seriesMode: params.seriesMode,
    authorFamiliarity: params.authorFamiliarity,
    length: params.length,
    tag: params.tag,
    tags: params.tags,
    excludeTags: params.excludeTags,
    ownedOnly: params.ownedOnly,
    bookFormat: params.bookFormat,
    challengeFilter: params.challengeFilter,
    onLoanOnly: params.onLoanOnly,
    onHoldOnly: params.onHoldOnly,
    moods: params.moods,
    pace: params.pace,
    moodStrictness: params.moodStrictness,
    translatedOnly: params.translatedOnly,
    originalLanguage: params.originalLanguage,
    country: params.country,
    publisher: params.publisher,
    imprint: params.imprint,
    countryFamiliarity: params.countryFamiliarity,
    settingPlace: params.settingPlace,
    settingPeriod: params.settingPeriod,
    clearDigestPeriod: !params.preserveDigestPeriod,
  });
}

export function shouldNavigateForWorkspaceReload(params: {
  routedUrl: UrlLike;
  shallowUrl?: UrlLike | null;
  targetUrl: UrlLike;
}): boolean {
  if (params.shallowUrl) return true;
  return !isSameNavigationUrl(params.routedUrl, params.targetUrl);
}

export type UrlViewEvaluationMeta = {
  viewChanged: boolean;
  source: "sync" | "navigate";
};

export type UrlNavigationControllerOptions = {
  getState: () => UrlViewState;
  setState: (patch: Partial<UrlViewState>) => void;
  getDigestReviewRequested: () => boolean;
  getCurrentLocationUrl: () => URL | null;
  pushUrl: (url: URL) => void;
  scrollToTop?: () => void;
  onViewEvaluated?: (view: View, meta?: UrlViewEvaluationMeta) => void;
  onResetDiscoverFilters?: () => void;
  onViewChange?: (nextView: View, previousView: View) => void;
  onResetDecisionPagination?: () => void;
  onClearDecisionsError?: () => void;
  onExitDigestMode?: () => void;
  onRequestReadingHistoryLoad?: (meta?: { clearError?: boolean }) => void;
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
      const viewChanged = previous.view !== nextUrlState.view;

      options.onViewEvaluated?.(nextUrlState.view, {
        viewChanged,
        source: "sync",
      });
      if (viewChanged) {
        options.setState({ view: nextUrlState.view });
        options.onViewChange?.(nextUrlState.view, previous.view);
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
      if ((previous.discoverSourceId ?? null) !== nextUrlState.discoverSourceId) {
        options.setState({ discoverSourceId: nextUrlState.discoverSourceId });
      }
      const prevSimilar = resolveNormalizedSimilarSeeds(previous);
      const nextSimilar = resolveNormalizedSimilarSeeds(nextUrlState);
      const sameIdList = (a: readonly number[], b: readonly number[]) =>
        a.length === b.length && a.every((v, idx) => v === b[idx]);
      if (
        (previous.similarToRead ?? null) !== nextUrlState.similarToRead ||
        !sameIdList(prevSimilar.similarToReads, nextSimilar.similarToReads)
      ) {
        options.setState({
          similarToRead: nextUrlState.similarToRead,
          ...(previous.similarToReads !== undefined ||
          isMultiSeedSimilar(nextSimilar)
            ? { similarToReads: nextSimilar.similarToReads }
            : {}),
        });
      }
      if (
        (previous.similarToCandidate ?? null) !==
          nextUrlState.similarToCandidate ||
        !sameIdList(
          prevSimilar.similarToCandidates,
          nextSimilar.similarToCandidates,
        )
      ) {
        options.setState({
          similarToCandidate: nextUrlState.similarToCandidate,
          ...(previous.similarToCandidates !== undefined ||
          isMultiSeedSimilar(nextSimilar)
            ? { similarToCandidates: nextSimilar.similarToCandidates }
            : {}),
        });
      }
      if (
        !sameIdList(prevSimilar.notSimilarToReads, nextSimilar.notSimilarToReads)
      ) {
        options.setState({
          ...(previous.notSimilarToReads !== undefined ||
          nextSimilar.notSimilarToReads.length > 0
            ? { notSimilarToReads: nextSimilar.notSimilarToReads }
            : {}),
        });
      }
      if (
        !sameIdList(
          prevSimilar.notSimilarToCandidates,
          nextSimilar.notSimilarToCandidates,
        )
      ) {
        options.setState({
          ...(previous.notSimilarToCandidates !== undefined ||
          nextSimilar.notSimilarToCandidates.length > 0
            ? { notSimilarToCandidates: nextSimilar.notSimilarToCandidates }
            : {}),
        });
      }
      if ((previous.similarToList ?? null) !== nextUrlState.similarToList) {
        options.setState({ similarToList: nextUrlState.similarToList });
      }
      const nextSimilarToFavorites = nextUrlState.similarToFavorites === true;
      if (Boolean(previous.similarToFavorites) !== nextSimilarToFavorites) {
        options.setState({ similarToFavorites: nextSimilarToFavorites });
      }
      const nextSearchQuery = nextUrlState.searchQuery ?? "";
      const nextGenres = nextUrlState.genres ?? (nextUrlState.genre ? [nextUrlState.genre] : []);
      const nextGenre = nextGenres[0] ?? "";
      const nextDiscoverSort = normalizeDiscoverSort(nextUrlState.discoverSort);
      const nextShortlistSort = normalizeShortlistSort(nextUrlState.shortlistSort);
      const nextExcludedGenres = nextUrlState.excludeGenres ?? [];
      const nextPublishedAfter = nextUrlState.publishedAfter ?? null;
      const nextPublishedBefore = nextUrlState.publishedBefore ?? null;
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousSearch = (
          previous.discoverSearch ??
          previous.searchQuery ??
          ""
        ).trim();
        if (previousSearch !== nextSearchQuery) {
          options.setState({
            discoverSearch: nextSearchQuery,
            searchQuery: nextSearchQuery,
          });
        }
        const previousGenres = resolveIncludeGenres(
          previous.discoverGenres ?? previous.genres,
          previous.discoverGenre ?? previous.genre,
        );
        if (!areGenreListsEqual(previousGenres, nextGenres)) {
          options.setState({
            discoverGenres: nextGenres,
            genres: nextGenres,
            discoverGenre: nextGenre,
            genre: nextGenre,
          });
        }
        const previousDiscoverSort = normalizeDiscoverSort(previous.discoverSort);
        if (previousDiscoverSort !== nextDiscoverSort) {
          options.setState({ discoverSort: nextDiscoverSort });
        }
        const previousExcluded =
          previous.discoverExcludedGenres ?? previous.excludeGenres ?? [];
        if (!areGenreListsEqual(previousExcluded, nextExcludedGenres)) {
          options.setState({
            discoverExcludedGenres: nextExcludedGenres,
            excludeGenres: nextExcludedGenres,
          });
        }
        const prevAfter =
          previous.discoverPublishedAfter ?? previous.publishedAfter ?? null;
        const prevBefore =
          previous.discoverPublishedBefore ?? previous.publishedBefore ?? null;
        if (
          prevAfter !== nextPublishedAfter ||
          prevBefore !== nextPublishedBefore
        ) {
          options.setState({
            discoverPublishedAfter: nextPublishedAfter,
            discoverPublishedBefore: nextPublishedBefore,
            publishedAfter: nextPublishedAfter,
            publishedBefore: nextPublishedBefore,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousSearch = (
          previous.savedSearch ??
          previous.searchQuery ??
          ""
        ).trim();
        if (previousSearch !== nextSearchQuery) {
          options.setState({
            savedSearch: nextSearchQuery,
            searchQuery: nextSearchQuery,
          });
        }
        const previousGenres = resolveIncludeGenres(
          previous.savedGenres ?? previous.genres,
          previous.savedGenre ?? previous.genre,
        );
        if (!areGenreListsEqual(previousGenres, nextGenres)) {
          options.setState({
            savedGenres: nextGenres,
            genres: nextGenres,
            savedGenre: nextGenre,
            genre: nextGenre,
          });
        }
        const previousSort = normalizeShortlistSort(previous.shortlistSort);
        if (previousSort !== nextShortlistSort) {
          options.setState({ shortlistSort: nextShortlistSort });
        }
        const previousExcluded =
          previous.savedExcludedGenres ?? previous.excludeGenres ?? [];
        if (!areGenreListsEqual(previousExcluded, nextExcludedGenres)) {
          options.setState({
            savedExcludedGenres: nextExcludedGenres,
            excludeGenres: nextExcludedGenres,
          });
        }
        const prevAfter =
          previous.savedPublishedAfter ?? previous.publishedAfter ?? null;
        const prevBefore =
          previous.savedPublishedBefore ?? previous.publishedBefore ?? null;
        if (
          prevAfter !== nextPublishedAfter ||
          prevBefore !== nextPublishedBefore
        ) {
          options.setState({
            savedPublishedAfter: nextPublishedAfter,
            savedPublishedBefore: nextPublishedBefore,
            publishedAfter: nextPublishedAfter,
            publishedBefore: nextPublishedBefore,
          });
        }
      }
      const worldPrefix =
        nextUrlState.view === "saved"
          ? "saved"
          : nextUrlState.view === "discover" && !nextUrlState.digestMode
            ? "discover"
            : null;
      if (worldPrefix) {
        const translatedKey = `${worldPrefix}TranslatedOnly` as const;
        const languageKey = `${worldPrefix}OriginalLanguage` as const;
        const countryKey = `${worldPrefix}Country` as const;
        const publisherKey = `${worldPrefix}Publisher` as const;
        const imprintKey = `${worldPrefix}Imprint` as const;
        const settingPlaceKey = `${worldPrefix}SettingPlace` as const;
        const settingPeriodKey = `${worldPrefix}SettingPeriod` as const;
        const nextTranslatedOnly = Boolean(nextUrlState.translatedOnly);
        if (Boolean(previous[translatedKey]) !== nextTranslatedOnly) {
          options.setState({ [translatedKey]: nextTranslatedOnly });
        }
        // Compare trimmed so a trailing space survives while typing.
        const nextLanguage = nextUrlState.originalLanguage ?? "";
        if ((previous[languageKey] ?? "").trim() !== nextLanguage) {
          options.setState({ [languageKey]: nextLanguage });
        }
        const nextCountry = nextUrlState.country ?? "";
        if ((previous[countryKey] ?? "").trim() !== nextCountry) {
          options.setState({ [countryKey]: nextCountry });
        }
        const nextPublisher = nextUrlState.publisher ?? "";
        if ((previous[publisherKey] ?? "").trim() !== nextPublisher) {
          options.setState({ [publisherKey]: nextPublisher });
        }
        const nextImprint = nextUrlState.imprint ?? "";
        if ((previous[imprintKey] ?? "").trim() !== nextImprint) {
          options.setState({ [imprintKey]: nextImprint });
        }
        const nextSettingPlace = nextUrlState.settingPlace ?? "";
        if ((previous[settingPlaceKey] ?? "").trim() !== nextSettingPlace) {
          options.setState({ [settingPlaceKey]: nextSettingPlace });
        }
        const nextSettingPeriod = nextUrlState.settingPeriod ?? "";
        if ((previous[settingPeriodKey] ?? "").trim() !== nextSettingPeriod) {
          options.setState({ [settingPeriodKey]: nextSettingPeriod });
        }
      }
      const nextReleaseStatus = readReleaseStatus(nextUrlState.releaseStatus);
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousReleaseStatus = readReleaseStatus(
          previous.discoverReleaseStatus ?? previous.releaseStatus,
        );
        if (previousReleaseStatus !== nextReleaseStatus) {
          options.setState({
            discoverReleaseStatus: nextReleaseStatus,
            releaseStatus: nextReleaseStatus,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousReleaseStatus = readReleaseStatus(
          previous.savedReleaseStatus ?? previous.releaseStatus,
        );
        if (previousReleaseStatus !== nextReleaseStatus) {
          options.setState({
            savedReleaseStatus: nextReleaseStatus,
            releaseStatus: nextReleaseStatus,
          });
        }
      }
      const nextAward = nextUrlState.award ?? "";
      const nextHonorLevel = nextUrlState.honorLevel ?? "";
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        if ((previous.discoverAward ?? "") !== nextAward) {
          options.setState({ discoverAward: nextAward });
        }
        if ((previous.discoverHonorLevel ?? "") !== nextHonorLevel) {
          options.setState({ discoverHonorLevel: nextHonorLevel });
        }
      } else if (nextUrlState.view === "saved") {
        if ((previous.savedAward ?? "") !== nextAward) {
          options.setState({ savedAward: nextAward });
        }
        if ((previous.savedHonorLevel ?? "") !== nextHonorLevel) {
          options.setState({ savedHonorLevel: nextHonorLevel });
        }
      }
      const nextSeriesMode = readSeriesMode(nextUrlState.seriesMode);
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousSeriesMode = readSeriesMode(
          previous.discoverSeriesMode ?? previous.seriesMode,
        );
        if (previousSeriesMode !== nextSeriesMode) {
          options.setState({
            discoverSeriesMode: nextSeriesMode,
            seriesMode: nextSeriesMode,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousSeriesMode = readSeriesMode(
          previous.savedSeriesMode ?? previous.seriesMode,
        );
        if (previousSeriesMode !== nextSeriesMode) {
          options.setState({
            savedSeriesMode: nextSeriesMode,
            seriesMode: nextSeriesMode,
          });
        }
      }
      const nextAuthorFamiliarity = readAuthorFamiliarity(
        nextUrlState.authorFamiliarity,
      );
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousAuthorFamiliarity = readAuthorFamiliarity(
          previous.discoverAuthorFamiliarity ?? previous.authorFamiliarity,
        );
        if (previousAuthorFamiliarity !== nextAuthorFamiliarity) {
          options.setState({
            discoverAuthorFamiliarity: nextAuthorFamiliarity,
            authorFamiliarity: nextAuthorFamiliarity,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousAuthorFamiliarity = readAuthorFamiliarity(
          previous.savedAuthorFamiliarity ?? previous.authorFamiliarity,
        );
        if (previousAuthorFamiliarity !== nextAuthorFamiliarity) {
          options.setState({
            savedAuthorFamiliarity: nextAuthorFamiliarity,
            authorFamiliarity: nextAuthorFamiliarity,
          });
        }
      }
      const nextCountryFamiliarity = readCountryFamiliarity(
        nextUrlState.countryFamiliarity,
      );
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousCountryFamiliarity = readCountryFamiliarity(
          previous.discoverCountryFamiliarity ?? previous.countryFamiliarity,
        );
        if (previousCountryFamiliarity !== nextCountryFamiliarity) {
          options.setState({
            discoverCountryFamiliarity: nextCountryFamiliarity,
            countryFamiliarity: nextCountryFamiliarity,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousCountryFamiliarity = readCountryFamiliarity(
          previous.savedCountryFamiliarity ?? previous.countryFamiliarity,
        );
        if (previousCountryFamiliarity !== nextCountryFamiliarity) {
          options.setState({
            savedCountryFamiliarity: nextCountryFamiliarity,
            countryFamiliarity: nextCountryFamiliarity,
          });
        }
      }
      const nextTagFilters = normalizePersonalTagFilterLists(
        nextUrlState.tags ?? (nextUrlState.tag ? [nextUrlState.tag] : []),
        nextUrlState.excludeTags,
      );
      const nextTags = nextTagFilters.tags;
      const nextExcludeTags = nextTagFilters.excludeTags;
      const nextTag = nextTags[0] ?? "";
      const nextLength = normalizeBookLength(nextUrlState.length);
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousLength = normalizeBookLength(
          previous.discoverLength ?? previous.length,
        );
        if (previousLength !== nextLength) {
          options.setState({ discoverLength: nextLength, length: nextLength });
        }
      } else if (nextUrlState.view === "saved") {
        const previousLength = normalizeBookLength(
          previous.savedLength ?? previous.length,
        );
        if (previousLength !== nextLength) {
          options.setState({ savedLength: nextLength, length: nextLength });
        }
      }
      if (nextUrlState.view === "saved") {
        const previousTagFilters = normalizePersonalTagFilterLists(
          previous.savedTags ??
            previous.tags ??
            (previous.savedTag ?? previous.tag ? [previous.savedTag ?? previous.tag ?? ""] : []),
          previous.savedExcludeTags ?? previous.excludeTags,
        );
        if (
          !arePersonalTagListsEqual(previousTagFilters.tags, nextTags) ||
          !arePersonalTagListsEqual(
            previousTagFilters.excludeTags,
            nextExcludeTags,
          )
        ) {
          options.setState({
            savedTag: nextTag,
            tag: nextTag,
            savedTags: nextTags,
            tags: nextTags,
            savedExcludeTags: nextExcludeTags,
            excludeTags: nextExcludeTags,
          });
        }
        const nextOwnedOnly = Boolean(nextUrlState.ownedOnly);
        const previousOwnedOnly = Boolean(
          previous.savedOwnedOnly ?? previous.ownedOnly,
        );
        if (previousOwnedOnly !== nextOwnedOnly) {
          options.setState({
            savedOwnedOnly: nextOwnedOnly,
            ownedOnly: nextOwnedOnly,
          });
        }
        const nextBookFormat = normalizeBookFormatFilter(
          nextUrlState.bookFormat,
        );
        const previousBookFormat = normalizeBookFormatFilter(
          previous.savedBookFormat ?? previous.bookFormat,
        );
        if (previousBookFormat !== nextBookFormat) {
          options.setState({
            savedBookFormat: nextBookFormat,
            bookFormat: nextBookFormat,
          });
        }
        const nextChallengeFilter = normalizeShortlistChallengeFilter(
          nextUrlState.challengeFilter,
        );
        const previousChallengeFilter = normalizeShortlistChallengeFilter(
          previous.savedChallengeFilter ?? previous.challengeFilter,
        );
        if (previousChallengeFilter !== nextChallengeFilter) {
          options.setState({
            savedChallengeFilter: nextChallengeFilter,
            challengeFilter: nextChallengeFilter,
          });
        }
        const nextOnLoanOnly = Boolean(nextUrlState.onLoanOnly);
        const previousOnLoanOnly = Boolean(
          previous.savedOnLoanOnly ?? previous.onLoanOnly,
        );
        if (previousOnLoanOnly !== nextOnLoanOnly) {
          options.setState({
            savedOnLoanOnly: nextOnLoanOnly,
            onLoanOnly: nextOnLoanOnly,
          });
        }
        const nextOnHoldOnly = Boolean(nextUrlState.onHoldOnly);
        const previousOnHoldOnly = Boolean(
          previous.savedOnHoldOnly ?? previous.onHoldOnly,
        );
        if (previousOnHoldOnly !== nextOnHoldOnly) {
          options.setState({
            savedOnHoldOnly: nextOnHoldOnly,
            onHoldOnly: nextOnHoldOnly,
          });
        }
      }
      const nextMoods = normalizeMoods(nextUrlState.moods);
      const nextPace = normalizePaceFilter(nextUrlState.pace);
      const nextMoodStrictness = normalizeMoodStrictness(
        nextUrlState.moodStrictness,
      );
      if (nextUrlState.view === "discover" && !nextUrlState.digestMode) {
        const previousMoods = normalizeMoods(
          previous.discoverMoods ?? previous.moods,
        );
        const moodsChanged =
          previousMoods.length !== nextMoods.length ||
          previousMoods.some((mood, index) => mood !== nextMoods[index]);
        if (moodsChanged) {
          options.setState({
            discoverMoods: nextMoods,
            moods: nextMoods,
          });
        }
        const previousPace = normalizePaceFilter(
          previous.discoverPace ?? previous.pace,
        );
        if (previousPace !== nextPace) {
          options.setState({
            discoverPace: nextPace,
            pace: nextPace,
          });
        }
        const previousMoodStrictness = normalizeMoodStrictness(
          previous.discoverMoodStrictness ?? previous.moodStrictness,
        );
        if (previousMoodStrictness !== nextMoodStrictness) {
          options.setState({
            discoverMoodStrictness: nextMoodStrictness,
            moodStrictness: nextMoodStrictness,
          });
        }
      } else if (nextUrlState.view === "saved") {
        const previousMoods = normalizeMoods(
          previous.savedMoods ?? previous.moods,
        );
        const moodsChanged =
          previousMoods.length !== nextMoods.length ||
          previousMoods.some((mood, index) => mood !== nextMoods[index]);
        if (moodsChanged) {
          options.setState({
            savedMoods: nextMoods,
            moods: nextMoods,
          });
        }
        const previousPace = normalizePaceFilter(
          previous.savedPace ?? previous.pace,
        );
        if (previousPace !== nextPace) {
          options.setState({
            savedPace: nextPace,
            pace: nextPace,
          });
        }
        const previousMoodStrictness = normalizeMoodStrictness(
          previous.savedMoodStrictness ?? previous.moodStrictness,
        );
        if (previousMoodStrictness !== nextMoodStrictness) {
          options.setState({
            savedMoodStrictness: nextMoodStrictness,
            moodStrictness: nextMoodStrictness,
          });
        }
      }
    },

    selectDiscoverSource(nextSourceId: number | null) {
      const normalizedSourceId =
        typeof nextSourceId === "number" &&
        Number.isSafeInteger(nextSourceId) &&
        nextSourceId > 0
          ? nextSourceId
          : null;
      const current = options.getState();
      const viewChanged = current.view !== "discover";
      const exitingDigest = current.digestMode;
      const preservedSimilar =
        !viewChanged && !exitingDigest
          ? resolveNormalizedSimilarSeeds(current)
          : {
              similarToReads: [],
              similarToCandidates: [],
              notSimilarToReads: [],
              notSimilarToCandidates: [],
              similarToList: null,
              similarToFavorites: false,
            };
      const preservedSimilarToRead = preservedSimilar.similarToReads[0] ?? null;
      const preservedSimilarToCandidate =
        preservedSimilar.similarToCandidates[0] ?? null;
      const preservedSimilarToList = preservedSimilar.similarToList;
      const preservedSimilarToFavorites = preservedSimilar.similarToFavorites;
      const preservedSearch =
        !viewChanged && !exitingDigest
          ? (current.discoverSearch ?? current.searchQuery ?? "").trim()
          : "";
      const preservedGenres =
        !viewChanged && !exitingDigest
          ? resolveIncludeGenres(
              current.discoverGenres ?? current.genres,
              current.discoverGenre ?? current.genre,
            )
          : [];
      const preservedExcludedGenres =
        !viewChanged && !exitingDigest
          ? normalizeExcludeGenres(
              current.discoverExcludedGenres ?? current.excludeGenres,
            )
          : [];
      const preservedYears =
        !viewChanged && !exitingDigest
          ? normalizePublicationYearBounds(
              current.discoverPublishedAfter ?? current.publishedAfter,
              current.discoverPublishedBefore ?? current.publishedBefore,
            )
          : { publishedAfter: null, publishedBefore: null };
      const preservedReleaseStatus: ReleaseStatus =
        !viewChanged && !exitingDigest
          ? readReleaseStatus(
              current.discoverReleaseStatus ?? current.releaseStatus,
            )
          : "all";
      const preservedAward =
        !viewChanged && !exitingDigest ? (current.discoverAward ?? "") : "";
      const preservedHonorLevel =
        !viewChanged && !exitingDigest ? (current.discoverHonorLevel ?? "") : "";
      const keepWorld = !viewChanged && !exitingDigest;
      const preservedDiscoverSort: DiscoverSort =
        !viewChanged && !exitingDigest
          ? normalizeDiscoverSort(current.discoverSort)
          : "score";
      const preservedSeriesMode: SeriesMode =
        !viewChanged && !exitingDigest
          ? readSeriesMode(current.discoverSeriesMode ?? current.seriesMode)
          : "all";
      const preservedAuthorFamiliarity: AuthorFamiliarity =
        !viewChanged && !exitingDigest
          ? readAuthorFamiliarity(
              current.discoverAuthorFamiliarity ?? current.authorFamiliarity,
            )
          : "all";
      const preservedLength: BookLengthBucket =
        !viewChanged && !exitingDigest
          ? normalizeBookLength(current.discoverLength ?? current.length)
          : "";
      const preservedMoods: BookMood[] =
        !viewChanged && !exitingDigest
          ? normalizeMoods(current.discoverMoods ?? current.moods)
          : [];
      const preservedPace: BookPaceFilter =
        !viewChanged && !exitingDigest
          ? normalizePaceFilter(current.discoverPace ?? current.pace)
          : "";
      const preservedMoodStrictness: MoodStrictness =
        !viewChanged && !exitingDigest
          ? normalizeMoodStrictness(
              current.discoverMoodStrictness ?? current.moodStrictness,
            )
          : DEFAULT_MOOD_STRICTNESS;
      options.onViewEvaluated?.("discover", {
        viewChanged,
        source: "navigate",
      });
      if (viewChanged) {
        options.onResetDiscoverFilters?.();
      }
      options.setState({
        view: "discover",
        decisionFilter: "all",
        digestMode: false,
        discoverSourceId: normalizedSourceId,
        similarToRead: preservedSimilarToRead,
        similarToCandidate: preservedSimilarToCandidate,
        similarToList: preservedSimilarToList,
        ...(current.similarToFavorites !== undefined || preservedSimilarToFavorites
          ? { similarToFavorites: preservedSimilarToFavorites }
          : {}),
        ...(current.similarToReads !== undefined ||
        isMultiSeedSimilar(preservedSimilar)
          ? { similarToReads: preservedSimilar.similarToReads }
          : {}),
        ...(current.similarToCandidates !== undefined ||
        isMultiSeedSimilar(preservedSimilar)
          ? { similarToCandidates: preservedSimilar.similarToCandidates }
          : {}),
        ...(current.notSimilarToReads !== undefined ||
        preservedSimilar.notSimilarToReads.length > 0
          ? { notSimilarToReads: preservedSimilar.notSimilarToReads }
          : {}),
        ...(current.notSimilarToCandidates !== undefined ||
        preservedSimilar.notSimilarToCandidates.length > 0
          ? { notSimilarToCandidates: preservedSimilar.notSimilarToCandidates }
          : {}),
      });
      if (viewChanged) {
        options.onViewChange?.("discover", current.view);
      }
      if (exitingDigest) {
        options.onExitDigestMode?.();
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl) {
        const nextUrl = buildViewUrl(currentUrl, {
          view: "discover",
          decisionFilter: "all",
          digestMode: false,
          discoverSourceId: normalizedSourceId,
          similarToRead: preservedSimilarToRead,
          similarToCandidate: preservedSimilarToCandidate,
          similarToList: preservedSimilarToList,
          similarToFavorites: preservedSimilarToFavorites,
          similarToReads: preservedSimilar.similarToReads,
          similarToCandidates: preservedSimilar.similarToCandidates,
          notSimilarToReads: preservedSimilar.notSimilarToReads,
          notSimilarToCandidates: preservedSimilar.notSimilarToCandidates,
          searchQuery: preservedSearch,
          genres: preservedGenres,
          discoverSort: preservedDiscoverSort,
          excludeGenres: preservedExcludedGenres,
          publishedAfter: preservedYears.publishedAfter,
          publishedBefore: preservedYears.publishedBefore,
          releaseStatus: preservedReleaseStatus,
          award: preservedAward,
          honorLevel: preservedHonorLevel,
          seriesMode: preservedSeriesMode,
          authorFamiliarity: preservedAuthorFamiliarity,
          length: preservedLength,
          moods: preservedMoods,
          pace: preservedPace,
          moodStrictness: preservedMoodStrictness,
          translatedOnly: keepWorld && Boolean(current.discoverTranslatedOnly),
          originalLanguage: keepWorld ? current.discoverOriginalLanguage : "",
          country: keepWorld ? current.discoverCountry : "",
          publisher: keepWorld ? current.discoverPublisher : "",
          imprint: keepWorld ? current.discoverImprint : "",
          countryFamiliarity: keepWorld
            ? readCountryFamiliarity(
                current.discoverCountryFamiliarity ?? current.countryFamiliarity,
              )
            : "all",
          settingPlace: keepWorld ? current.discoverSettingPlace : "",
          settingPeriod: keepWorld ? current.discoverSettingPeriod : "",
          clearDigestPeriod: true,
        });
        if (!isSameNavigationUrl(currentUrl, nextUrl)) {
          options.pushUrl(nextUrl);
        }
        if (viewChanged) {
          options.scrollToTop?.();
        }
      }
    },

    selectDiscoverSimilar(next: DiscoverSimilarSelection | null) {
      if (next?.entityType === "favorites") {
        this.setDiscoverSimilarSeeds({ similarToFavorites: true });
        return;
      }
      const normalizedId =
        next &&
        typeof next.entityId === "number" &&
        Number.isSafeInteger(next.entityId) &&
        next.entityId > 0
          ? next.entityId
          : null;
      this.setDiscoverSimilarSeeds(
        normalizedId === null
          ? null
          : next?.entityType === "read"
            ? { similarToReads: [normalizedId] }
            : next?.entityType === "candidate"
              ? { similarToCandidates: [normalizedId] }
              : { similarToList: normalizedId },
      );
    },

    setDiscoverSimilarSeeds(next: DiscoverSimilarSeedPatch | null) {
      const normalized = next
        ? resolveNormalizedSimilarSeeds({
            similarToReads: next.similarToReads ?? [],
            similarToCandidates: next.similarToCandidates ?? [],
            notSimilarToReads: next.notSimilarToReads ?? [],
            notSimilarToCandidates: next.notSimilarToCandidates ?? [],
            similarToList: next.similarToList ?? null,
            similarToFavorites: next.similarToFavorites === true,
          })
        : {
            similarToReads: [],
            similarToCandidates: [],
            notSimilarToReads: [],
            notSimilarToCandidates: [],
            similarToList: null,
            similarToFavorites: false,
          };
      const nextSimilarToRead = normalized.similarToReads[0] ?? null;
      const nextSimilarToCandidate = normalized.similarToCandidates[0] ?? null;
      const nextSimilarToList = normalized.similarToList;
      const nextSimilarToFavorites = normalized.similarToFavorites;
      const current = options.getState();
      const viewChanged = current.view !== "discover";
      const exitingDigest = current.digestMode;
      const preservedSourceId =
        !viewChanged && !exitingDigest ? (current.discoverSourceId ?? null) : null;
      const preservedSearch =
        !viewChanged && !exitingDigest
          ? (current.discoverSearch ?? current.searchQuery ?? "").trim()
          : "";
      const preservedGenres =
        !viewChanged && !exitingDigest
          ? resolveIncludeGenres(
              current.discoverGenres ?? current.genres,
              current.discoverGenre ?? current.genre,
            )
          : [];
      const preservedExcludedGenres =
        !viewChanged && !exitingDigest
          ? normalizeExcludeGenres(
              current.discoverExcludedGenres ?? current.excludeGenres,
            )
          : [];
      const preservedYears =
        !viewChanged && !exitingDigest
          ? normalizePublicationYearBounds(
              current.discoverPublishedAfter ?? current.publishedAfter,
              current.discoverPublishedBefore ?? current.publishedBefore,
            )
          : { publishedAfter: null, publishedBefore: null };
      const preservedReleaseStatus: ReleaseStatus =
        !viewChanged && !exitingDigest
          ? readReleaseStatus(
              current.discoverReleaseStatus ?? current.releaseStatus,
            )
          : "all";
      const preservedAward =
        !viewChanged && !exitingDigest ? (current.discoverAward ?? "") : "";
      const preservedHonorLevel =
        !viewChanged && !exitingDigest ? (current.discoverHonorLevel ?? "") : "";
      const keepWorld = !viewChanged && !exitingDigest;
      const preservedDiscoverSort: DiscoverSort =
        !viewChanged && !exitingDigest
          ? normalizeDiscoverSort(current.discoverSort)
          : "score";
      const preservedSeriesMode: SeriesMode =
        !viewChanged && !exitingDigest
          ? readSeriesMode(current.discoverSeriesMode ?? current.seriesMode)
          : "all";
      const preservedAuthorFamiliarity: AuthorFamiliarity =
        !viewChanged && !exitingDigest
          ? readAuthorFamiliarity(
              current.discoverAuthorFamiliarity ?? current.authorFamiliarity,
            )
          : "all";
      const preservedLength: BookLengthBucket =
        !viewChanged && !exitingDigest
          ? normalizeBookLength(current.discoverLength ?? current.length)
          : "";
      const preservedMoods: BookMood[] =
        !viewChanged && !exitingDigest
          ? normalizeMoods(current.discoverMoods ?? current.moods)
          : [];
      const preservedPace: BookPaceFilter =
        !viewChanged && !exitingDigest
          ? normalizePaceFilter(current.discoverPace ?? current.pace)
          : "";
      const preservedMoodStrictness: MoodStrictness =
        !viewChanged && !exitingDigest
          ? normalizeMoodStrictness(
              current.discoverMoodStrictness ?? current.moodStrictness,
            )
          : DEFAULT_MOOD_STRICTNESS;
      options.onViewEvaluated?.("discover", {
        viewChanged,
        source: "navigate",
      });
      if (viewChanged) {
        options.onResetDiscoverFilters?.();
      }
      options.setState({
        view: "discover",
        decisionFilter: "all",
        digestMode: false,
        discoverSourceId: preservedSourceId,
        similarToRead: nextSimilarToRead,
        similarToCandidate: nextSimilarToCandidate,
        similarToList: nextSimilarToList,
        ...(current.similarToFavorites !== undefined || nextSimilarToFavorites
          ? { similarToFavorites: nextSimilarToFavorites }
          : {}),
        ...(current.similarToReads !== undefined || isMultiSeedSimilar(normalized)
          ? { similarToReads: normalized.similarToReads }
          : {}),
        ...(current.similarToCandidates !== undefined ||
        isMultiSeedSimilar(normalized)
          ? { similarToCandidates: normalized.similarToCandidates }
          : {}),
        ...(current.notSimilarToReads !== undefined ||
        normalized.notSimilarToReads.length > 0
          ? { notSimilarToReads: normalized.notSimilarToReads }
          : {}),
        ...(current.notSimilarToCandidates !== undefined ||
        normalized.notSimilarToCandidates.length > 0
          ? { notSimilarToCandidates: normalized.notSimilarToCandidates }
          : {}),
      });
      if (viewChanged) {
        options.onViewChange?.("discover", current.view);
      }
      if (exitingDigest) {
        options.onExitDigestMode?.();
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl) {
        const nextUrl = buildViewUrl(currentUrl, {
          view: "discover",
          decisionFilter: "all",
          digestMode: false,
          discoverSourceId: preservedSourceId,
          similarToRead: nextSimilarToRead,
          similarToCandidate: nextSimilarToCandidate,
          similarToList: nextSimilarToList,
          similarToFavorites: nextSimilarToFavorites,
          similarToReads: normalized.similarToReads,
          similarToCandidates: normalized.similarToCandidates,
          notSimilarToReads: normalized.notSimilarToReads,
          notSimilarToCandidates: normalized.notSimilarToCandidates,
          searchQuery: preservedSearch,
          genres: preservedGenres,
          discoverSort: preservedDiscoverSort,
          excludeGenres: preservedExcludedGenres,
          publishedAfter: preservedYears.publishedAfter,
          publishedBefore: preservedYears.publishedBefore,
          releaseStatus: preservedReleaseStatus,
          award: preservedAward,
          honorLevel: preservedHonorLevel,
          seriesMode: preservedSeriesMode,
          authorFamiliarity: preservedAuthorFamiliarity,
          length: preservedLength,
          moods: preservedMoods,
          pace: preservedPace,
          moodStrictness: preservedMoodStrictness,
          translatedOnly: keepWorld && Boolean(current.discoverTranslatedOnly),
          originalLanguage: keepWorld ? current.discoverOriginalLanguage : "",
          country: keepWorld ? current.discoverCountry : "",
          publisher: keepWorld ? current.discoverPublisher : "",
          imprint: keepWorld ? current.discoverImprint : "",
          countryFamiliarity: keepWorld
            ? readCountryFamiliarity(
                current.discoverCountryFamiliarity ?? current.countryFamiliarity,
              )
            : "all",
          settingPlace: keepWorld ? current.discoverSettingPlace : "",
          settingPeriod: keepWorld ? current.discoverSettingPeriod : "",
          clearDigestPeriod: true,
        });
        if (!isSameNavigationUrl(currentUrl, nextUrl)) {
          options.pushUrl(nextUrl);
        }
        if (viewChanged) {
          options.scrollToTop?.();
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
        options.onRequestReadingHistoryLoad?.({ clearError: filterChanged });
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl && current.view === "decisions") {
        const nextUrl = buildViewUrl(currentUrl, {
          view: "decisions",
          decisionFilter: nextFilter,
          digestMode: current.digestMode,
          clearDigestPeriod: !current.digestMode,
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
      const keepDigestMode = current.digestMode;

      options.onViewEvaluated?.(view, {
        viewChanged,
        source: "navigate",
      });
      options.setState({
        view,
        decisionFilter: targetFilter,
        digestMode: keepDigestMode,
      });
      if (viewChanged) {
        options.onViewChange?.(view, current.view);
      }
      if (view === "decisions") {
        options.onResetDecisionPagination?.();
        if (targetFilter === "read") {
          options.onRequestReadingHistoryLoad?.({ clearError: true });
        }
      }
      const currentUrl = options.getCurrentLocationUrl();
      if (currentUrl) {
        const nextUrl = buildViewUrl(currentUrl, {
          view,
          decisionFilter: targetFilter,
          digestMode: keepDigestMode,
          discoverSourceId:
            view === "discover" && !keepDigestMode
              ? (current.discoverSourceId ?? null)
              : null,
          similarToRead:
            view === "discover" && !keepDigestMode
              ? (current.similarToRead ?? null)
              : null,
          similarToCandidate:
            view === "discover" && !keepDigestMode
              ? (current.similarToCandidate ?? null)
              : null,
          similarToList:
            view === "discover" && !keepDigestMode
              ? (current.similarToList ?? null)
              : null,
          similarToFavorites:
            view === "discover" && !keepDigestMode
              ? Boolean(current.similarToFavorites)
              : false,
          similarToReads:
            view === "discover" && !keepDigestMode
              ? resolveNormalizedSimilarSeeds(current).similarToReads
              : [],
          similarToCandidates:
            view === "discover" && !keepDigestMode
              ? resolveNormalizedSimilarSeeds(current).similarToCandidates
              : [],
          notSimilarToReads:
            view === "discover" && !keepDigestMode
              ? resolveNormalizedSimilarSeeds(current).notSimilarToReads
              : [],
          notSimilarToCandidates:
            view === "discover" && !keepDigestMode
              ? resolveNormalizedSimilarSeeds(current).notSimilarToCandidates
              : [],
          searchQuery:
            view === "discover" && !keepDigestMode
              ? (current.discoverSearch ?? "")
              : view === "saved"
                ? (current.savedSearch ?? "")
                : "",
          genres:
            view === "discover" && !keepDigestMode
              ? resolveIncludeGenres(current.discoverGenres, current.discoverGenre)
              : view === "saved"
                ? resolveIncludeGenres(current.savedGenres, current.savedGenre)
                : [],
          discoverSort:
            view === "discover" && !keepDigestMode
              ? normalizeDiscoverSort(current.discoverSort)
              : "score",
          shortlistSort:
            view === "saved"
              ? normalizeShortlistSort(current.shortlistSort)
              : "score",
          excludeGenres:
            view === "discover" && !keepDigestMode
              ? (current.discoverExcludedGenres ?? [])
              : view === "saved"
                ? (current.savedExcludedGenres ?? [])
                : [],
          publishedAfter:
            view === "discover" && !keepDigestMode
              ? (current.discoverPublishedAfter ?? null)
              : view === "saved"
                ? (current.savedPublishedAfter ?? null)
                : null,
          publishedBefore:
            view === "discover" && !keepDigestMode
              ? (current.discoverPublishedBefore ?? null)
              : view === "saved"
                ? (current.savedPublishedBefore ?? null)
                : null,
          releaseStatus:
            view === "discover" && !keepDigestMode
              ? readReleaseStatus(current.discoverReleaseStatus)
              : view === "saved"
                ? readReleaseStatus(current.savedReleaseStatus)
                : "all",
          award:
            view === "discover" && !keepDigestMode
              ? (current.discoverAward ?? "")
              : view === "saved"
                ? (current.savedAward ?? "")
                : "",
          honorLevel:
            view === "discover" && !keepDigestMode
              ? (current.discoverHonorLevel ?? "")
              : view === "saved"
                ? (current.savedHonorLevel ?? "")
                : "",
          seriesMode:
            view === "discover" && !keepDigestMode
              ? readSeriesMode(current.discoverSeriesMode)
              : view === "saved"
                ? readSeriesMode(current.savedSeriesMode)
                : "all",
          authorFamiliarity:
            view === "discover" && !keepDigestMode
              ? readAuthorFamiliarity(current.discoverAuthorFamiliarity)
              : view === "saved"
                ? readAuthorFamiliarity(current.savedAuthorFamiliarity)
                : "all",
          length:
            view === "discover" && !keepDigestMode
              ? normalizeBookLength(current.discoverLength)
              : view === "saved"
                ? normalizeBookLength(current.savedLength)
                : "",
          tag:
            view === "saved"
              ? (current.savedTags?.[0] ?? current.savedTag ?? "")
              : "",
          tags:
            view === "saved"
              ? (current.savedTags ??
                (current.savedTag ? [current.savedTag] : []))
              : [],
          excludeTags: view === "saved" ? (current.savedExcludeTags ?? []) : [],
          ownedOnly: view === "saved" ? Boolean(current.savedOwnedOnly) : false,
          bookFormat:
            view === "saved"
              ? normalizeBookFormatFilter(current.savedBookFormat)
              : "",
          challengeFilter:
            view === "saved"
              ? normalizeShortlistChallengeFilter(current.savedChallengeFilter)
              : "",
          onLoanOnly:
            view === "saved" ? Boolean(current.savedOnLoanOnly) : false,
          onHoldOnly:
            view === "saved" ? Boolean(current.savedOnHoldOnly) : false,
          moods:
            view === "discover" && !keepDigestMode
              ? normalizeMoods(current.discoverMoods)
              : view === "saved"
                ? normalizeMoods(current.savedMoods)
                : [],
          pace:
            view === "discover" && !keepDigestMode
              ? normalizePaceFilter(current.discoverPace)
              : view === "saved"
                ? normalizePaceFilter(current.savedPace)
                : "",
          moodStrictness:
            view === "discover" && !keepDigestMode
              ? normalizeMoodStrictness(current.discoverMoodStrictness)
              : view === "saved"
                ? normalizeMoodStrictness(current.savedMoodStrictness)
                : DEFAULT_MOOD_STRICTNESS,
          translatedOnly: Boolean(
            view === "saved"
              ? current.savedTranslatedOnly
              : current.discoverTranslatedOnly,
          ),
          originalLanguage:
            view === "saved"
              ? current.savedOriginalLanguage
              : current.discoverOriginalLanguage,
          country:
            view === "saved" ? current.savedCountry : current.discoverCountry,
          publisher:
            view === "saved" ? current.savedPublisher : current.discoverPublisher,
          imprint:
            view === "saved" ? current.savedImprint : current.discoverImprint,
          countryFamiliarity:
            view === "discover" && !keepDigestMode
              ? readCountryFamiliarity(current.discoverCountryFamiliarity)
              : view === "saved"
                ? readCountryFamiliarity(current.savedCountryFamiliarity)
                : "all",
          settingPlace:
            view === "saved"
              ? current.savedSettingPlace
              : current.discoverSettingPlace,
          settingPeriod:
            view === "saved"
              ? current.savedSettingPeriod
              : current.discoverSettingPeriod,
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
      const viewChanged = current.view !== "discover";
      options.onViewEvaluated?.("discover", {
        viewChanged,
        source: "navigate",
      });
      options.setState({
        view: "discover",
        decisionFilter: "all",
        digestMode: false,
        discoverSourceId: null,
        similarToRead: null,
        similarToCandidate: null,
        similarToList: null,
        ...(current.similarToFavorites !== undefined
          ? { similarToFavorites: false }
          : {}),
        ...(current.similarToReads !== undefined ? { similarToReads: [] } : {}),
        ...(current.similarToCandidates !== undefined
          ? { similarToCandidates: [] }
          : {}),
        ...(current.notSimilarToReads !== undefined
          ? { notSimilarToReads: [] }
          : {}),
        ...(current.notSimilarToCandidates !== undefined
          ? { notSimilarToCandidates: [] }
          : {}),
        ...(current.discoverSearch !== undefined ? { discoverSearch: "" } : {}),
        ...(current.searchQuery !== undefined ? { searchQuery: "" } : {}),
        ...(current.discoverGenre !== undefined ? { discoverGenre: "" } : {}),
        ...(current.discoverGenres !== undefined ? { discoverGenres: [] } : {}),
        ...(current.genre !== undefined ? { genre: "" } : {}),
        ...(current.genres !== undefined ? { genres: [] } : {}),
        ...(current.discoverExcludedGenres !== undefined
          ? { discoverExcludedGenres: [] }
          : {}),
        ...(current.excludeGenres !== undefined ? { excludeGenres: [] } : {}),
        ...(current.discoverPublishedAfter !== undefined
          ? { discoverPublishedAfter: null }
          : {}),
        ...(current.discoverPublishedBefore !== undefined
          ? { discoverPublishedBefore: null }
          : {}),
        ...(current.publishedAfter !== undefined
          ? { publishedAfter: null }
          : {}),
        ...(current.publishedBefore !== undefined
          ? { publishedBefore: null }
          : {}),
        ...(current.discoverReleaseStatus !== undefined
          ? { discoverReleaseStatus: "all" }
          : {}),
        ...(current.releaseStatus !== undefined
          ? { releaseStatus: "all" }
          : {}),
        ...(current.discoverAward !== undefined ? { discoverAward: "" } : {}),
        ...(current.discoverHonorLevel !== undefined
          ? { discoverHonorLevel: "" }
          : {}),
        ...(current.discoverSort !== undefined
          ? { discoverSort: "score" }
          : {}),
        ...(current.discoverSeriesMode !== undefined
          ? { discoverSeriesMode: "all" }
          : {}),
        ...(current.seriesMode !== undefined ? { seriesMode: "all" } : {}),
        ...(current.discoverAuthorFamiliarity !== undefined
          ? { discoverAuthorFamiliarity: "all" }
          : {}),
        ...(current.authorFamiliarity !== undefined
          ? { authorFamiliarity: "all" }
          : {}),
        ...(current.discoverLength !== undefined ? { discoverLength: "" } : {}),
        ...(current.length !== undefined ? { length: "" } : {}),
        ...(current.discoverMoods !== undefined ? { discoverMoods: [] } : {}),
        ...(current.moods !== undefined ? { moods: [] } : {}),
        ...(current.discoverPace !== undefined ? { discoverPace: "" } : {}),
        ...(current.pace !== undefined ? { pace: "" } : {}),
        ...(current.discoverMoodStrictness !== undefined
          ? { discoverMoodStrictness: DEFAULT_MOOD_STRICTNESS }
          : {}),
        ...(current.moodStrictness !== undefined
          ? { moodStrictness: DEFAULT_MOOD_STRICTNESS }
          : {}),
        ...(current.discoverTranslatedOnly !== undefined
          ? { discoverTranslatedOnly: false }
          : {}),
        ...(current.discoverOriginalLanguage !== undefined
          ? { discoverOriginalLanguage: "" }
          : {}),
        ...(current.discoverCountry !== undefined ? { discoverCountry: "" } : {}),
        ...(current.discoverPublisher !== undefined ? { discoverPublisher: "" } : {}),
        ...(current.discoverImprint !== undefined ? { discoverImprint: "" } : {}),
        ...(current.discoverCountryFamiliarity !== undefined
          ? { discoverCountryFamiliarity: "all" }
          : {}),
        ...(current.countryFamiliarity !== undefined
          ? { countryFamiliarity: "all" }
          : {}),
      });
      options.onResetDiscoverFilters?.();
      if (viewChanged) {
        options.onViewChange?.("discover", current.view);
      }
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

export function appendPagedBooks<T extends { id: number }>(params: {
  current: readonly T[];
  incoming: readonly T[];
  offset: number;
  exclude?: readonly { id: number }[];
}): { items: T[]; nextOffset: number } {
  const incomingById = new Map<number, T>();
  for (const book of params.incoming) {
    if (!incomingById.has(book.id)) {
      incomingById.set(book.id, book);
    }
  }
  const seen = new Set<number>();
  if (params.exclude) {
    for (const book of params.exclude) {
      seen.add(book.id);
    }
  }
  const items: T[] = [];
  for (const book of params.current) {
    seen.add(book.id);
    const incomingMatch = incomingById.get(book.id);
    const existingStatus = (book as { status?: unknown }).status;
    const incomingStatus = incomingMatch
      ? (incomingMatch as { status?: unknown }).status
      : undefined;
    if (
      incomingMatch &&
      typeof existingStatus === "string" &&
      typeof incomingStatus === "string" &&
      existingStatus !== incomingStatus
    ) {
      items.push(incomingMatch);
    } else {
      items.push(book);
    }
  }
  for (const book of params.incoming) {
    if (seen.has(book.id)) continue;
    seen.add(book.id);
    items.push(book);
  }
  return {
    items,
    nextOffset: params.offset + params.incoming.length,
  };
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
    if (book.status !== "rejected" && book.status !== "maybe_later" && book.status !== "dnf") continue;
    seenDecisions.add(book.id);
    nextDecisions.push(book);
  }

  return {
    additionalDiscoverBooks: nextDiscover,
    additionalDecisionBooks: nextDecisions,
  };
}

export type RecommendationsStatus =
  | "recommended"
  | "saved"
  | "imported"
  | "all"
  | "decisions"
  | "rejected"
  | "maybe_later"
  | "waiting"
  | "dnf";

const SEED_RUN_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/;

export type PagedRecommendationsQuery = {
  status: RecommendationsStatus;
  limit: number;
  offset: number;
  seedRunId?: string;
  search?: string;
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
  ownedOnly?: boolean;
  bookFormat?: BookFormatFilter | string | null;
  challenge?: ShortlistChallengeFilter | string | null;
  award?: string;
  honorLevel?: HonorLevelFilter | string | null;
  translatedOnly?: boolean;
  originalLanguage?: string | null;
  country?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  countryFamiliarity?: CountryFamiliarity;
  settingPlace?: string | null;
  settingPeriod?: string | null;
  moods?: readonly BookMood[];
  pace?: BookPaceFilter;
  moodStrictness?: MoodStrictness;
  onLoanOnly?: boolean;
  onHoldOnly?: boolean;
  sort?: DiscoverSort;
};

export type PagedRecommendationsResult<T> = {
  items: T[];
  hasMore: boolean;
  recommendationRunId: string;
  similarAnchor?: SimilarAnchor | null;
  semanticSearch?: SemanticSearchMeta | null;
};

export type PagedRecommendationsOutcome<T> =
  | {
      status: "ready";
      items: T[];
      hasMore: boolean;
      recommendationRunId: string;
      similarAnchor?: SimilarAnchor | null;
      semanticSearch?: SemanticSearchMeta | null;
    }
  | { status: "aborted" }
  | { status: "stale" }
  | { status: "error"; message: string };

function isAbortError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    (error as { name?: unknown }).name === "AbortError"
  );
}

export function buildRecommendationsSearchParams(
  query: PagedRecommendationsQuery,
): URLSearchParams {
  const params = new URLSearchParams({
    status: query.status,
    limit: String(query.limit),
    offset: String(query.offset),
  });
  const statusAllowsRun =
    query.status === "recommended" || query.status === "all";
  const seedRunId = query.seedRunId?.trim();
  if (statusAllowsRun && seedRunId && SEED_RUN_ID_PATTERN.test(seedRunId)) {
    params.set("seed_run_id", seedRunId);
  }
  const search = query.search?.trim();
  if (search) params.set("search", search);
  if (readSearchMode(query.searchMode) === "semantic") {
    params.set("search_mode", "semantic");
  }
  for (const genre of resolveIncludeGenres(query.genres, query.genre)) {
    params.append("genre", genre);
  }
  const length = normalizeBookLength(query.length);
  if (length) params.set("length", length);
  for (const excluded of normalizeExcludeGenres(query.excludeGenres)) {
    params.append("exclude_genre", excluded);
  }
  if (
    typeof query.sourceId === "number" &&
    Number.isSafeInteger(query.sourceId) &&
    query.sourceId > 0
  ) {
    params.set("source_id", String(query.sourceId));
  }
  const seriesMode = readSeriesMode(query.seriesMode);
  if (seriesMode !== "all") {
    params.set("series_mode", seriesMode);
  }
  const authorFamiliarity = readAuthorFamiliarity(query.authorFamiliarity);
  if (authorFamiliarity !== "all") {
    params.set("author_familiarity", authorFamiliarity);
  }
  const resolvedQuerySimilar = resolveNormalizedSimilarSeeds({
    similarToRead: query.similarToRead,
    similarToCandidate: query.similarToCandidate,
    similarToList: query.similarToList,
    similarToFavorites: query.similarToFavorites,
    similarToReads: query.similarToReads,
    similarToCandidates: query.similarToCandidates,
    notSimilarToReads: query.notSimilarToReads,
    notSimilarToCandidates: query.notSimilarToCandidates,
  });
  if (resolvedQuerySimilar.similarToFavorites) {
    params.set("similar_to_favorites", "1");
  } else if (resolvedQuerySimilar.similarToList !== null) {
    params.set("similar_to_list", String(resolvedQuerySimilar.similarToList));
  } else {
    for (const readId of resolvedQuerySimilar.similarToReads) {
      params.append("similar_to_read", String(readId));
    }
    for (const candidateId of resolvedQuerySimilar.similarToCandidates) {
      params.append("similar_to_candidate", String(candidateId));
    }
    for (const readId of resolvedQuerySimilar.notSimilarToReads) {
      params.append("not_similar_to_read", String(readId));
    }
    for (const candidateId of resolvedQuerySimilar.notSimilarToCandidates) {
      params.append("not_similar_to_candidate", String(candidateId));
    }
  }
  const { publishedAfter, publishedBefore } = normalizePublicationYearBounds(
    query.publishedAfter,
    query.publishedBefore,
  );
  if (publishedAfter !== null) {
    params.set("published_after", String(publishedAfter));
  }
  if (publishedBefore !== null) {
    params.set("published_before", String(publishedBefore));
  }
  const releaseStatus = readReleaseStatus(query.releaseStatus);
  if (releaseStatus !== "all") {
    params.set("release_status", releaseStatus);
  }
  if (query.ownedOnly === true) {
    params.set("owned_only", "true");
  }
  const bookFormat = normalizeBookFormatFilter(query.bookFormat);
  if (bookFormat) {
    params.set("book_format", bookFormat);
  }
  const challenge = normalizeShortlistChallengeFilter(query.challenge);
  if (challenge) {
    params.set("challenge", challenge);
  }
  const award = query.award?.trim().slice(0, MAX_AWARD_NAME_LENGTH);
  if (award) {
    params.set("award", award);
  }
  const honorLevel = normalizeHonorLevelFilter(query.honorLevel);
  if (honorLevel) {
    params.set("honor_level", honorLevel);
  }
  if (query.onLoanOnly === true) {
    params.set("on_loan_only", "true");
  }
  if (query.onHoldOnly === true) {
    params.set("on_hold_only", "true");
  }
  if (query.translatedOnly === true) {
    params.set("translated_only", "true");
  }
  const originalLanguage = query.originalLanguage?.trim();
  if (originalLanguage) {
    params.set("original_language", originalLanguage);
  }
  const country = query.country?.trim();
  if (country) {
    params.set("country", country);
  }
  const publisher = query.publisher?.trim();
  if (publisher) {
    params.set("publisher", publisher);
  }
  const imprint = query.imprint?.trim();
  if (imprint) {
    params.set("imprint", imprint);
  }
  const countryFamiliarity = readCountryFamiliarity(query.countryFamiliarity);
  if (countryFamiliarity !== "all") {
    params.set("country_familiarity", countryFamiliarity);
  }
  const settingPlace = query.settingPlace?.trim();
  if (settingPlace) {
    params.set("setting_place", settingPlace);
  }
  const settingPeriod = query.settingPeriod?.trim();
  if (settingPeriod) {
    params.set("setting_period", settingPeriod);
  }
  for (const moodSlug of normalizeMoods(query.moods ?? [])) {
    params.append("mood", moodSlug);
  }
  const pace = normalizePaceFilter(query.pace);
  if (pace) {
    params.set("pace", pace);
  }
  if (query.moodStrictness) {
    params.set("mood_strictness", normalizeMoodStrictness(query.moodStrictness));
  }
  const sort = normalizeDiscoverSort(query.sort);
  if (sort !== "score") {
    params.set("sort", sort);
  }
  return params;
}

function parseClientSimilarAnchorSeedList(
  raw: unknown,
): SimilarAnchorSeed[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const parsed: SimilarAnchorSeed[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const obj = entry as Record<string, unknown>;
    const entityType =
      obj.entity_type === "read" || obj.entity_type === "candidate"
        ? obj.entity_type
        : null;
    const entityId =
      typeof obj.entity_id === "number" &&
      Number.isSafeInteger(obj.entity_id) &&
      obj.entity_id > 0
        ? obj.entity_id
        : null;
    const cacheStatus =
      obj.cache_status === "cached" ||
      obj.cache_status === "uncached" ||
      obj.cache_status === "not_found"
        ? obj.cache_status
        : null;
    if (!entityType || entityId === null || !cacheStatus) continue;
    parsed.push({
      entity_type: entityType,
      entity_id: entityId,
      title: typeof obj.title === "string" ? obj.title : "",
      author: typeof obj.author === "string" ? obj.author : "",
      cache_status: cacheStatus,
    });
  }
  return parsed;
}

function parseClientSimilarAnchor(raw: unknown): SimilarAnchor | null {
  let candidate: unknown = raw;
  if (typeof candidate === "string") {
    const trimmed = candidate.trim();
    if (!trimmed) return null;
    try {
      candidate = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }
  if (!candidate || typeof candidate !== "object") return null;
  const obj = candidate as Record<string, unknown>;
  const entityType =
    obj.entity_type === "read" ||
    obj.entity_type === "candidate" ||
    obj.entity_type === "list" ||
    obj.entity_type === "blend" ||
    obj.entity_type === "favorites"
      ? obj.entity_type
      : null;
  const entityId =
    typeof obj.entity_id === "number" &&
    Number.isSafeInteger(obj.entity_id) &&
    (entityType === "favorites" ? obj.entity_id >= 0 : obj.entity_id > 0)
      ? obj.entity_id
      : null;
  const cacheStatus =
    obj.cache_status === "cached" ||
    obj.cache_status === "uncached" ||
    obj.cache_status === "not_found"
      ? obj.cache_status
      : null;
  if (!entityType || entityId === null || !cacheStatus) return null;
  const seedCount =
    typeof obj.seed_count === "number" &&
    Number.isSafeInteger(obj.seed_count) &&
    obj.seed_count >= 0
      ? obj.seed_count
      : undefined;
  const totalSeedCount =
    typeof obj.total_seed_count === "number" &&
    Number.isSafeInteger(obj.total_seed_count) &&
    obj.total_seed_count >= 0
      ? obj.total_seed_count
      : undefined;
  const positiveAnchors = parseClientSimilarAnchorSeedList(obj.positive_anchors);
  const negativeAnchors = parseClientSimilarAnchorSeedList(obj.negative_anchors);
  return {
    entity_type: entityType,
    entity_id: entityId,
    title: typeof obj.title === "string" ? obj.title : "",
    author: typeof obj.author === "string" ? obj.author : "",
    cache_status: cacheStatus,
    ...(seedCount !== undefined ? { seed_count: seedCount } : {}),
    ...(totalSeedCount !== undefined
      ? { total_seed_count: totalSeedCount }
      : {}),
    ...(positiveAnchors !== undefined
      ? { positive_anchors: positiveAnchors }
      : {}),
    ...(negativeAnchors !== undefined
      ? { negative_anchors: negativeAnchors }
      : {}),
  };
}

export async function fetchRecommendationsPage<T>(params: {
  query: PagedRecommendationsQuery;
  headers?: HeadersInit;
  signal?: AbortSignal;
  fallbackError?: string;
  fetchFn?: typeof fetch;
}): Promise<PagedRecommendationsResult<T>> {
  const fallbackError =
    params.fallbackError ?? "Recommendations could not be loaded.";
  const fetchImpl = params.fetchFn ?? fetch;
  const searchParams = buildRecommendationsSearchParams(params.query);
  const response = await fetchImpl(
    `/api/recommendations?${searchParams.toString()}`,
    {
      headers: params.headers,
      signal: params.signal,
    },
  );
  const rawPayload = await response.json().catch((error: unknown) => {
    if (isAbortError(error) || params.signal?.aborted) {
      throw error;
    }
    return {};
  });
  const isArrayPayload = Array.isArray(rawPayload);
  const payload = (
    isArrayPayload || typeof rawPayload !== "object" || rawPayload === null
      ? {}
      : rawPayload
  ) as {
    items?: T[];
    has_more?: unknown;
    recommendation_run_id?: unknown;
    similar_anchor?: unknown;
    semantic_search?: unknown;
    message?: unknown;
    detail?: unknown;
  };
  const rawItems = isArrayPayload ? (rawPayload as T[]) : payload.items;
  if (!response.ok || !Array.isArray(rawItems)) {
    throw new Error(payloadErrorMessage(payload, fallbackError));
  }
  const headerHasMore = response.headers
    ?.get?.("x-bookward-has-more")
    ?.trim()
    .toLowerCase();
  const hasMore =
    !isArrayPayload && typeof payload.has_more === "boolean"
      ? payload.has_more
      : headerHasMore === "true"
        ? true
        : headerHasMore === "false"
          ? false
          : isArrayPayload ||
              !("has_more" in payload) ||
              payload.has_more === undefined
            ? rawItems.length >= params.query.limit
            : false;
  const statusAllowsRun =
    params.query.status === "recommended" || params.query.status === "all";
  const items = rawItems.map((item) => {
    if (
      typeof item === "object" &&
      item !== null &&
      "recommendation_run_id" in item &&
      (item as { recommendation_run_id?: unknown }).recommendation_run_id !== ""
    ) {
      const itemStatus =
        "status" in item ? (item as { status?: unknown }).status : undefined;
      const isShortlistItem =
        itemStatus === "saved" || itemStatus === "imported";
      if (!isShortlistItem && (!statusAllowsRun || itemStatus !== "recommended")) {
        return { ...item, recommendation_run_id: "" } as T;
      }
    }
    return item;
  });
  const hasAnyStatusField = items.some(
    (item) => typeof item === "object" && item !== null && "status" in item,
  );
  const hasEligibleExposure =
    statusAllowsRun &&
    (hasAnyStatusField
      ? items.some(
          (item) =>
            typeof item === "object" &&
            item !== null &&
            (item as { status?: unknown }).status === "recommended",
        )
      : items.length > 0);
  const bodyRunId =
    typeof payload.recommendation_run_id === "string"
      ? payload.recommendation_run_id.trim()
      : "";
  const headerRunId =
    response.headers?.get?.("x-bookward-recommendation-run")?.trim() ?? "";
  const recommendationRunId =
    !hasEligibleExposure || payload.recommendation_run_id === ""
      ? ""
      : bodyRunId && SEED_RUN_ID_PATTERN.test(bodyRunId)
        ? bodyRunId
        : headerRunId && SEED_RUN_ID_PATTERN.test(headerRunId)
          ? headerRunId
          : "";
  const similarAnchor =
    parseClientSimilarAnchor(payload.similar_anchor) ??
    parseClientSimilarAnchor(
      response.headers?.get?.("x-bookward-similar-anchor"),
    );
  const semanticSearch =
    parseSemanticSearchMeta(payload.semantic_search) ??
    parseSemanticSearchMeta(
      response.headers?.get?.("x-bookward-semantic-search"),
    );
  return {
    items,
    hasMore,
    recommendationRunId,
    ...(similarAnchor ? { similarAnchor } : {}),
    ...(semanticSearch ? { semanticSearch } : {}),
  };
}

export async function runPagedRecommendationsRequest<T>(params: {
  query: PagedRecommendationsQuery;
  headers?: HeadersInit;
  fallbackError?: string;
  fetchFn?: typeof fetch;
  getController: () => AbortController | null;
  setController: (controller: AbortController | null) => void;
  setLoading?: (loading: boolean) => void;
  setError?: (message: string) => void;
  isCurrent?: () => boolean;
  onSuccess?: (result: PagedRecommendationsResult<T>) => void;
  onError?: (message: string) => void;
}): Promise<PagedRecommendationsOutcome<T>> {
  const fallbackError =
    params.fallbackError ?? "Recommendations could not be loaded.";
  params.getController()?.abort();
  const controller = new AbortController();
  params.setController(controller);
  params.setLoading?.(true);
  params.setError?.("");

  try {
    const result = await fetchRecommendationsPage<T>({
      query: params.query,
      headers: params.headers,
      signal: controller.signal,
      fallbackError,
      fetchFn: params.fetchFn,
    });
    if (controller.signal.aborted || params.getController() !== controller) {
      return { status: "aborted" };
    }
    if (params.isCurrent && !params.isCurrent()) {
      return { status: "stale" };
    }
    params.onSuccess?.(result);
    return {
      status: "ready",
      items: result.items,
      hasMore: result.hasMore,
      recommendationRunId: result.recommendationRunId,
      ...(result.similarAnchor ? { similarAnchor: result.similarAnchor } : {}),
      ...(result.semanticSearch ? { semanticSearch: result.semanticSearch } : {}),
    };
  } catch (error) {
    if (
      controller.signal.aborted ||
      isAbortError(error) ||
      params.getController() !== controller
    ) {
      return { status: "aborted" };
    }
    if (params.isCurrent && !params.isCurrent()) {
      return { status: "stale" };
    }
    const message = clientFetchErrorMessage(error, fallbackError);
    params.setError?.(message);
    params.onError?.(message);
    return { status: "error", message };
  } finally {
    if (params.getController() === controller) {
      params.setController(null);
      params.setLoading?.(false);
    }
  }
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

export function clearReadingHistoryScores<
  T extends {
    algorithm_score: number | null;
    algorithm_explanation: string[];
    metadata_confidence: number | null;
  },
>(items: readonly T[]): T[] {
  let changed = false;
  const cleared = items.map((item) => {
    if (
      item.algorithm_score === null &&
      item.algorithm_explanation.length === 0 &&
      item.metadata_confidence === null
    ) {
      return item;
    }
    changed = true;
    return {
      ...item,
      algorithm_score: null,
      algorithm_explanation: [],
      metadata_confidence: null,
    };
  });
  return changed ? cleared : [...items];
}

export type ReadingHistoryScoreState = "idle" | "loading" | "ready" | "error";

export type ReadingHistoryScorableItem = {
  id: number;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

export type ReadingHistoryScoreSyncContext<
  T extends ReadingHistoryScorableItem = ReadingHistoryScorableItem,
> = {
  isOpen: boolean;
  ready: boolean;
  sort: ReadingHistorySort;
  visibleItems: readonly T[];
  matchingItems: readonly T[];
};

export type ReadingHistoryScoreControllerState = {
  state: ReadingHistoryScoreState;
  error: string;
  scoredCount: number;
  bufferedCount: number;
  attemptedIds: ReadonlySet<number>;
};

export type ReadingHistoryScoreControllerOptions<
  T extends ReadingHistoryScorableItem,
> = {
  getItems: () => readonly T[];
  setItems: (next: T[]) => void;
  getContext: () => ReadingHistoryScoreSyncContext<T>;
  fetchBatch: (
    ids: readonly number[],
  ) => Promise<ReadingHistoryScoreBatchResponse>;
  batchSize?: number;
  onStateChange?: (state: ReadingHistoryScoreControllerState) => void;
};

export function createReadingHistoryScoreController<
  T extends ReadingHistoryScorableItem,
>(options: ReadingHistoryScoreControllerOptions<T>) {
  let generation = 0;
  let state: ReadingHistoryScoreState = "idle";
  let error = "";
  let appliedScoredIds = new Set<number>();
  let attemptedIds = new Set<number>();
  let buffered = new Map<number, ReadingHistoryScorePatch>();
  let bufferedScoredIds = new Set<number>();
  let activeTask: Promise<void> | null = null;

  const getScoredCount = () => appliedScoredIds.size + bufferedScoredIds.size;

  const emit = () => {
    options.onStateChange?.({
      state,
      error,
      scoredCount: getScoredCount(),
      bufferedCount: buffered.size,
      attemptedIds,
    });
  };

  function flushBuffer(): void {
    if (buffered.size === 0) return;
    const nextItems = applyReadingHistoryScores(options.getItems(), buffered);
    const nextApplied = new Set(appliedScoredIds);
    for (const score of buffered.values()) {
      if (score.algorithm_score !== null) {
        nextApplied.add(score.id);
      } else {
        nextApplied.delete(score.id);
      }
    }
    appliedScoredIds = nextApplied;
    buffered = new Map();
    bufferedScoredIds = new Set();
    options.setItems(nextItems);
  }

  function applyDirectBatch(scores: readonly ReadingHistoryScorePatch[]): void {
    if (scores.length === 0) return;
    const patchMap = new Map<number, ReadingHistoryScorePatch>();
    const nextApplied = new Set(appliedScoredIds);
    let nextBuffered = buffered;
    let nextBufferedScored = bufferedScoredIds;
    let bufferTouched = false;

    for (const score of scores) {
      patchMap.set(score.id, score);
      if (nextBuffered.has(score.id) || nextBufferedScored.has(score.id)) {
        if (!bufferTouched) {
          nextBuffered = new Map(buffered);
          nextBufferedScored = new Set(bufferedScoredIds);
          bufferTouched = true;
        }
        nextBuffered.delete(score.id);
        nextBufferedScored.delete(score.id);
      }
      if (score.algorithm_score !== null) {
        nextApplied.add(score.id);
      } else {
        nextApplied.delete(score.id);
      }
    }
    appliedScoredIds = nextApplied;
    if (bufferTouched) {
      buffered = nextBuffered;
      bufferedScoredIds = nextBufferedScored;
    }
    options.setItems(applyReadingHistoryScores(options.getItems(), patchMap));
  }

  function selectNeededIds(ctx: ReadingHistoryScoreSyncContext<T>): number[] {
    if (!ctx.isOpen || !ctx.ready) return [];
    const source = isScoreReadingHistorySort(ctx.sort)
      ? ctx.matchingItems
      : ctx.visibleItems;
    const needed: number[] = [];
    for (const item of source) {
      if (
        item.algorithm_score === null &&
        !buffered.has(item.id) &&
        !attemptedIds.has(item.id)
      ) {
        needed.push(item.id);
      }
    }
    return needed;
  }

  function nextGeneration(): number {
    generation += 1;
    activeTask = null;
    state = "idle";
    error = "";
    appliedScoredIds = new Set();
    attemptedIds = new Set();
    buffered = new Map();
    bufferedScoredIds = new Set();
    emit();
    return generation;
  }

  function reset(): void {
    nextGeneration();
  }

  function getGeneration(): number {
    return generation;
  }

  function getState(): ReadingHistoryScoreControllerState {
    return {
      state,
      error,
      scoredCount: getScoredCount(),
      bufferedCount: buffered.size,
      attemptedIds,
    };
  }

  function onHistoryLoaded(
    items: readonly T[],
    expectedGeneration = generation,
  ): Promise<void> {
    if (expectedGeneration !== generation) {
      return Promise.resolve();
    }
    const initialScored = new Set<number>();
    const initialAttempted = new Set<number>();
    for (const item of items) {
      if (item.algorithm_score !== null) {
        initialScored.add(item.id);
        initialAttempted.add(item.id);
      }
    }
    appliedScoredIds = initialScored;
    attemptedIds = initialAttempted;
    buffered = new Map();
    bufferedScoredIds = new Set();
    error = "";
    state = items.length === 0 ? "ready" : "idle";
    emit();
    return sync();
  }

  function sync(): Promise<void> {
    const ctx = options.getContext();
    if (!ctx.ready) {
      return activeTask ?? Promise.resolve();
    }

    if (ctx.isOpen && !isScoreReadingHistorySort(ctx.sort) && buffered.size > 0) {
      flushBuffer();
      emit();
    }

    if (!ctx.isOpen || state === "error") {
      return activeTask ?? Promise.resolve();
    }

    if (activeTask) {
      return activeTask;
    }

    const initialNeeded = selectNeededIds(options.getContext());
    if (initialNeeded.length === 0) {
      if (isScoreReadingHistorySort(ctx.sort) && buffered.size > 0) {
        flushBuffer();
      }
      if (state !== "ready") {
        state = "ready";
        error = "";
        emit();
      }
      return Promise.resolve();
    }

    const runGeneration = generation;
    state = "loading";
    error = "";
    emit();

    let finished = false;
    let task: Promise<void> | null = null;

    const run = async () => {
      try {
        while (runGeneration === generation) {
          const currentCtx = options.getContext();
          if (!currentCtx.ready || !currentCtx.isOpen) {
            state = "idle";
            emit();
            return;
          }
          const runInScoreSort = isScoreReadingHistorySort(currentCtx.sort);
          if (!runInScoreSort && buffered.size > 0) {
            flushBuffer();
            emit();
          }

          const neededIds = selectNeededIds(options.getContext());
          if (neededIds.length === 0) {
            if (
              isScoreReadingHistorySort(options.getContext().sort) &&
              buffered.size > 0
            ) {
              flushBuffer();
            }
            state = "ready";
            error = "";
            emit();
            return;
          }

          const outcome = await runReadingHistoryScoreIdBatches({
            ids: neededIds,
            initialBuffer: buffered,
            batchSize: options.batchSize ?? READING_HISTORY_SCORE_BATCH_SIZE,
            isCurrent: () => runGeneration === generation,
            shouldContinue: () => {
              const liveCtx = options.getContext();
              if (!liveCtx.ready || !liveCtx.isOpen) return false;
              if (runInScoreSort && !isScoreReadingHistorySort(liveCtx.sort)) {
                return false;
              }
              return true;
            },
            fetchBatch: options.fetchBatch,
            onBatch: ({ requestedIds, scores }) => {
              const nextAttempted = new Set(attemptedIds);
              for (const id of requestedIds) {
                nextAttempted.add(id);
              }
              attemptedIds = nextAttempted;

              const liveCtx = options.getContext();
              if (isScoreReadingHistorySort(liveCtx.sort)) {
                const nextBuffered = new Map(buffered);
                const nextBufferedScored = new Set(bufferedScoredIds);
                for (const score of scores) {
                  nextBuffered.set(score.id, score);
                  if (
                    score.algorithm_score !== null &&
                    !appliedScoredIds.has(score.id)
                  ) {
                    nextBufferedScored.add(score.id);
                  } else if (score.algorithm_score === null) {
                    nextBufferedScored.delete(score.id);
                  }
                }
                buffered = nextBuffered;
                bufferedScoredIds = nextBufferedScored;
              } else {
                if (buffered.size > 0) {
                  flushBuffer();
                }
                applyDirectBatch(scores);
              }
              emit();
            },
          });

          if (outcome.status === "stale") {
            return;
          }
          if (outcome.status === "error") {
            error = outcome.message;
            state = "error";
            emit();
            return;
          }
        }
      } catch (caught) {
        if (runGeneration !== generation) return;
        error = clientFetchErrorMessage(
          caught,
          "Reading history scores could not be loaded.",
        );
        state = "error";
        emit();
      } finally {
        finished = true;
        if (task && activeTask === task) {
          activeTask = null;
        }
      }
    };

    task = run();
    if (!finished) {
      activeTask = task;
    }
    return task;
  }

  function invalidate(): Promise<void> {
    generation += 1;
    activeTask = null;
    appliedScoredIds = new Set();
    attemptedIds = new Set();
    buffered = new Map();
    bufferedScoredIds = new Set();
    state = "idle";
    error = "";
    const currentItems = options.getItems();
    if (currentItems.length > 0) {
      options.setItems(clearReadingHistoryScores(currentItems));
    }
    emit();
    const ctx = options.getContext();
    if (ctx.ready && ctx.isOpen) {
      return sync();
    }
    return Promise.resolve();
  }

  function retry(): Promise<void> {
    if (state === "error") {
      state = "idle";
      error = "";
      emit();
    }
    return sync();
  }

  return {
    getGeneration,
    getState,
    nextGeneration,
    reset,
    onHistoryLoaded,
    sync,
    invalidate,
    retry,
  };
}

export function sortReadingHistory<
  T extends ClassificationSourceItem & {
    id: number;
    title: string;
    author?: string;
    rating: number | null;
    read_at: string | null;
    created_at: string;
    algorithm_score: number | null;
  },
>(
  items: readonly T[],
  sort: ReadingHistorySort,
  scoresPending = false,
): T[] {
  const hasReadDate = (item: T) => Boolean(item.read_at && item.read_at.trim());
  const timestamps = new Map<number, number>();
  const readTimestamp = (item: T) => {
    const cached = timestamps.get(item.id);
    if (cached !== undefined) return cached;
    const raw = hasReadDate(item) ? item.read_at! : item.created_at;
    const partial = parsePartialCalendarDate(raw);
    const normalizedPartial = partial
      ? partial.kind === "year"
        ? Date.UTC(partial.year, 0, 1)
        : Date.UTC(partial.year, partial.month - 1, 1)
      : null;
    const normalizedDate = raw.includes("T") || raw.includes(" ")
      ? null
      : parseCalendarDateParts(raw.replace(/\//g, "-"));
    const timestamp =
      normalizedPartial ??
      (normalizedDate
        ? Date.UTC(normalizedDate.year, normalizedDate.month - 1, normalizedDate.day)
        : Date.parse(raw));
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

  return [...items].sort((left, right) => {
    if (sort === "oldest") {
      return compareDatedChronology(left, right, true);
    }
    if (sort === "score_high" || sort === "score_low") {
      if (scoresPending) {
        return compareDatedChronology(left, right, false);
      }
      if (left.algorithm_score === null) {
        return right.algorithm_score === null ? left.title.localeCompare(right.title) : 1;
      }
      if (right.algorithm_score === null) return -1;
      const scoreOrder =
        sort === "score_high"
          ? right.algorithm_score - left.algorithm_score
          : left.algorithm_score - right.algorithm_score;
      return scoreOrder || left.title.localeCompare(right.title);
    }
    if (sort === "rating_high") {
      return (right.rating ?? 0) - (left.rating ?? 0) || left.title.localeCompare(right.title);
    }
    if (sort === "rating_low") {
      const leftRated = left.rating !== null && left.rating > 0;
      const rightRated = right.rating !== null && right.rating > 0;
      if (leftRated !== rightRated) return leftRated ? -1 : 1;
      if (!leftRated) return left.title.localeCompare(right.title);
      return left.rating! - right.rating! || left.title.localeCompare(right.title);
    }
    if (sort === "title") {
      return left.title.localeCompare(right.title);
    }
    if (sort === "author") {
      return (
        (left.author ?? "").localeCompare(right.author ?? "") ||
        left.title.localeCompare(right.title)
      );
    }
    if (sort === "ddc" || sort === "lcc" || sort === "call_number") {
      return (
        compareByEffectiveClassification(left, right, sort) ||
        left.title.localeCompare(right.title)
      );
    }
    return compareDatedChronology(left, right, false);
  });
}

export type BookStatusDelta = {
  id: number;
  status: string;
  saved_at?: string | null;
  shortlist_position?: number | null;
  dnf_reason?: DnfReason | null;
  affects_taste?: boolean | null;
  dnf_stopped_at?: string | null;
  defer_until?: string | null;
  defer_reason?: DeferReason | null;
  defer_return_status?: DeferReturnStatus | null;
};

export type ReadHistoryDelta = {
  id: number;
  candidate_id?: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  source?: string;
  created_at?: string;
  review?: string;
  review_dimensions?: ReviewDimensions;
  tags?: string[];
  country?: string | null;
  content_warnings?: string | null;
  already_present?: boolean;
};

export type SourceToggleDelta = {
  id: number;
  enabled: number;
  isDefault?: boolean;
  demotedCandidates?: number;
  affectedRecommended?: number;
  purgedDemo?: number;
};

export type CandidateEligibilityPatch = {
  id: number;
  source_id?: number | null;
  source_name?: string | null;
  source_enabled?: boolean;
  source_filter_eligible?: boolean;
  quality_status?: string | null;
  explanation?: string[];
  reason?: string;
};

export type WorkspaceBookSlices<
  T extends { id: number; status: string; score?: number },
> = {
  serverBooks: readonly T[];
  serverShortlistBooks?: readonly T[];
  serverDecisions: readonly T[];
  digestReviewBooks: readonly T[];
  additionalDiscoverBooks: readonly T[];
  additionalDecisionBooks: readonly T[];
  filteredDiscoverBooks: readonly T[];
  queriedDecisionBooks: readonly T[];
  detachedBooks: ReadonlyMap<number, T>;
};

export type AppliedBookStatusDeltas<
  T extends { id: number; status: string; score?: number },
> = {
  serverBooks: T[];
  serverShortlistBooks: T[];
  serverDecisions: T[];
  digestReviewBooks: T[];
  additionalDiscoverBooks: T[];
  additionalDecisionBooks: T[];
  filteredDiscoverBooks: T[];
  queriedDecisionBooks: T[];
  detachedBooks: Map<number, T>;
  unfilteredDiscoverOffset: number;
  unfilteredDecisionOffset: number;
  filteredDiscoverOffset: number;
  queriedDecisionOffset: number;
  unknownBookIds: number[];
};

export function retainActiveUndoDetachedBooks<
  T extends { id: number; status: string },
>(params: {
  activeUndoBookIds: ReadonlySet<number>;
  previousBooks: ReadonlyArray<readonly T[]>;
  refreshedBooks: ReadonlyArray<readonly T[]>;
  hydratedSaved?: boolean;
  hydratedDecisions?: boolean;
}): Map<number, T> {
  const retained = new Map<number, T>();
  if (params.activeUndoBookIds.size === 0) {
    return retained;
  }
  const refreshedIds = new Set<number>();
  for (const list of params.refreshedBooks) {
    for (const book of list) {
      refreshedIds.add(book.id);
    }
  }
  const previousById = new Map<number, T>();
  for (const list of params.previousBooks) {
    for (const book of list) {
      if (!params.activeUndoBookIds.has(book.id) || refreshedIds.has(book.id)) {
        continue;
      }
      if (!previousById.has(book.id)) {
        previousById.set(book.id, book);
      }
    }
  }
  for (const [id, book] of previousById.entries()) {
    if (params.hydratedSaved && isShortlistBookStatus(book.status)) {
      continue;
    }
    if (params.hydratedDecisions && isDecisionStatus(book.status)) {
      continue;
    }
    retained.set(id, book);
  }
  return retained;
}

const isDecisionStatus = (status: string) =>
  status === "rejected" || status === "maybe_later" || status === "dnf";

export const isShortlistBookStatus = (status: string) =>
  status === "saved" || status === "imported";

export function splitOverviewBooks<T extends { status: string }>(
  books: readonly T[],
): { discoverBooks: T[]; shortlistBooks: T[] } {
  const discoverBooks: T[] = [];
  const shortlistBooks: T[] = [];
  for (const book of books) {
    if (isShortlistBookStatus(book.status)) {
      shortlistBooks.push(book);
    } else {
      discoverBooks.push(book);
    }
  }
  return { discoverBooks, shortlistBooks };
}

export function collectShortlistBookIds<T extends { id: number; status: string }>(
  lists: ReadonlyArray<readonly T[]>,
): Set<number> {
  const seen = new Set<number>();
  const shortlistIds = new Set<number>();
  for (const list of lists) {
    for (const book of list) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      if (isShortlistBookStatus(book.status)) {
        shortlistIds.add(book.id);
      }
    }
  }
  return shortlistIds;
}

export function computeShortlistTotalCount<
  T extends { id: number; status: string },
>(params: {
  hydratedSaved: boolean;
  serverShortlistCount: number;
  baselineShortlistIds: ReadonlySet<number>;
  effectiveBooks: readonly T[];
}): number {
  const effectiveShortlistCount = countDistinctStatusBooks(
    [params.effectiveBooks],
    isShortlistBookStatus,
  );
  if (params.hydratedSaved) {
    return effectiveShortlistCount;
  }
  const unhydratedServerShortlistCount = Math.max(
    0,
    params.serverShortlistCount - params.baselineShortlistIds.size,
  );
  return unhydratedServerShortlistCount + effectiveShortlistCount;
}

export function countDistinctStatusBooks<
  T extends { id: number; status: string },
>(
  lists: ReadonlyArray<readonly T[]>,
  predicate: (status: string) => boolean,
): number {
  const seen = new Set<number>();
  let count = 0;
  for (const list of lists) {
    for (const book of list) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      if (predicate(book.status)) count += 1;
    }
  }
  return count;
}

export interface SliceRecommendationRunIds {
  unfilteredRunId?: string;
  filteredRunId?: string;
  filteredKey?: string;
  digestRunId?: string;
}

export interface ApplyBookStatusDeltasOptions<T> {
  fallbackSnapshots?: ReadonlyMap<number, T>;
  sliceRunIds?: ReadonlyMap<number, SliceRecommendationRunIds>;
  activeFilteredKey?: string;
  hasLoadedActiveFilter?: boolean;
  activeFilterMatcher?: (book: T) => boolean;
  queriedDecisionApiStatus?: "decisions" | "rejected" | "waiting" | "dnf";
  hasLoadedQueriedDecisions?: boolean;
  queriedDecisionMatcher?: (book: T) => boolean;
}

export function applyBookStatusDeltas<
  T extends { id: number; status: string; score?: number },
>(
  slices: WorkspaceBookSlices<T> & { serverShortlistBooks: readonly T[] },
  updates: readonly BookStatusDelta[],
  options?: ApplyBookStatusDeltasOptions<T>,
): AppliedBookStatusDeltas<T>;
export function applyBookStatusDeltas<
  T extends { id: number; status: string; score?: number },
>(
  slices: WorkspaceBookSlices<T>,
  updates: readonly BookStatusDelta[],
  options?: ApplyBookStatusDeltasOptions<T>,
): Omit<AppliedBookStatusDeltas<T>, "serverShortlistBooks"> & {
  serverShortlistBooks?: T[];
};
export function applyBookStatusDeltas<
  T extends { id: number; status: string; score?: number },
>(
  slices: WorkspaceBookSlices<T>,
  updates: readonly BookStatusDelta[],
  options: ApplyBookStatusDeltasOptions<T> = {},
): Omit<AppliedBookStatusDeltas<T>, "serverShortlistBooks"> & {
  serverShortlistBooks?: T[];
} {
  const hasShortlistSlice = slices.serverShortlistBooks !== undefined;
  const statusById = new Map<number, string>();
  const savedAtById = new Map<number, string | null>();
  const shortlistPosById = new Map<number, number | null>();
  const dnfReasonById = new Map<number, DnfReason | null>();
  const affectsTasteById = new Map<number, boolean | null>();
  const dnfStoppedAtById = new Map<number, string | null>();
  const deferUntilById = new Map<number, string | null>();
  const deferReasonById = new Map<number, DeferReason | null>();
  const deferReturnStatusById = new Map<number, DeferReturnStatus | null>();
  for (const item of updates) {
    if (Number.isInteger(item.id) && item.id > 0 && item.status) {
      statusById.set(item.id, item.status);
      if (item.saved_at !== undefined) {
        savedAtById.set(item.id, item.saved_at);
      }
      if (item.shortlist_position !== undefined) {
        shortlistPosById.set(item.id, item.shortlist_position);
      }
      if (item.dnf_reason !== undefined) {
        dnfReasonById.set(item.id, item.dnf_reason);
      }
      if (item.affects_taste !== undefined) {
        affectsTasteById.set(item.id, item.affects_taste);
      }
      if (item.dnf_stopped_at !== undefined) {
        dnfStoppedAtById.set(item.id, item.dnf_stopped_at);
      }
      if (item.defer_until !== undefined) {
        deferUntilById.set(item.id, item.defer_until);
      }
      if (item.defer_reason !== undefined) {
        deferReasonById.set(item.id, item.defer_reason);
      }
      if (item.defer_return_status !== undefined) {
        deferReturnStatusById.set(item.id, item.defer_return_status);
      }
    }
  }

  const knownById = new Map<number, T>();
  const registerKnown = (items: Iterable<T>) => {
    for (const item of items) {
      if (!knownById.has(item.id)) {
        knownById.set(item.id, item);
      }
    }
  };
  registerKnown(slices.serverBooks);
  registerKnown(slices.serverShortlistBooks ?? []);
  registerKnown(slices.digestReviewBooks);
  registerKnown(slices.serverDecisions);
  registerKnown(slices.additionalDiscoverBooks);
  registerKnown(slices.filteredDiscoverBooks);
  registerKnown(slices.additionalDecisionBooks);
  registerKnown(slices.queriedDecisionBooks);
  registerKnown(slices.detachedBooks.values());
  if (options.fallbackSnapshots) {
    registerKnown(options.fallbackSnapshots.values());
  }

  type SliceKind = "unfiltered" | "filtered" | "digest" | "other";

  const readBookRunId = (candidate: unknown): string | undefined => {
    if (!candidate || typeof candidate !== "object") return undefined;
    const raw = (candidate as { recommendation_run_id?: unknown })
      .recommendation_run_id;
    return typeof raw === "string" ? raw : undefined;
  };

  const patchBookStatus = (
    book: T,
    nextStatus: string,
    sliceKind: SliceKind = "other",
    fromFallback = false,
  ): T => {
    const hasRunField = "recommendation_run_id" in book;
    const currentRun = readBookRunId(book);
    const hasSavedAtUpdate = savedAtById.has(book.id);
    const nextSavedAt = hasSavedAtUpdate ? savedAtById.get(book.id) : undefined;
    const savedAtPatch = hasSavedAtUpdate ? { saved_at: nextSavedAt } : {};
    const hasShortlistPosField = "shortlist_position" in book;
    const currentShortlistPos = hasShortlistPosField
      ? ((book as { shortlist_position?: number | null }).shortlist_position ??
        null)
      : undefined;
    const hasExplicitShortlistPos = shortlistPosById.has(book.id);
    const nextShortlistPos = hasExplicitShortlistPos
      ? shortlistPosById.get(book.id)
      : !isShortlistBookStatus(nextStatus) &&
          hasShortlistPosField &&
          currentShortlistPos !== null
        ? null
        : undefined;
    const hasShortlistPosUpdate =
      nextShortlistPos !== undefined &&
      (!hasShortlistPosField || currentShortlistPos !== nextShortlistPos);
    const shortlistPosPatch =
      nextShortlistPos !== undefined
        ? { shortlist_position: nextShortlistPos }
        : {};
    const hasDnfReasonField = "dnf_reason" in book;
    const currentDnfReason = hasDnfReasonField
      ? ((book as { dnf_reason?: DnfReason | null }).dnf_reason ?? null)
      : undefined;
    const hasExplicitDnfReason = dnfReasonById.has(book.id);
    const nextDnfReason = hasExplicitDnfReason
      ? dnfReasonById.get(book.id)
      : nextStatus !== "dnf" && hasDnfReasonField && currentDnfReason !== null
        ? null
        : undefined;
    const hasDnfReasonUpdate =
      nextDnfReason !== undefined &&
      (!hasDnfReasonField || currentDnfReason !== nextDnfReason);
    const dnfReasonPatch =
      nextDnfReason !== undefined ? { dnf_reason: nextDnfReason } : {};
    const hasAffectsTasteField = "affects_taste" in book;
    const currentAffectsTaste = hasAffectsTasteField
      ? ((book as { affects_taste?: boolean | null }).affects_taste ?? null)
      : undefined;
    const hasExplicitAffectsTaste = affectsTasteById.has(book.id);
    const nextAffectsTaste = hasExplicitAffectsTaste
      ? affectsTasteById.get(book.id)
      : nextStatus !== "dnf" &&
          hasAffectsTasteField &&
          currentAffectsTaste !== null
        ? null
        : undefined;
    const hasAffectsTasteUpdate =
      nextAffectsTaste !== undefined &&
      (!hasAffectsTasteField || currentAffectsTaste !== nextAffectsTaste);
    const affectsTastePatch =
      nextAffectsTaste !== undefined
        ? { affects_taste: nextAffectsTaste }
        : {};
    const hasDnfStoppedAtField = "dnf_stopped_at" in book;
    const currentDnfStoppedAt = hasDnfStoppedAtField
      ? ((book as { dnf_stopped_at?: string | null }).dnf_stopped_at ?? null)
      : undefined;
    const nextDnfStoppedAt = dnfStoppedAtById.has(book.id)
      ? dnfStoppedAtById.get(book.id)
      : undefined;
    const hasDnfStoppedAtUpdate =
      nextDnfStoppedAt !== undefined &&
      (!hasDnfStoppedAtField || currentDnfStoppedAt !== nextDnfStoppedAt);
    const dnfStoppedAtPatch =
      nextDnfStoppedAt !== undefined ? { dnf_stopped_at: nextDnfStoppedAt } : {};
    const hasDeferUntilField = "defer_until" in book;
    const currentDeferUntil = hasDeferUntilField
      ? ((book as { defer_until?: string | null }).defer_until ?? null)
      : undefined;
    const nextDeferUntil = deferUntilById.has(book.id)
      ? deferUntilById.get(book.id)
      : nextStatus !== "maybe_later" &&
          nextStatus !== "dnf" &&
          hasDeferUntilField &&
          currentDeferUntil !== null
        ? null
        : undefined;
    const hasDeferUntilUpdate =
      nextDeferUntil !== undefined &&
      (!hasDeferUntilField || currentDeferUntil !== nextDeferUntil);
    const deferUntilPatch =
      nextDeferUntil !== undefined ? { defer_until: nextDeferUntil } : {};
    const hasDeferReasonField = "defer_reason" in book;
    const currentDeferReason = hasDeferReasonField
      ? ((book as { defer_reason?: DeferReason | null }).defer_reason ?? null)
      : undefined;
    const nextDeferReason = deferReasonById.has(book.id)
      ? deferReasonById.get(book.id)
      : nextStatus !== "maybe_later" &&
          nextStatus !== "dnf" &&
          hasDeferReasonField &&
          currentDeferReason !== null
        ? null
        : undefined;
    const hasDeferReasonUpdate =
      nextDeferReason !== undefined &&
      (!hasDeferReasonField || currentDeferReason !== nextDeferReason);
    const deferReasonPatch =
      nextDeferReason !== undefined ? { defer_reason: nextDeferReason } : {};
    const hasDeferReturnField = "defer_return_status" in book;
    const currentDeferReturn = hasDeferReturnField
      ? ((book as { defer_return_status?: DeferReturnStatus | null }).defer_return_status ?? null)
      : undefined;
    const nextDeferReturn = deferReturnStatusById.has(book.id)
      ? deferReturnStatusById.get(book.id)
      : nextStatus !== "maybe_later" &&
          nextStatus !== "dnf" &&
          hasDeferReturnField &&
          currentDeferReturn !== null
        ? null
        : undefined;
    const hasDeferReturnUpdate =
      nextDeferReturn !== undefined &&
      (!hasDeferReturnField || currentDeferReturn !== nextDeferReturn);
    const deferReturnPatch =
      nextDeferReturn !== undefined ? { defer_return_status: nextDeferReturn } : {};
    const hasDnfMetaUpdate =
      hasDnfReasonUpdate ||
      hasAffectsTasteUpdate ||
      hasDnfStoppedAtUpdate ||
      hasDeferUntilUpdate ||
      hasDeferReasonUpdate ||
      hasDeferReturnUpdate;
    if (nextStatus !== "recommended") {
      const preserveShortlistRun =
        (nextStatus === "saved" || nextStatus === "imported") &&
        (book.status === "recommended" ||
          book.status === "saved" ||
          book.status === "imported");
      const needsRunClear =
        !preserveShortlistRun && hasRunField && Boolean(currentRun);
      if (
        nextStatus === book.status &&
        !needsRunClear &&
        !hasSavedAtUpdate &&
        !hasShortlistPosUpdate &&
        !hasDnfMetaUpdate
      ) {
        return book;
      }
      return {
        ...book,
        status: nextStatus,
        ...(needsRunClear ? { recommendation_run_id: "" } : {}),
        ...savedAtPatch,
        ...shortlistPosPatch,
        ...dnfReasonPatch,
        ...affectsTastePatch,
        ...dnfStoppedAtPatch,
        ...deferUntilPatch,
        ...deferReasonPatch,
        ...deferReturnPatch,
      } as T;
    }

    if (sliceKind === "other") {
      const needsRunClear = hasRunField && Boolean(currentRun);
      if (
        nextStatus === book.status &&
        !needsRunClear &&
        !hasSavedAtUpdate &&
        !hasShortlistPosUpdate &&
        !hasDnfMetaUpdate
      ) {
        return book;
      }
      return {
        ...book,
        status: nextStatus,
        ...(hasRunField ? { recommendation_run_id: "" } : {}),
        ...savedAtPatch,
        ...shortlistPosPatch,
        ...dnfReasonPatch,
        ...affectsTastePatch,
        ...dnfStoppedAtPatch,
        ...deferUntilPatch,
        ...deferReasonPatch,
        ...deferReturnPatch,
      } as T;
    }

    const sliceEntry = options.sliceRunIds?.get(book.id);
    if (!hasRunField && !sliceEntry) {
      return nextStatus === book.status &&
        !hasSavedAtUpdate &&
        !hasShortlistPosUpdate &&
        !hasDnfMetaUpdate
        ? book
        : ({
            ...book,
            status: nextStatus,
            ...savedAtPatch,
            ...shortlistPosPatch,
            ...dnfReasonPatch,
            ...affectsTastePatch,
            ...dnfStoppedAtPatch,
            ...deferUntilPatch,
            ...deferReasonPatch,
            ...deferReturnPatch,
          } as T);
    }

    const existingActiveRunId =
      !fromFallback && book.status === "recommended" && currentRun
        ? currentRun
        : "";
    let restoredSliceRunId = "";
    if (sliceEntry) {
      if (sliceKind === "unfiltered") {
        restoredSliceRunId = sliceEntry.unfilteredRunId ?? "";
      } else if (sliceKind === "filtered") {
        restoredSliceRunId =
          sliceEntry.filteredKey !== undefined &&
          sliceEntry.filteredKey === (options.activeFilteredKey ?? "")
            ? (sliceEntry.filteredRunId ?? "")
            : "";
      } else {
        restoredSliceRunId = sliceEntry.digestRunId ?? "";
      }
    } else if (sliceKind === "unfiltered") {
      const fallbackSnapshotRunId = readBookRunId(
        options.fallbackSnapshots?.get(book.id),
      );
      restoredSliceRunId =
        (fromFallback ? currentRun : undefined) || fallbackSnapshotRunId || "";
    } else if (sliceKind === "digest") {
      restoredSliceRunId = (fromFallback ? "" : currentRun) || "";
    }

    const targetRunId = sliceEntry
      ? restoredSliceRunId
      : existingActiveRunId || restoredSliceRunId;
    if (!hasRunField && !targetRunId) {
      return nextStatus === book.status &&
        !hasSavedAtUpdate &&
        !hasShortlistPosUpdate &&
        !hasDnfMetaUpdate
        ? book
        : ({
            ...book,
            status: nextStatus,
            ...savedAtPatch,
            ...shortlistPosPatch,
            ...dnfReasonPatch,
            ...affectsTastePatch,
            ...dnfStoppedAtPatch,
            ...deferUntilPatch,
            ...deferReasonPatch,
            ...deferReturnPatch,
          } as T);
    }
    if (
      nextStatus === book.status &&
      currentRun === targetRunId &&
      !hasSavedAtUpdate &&
      !hasShortlistPosUpdate &&
      !hasDnfMetaUpdate
    ) {
      return book;
    }
    return {
      ...book,
      status: nextStatus,
      recommendation_run_id: targetRunId,
      ...savedAtPatch,
      ...shortlistPosPatch,
      ...dnfReasonPatch,
      ...affectsTastePatch,
      ...dnfStoppedAtPatch,
      ...deferUntilPatch,
      ...deferReasonPatch,
      ...deferReturnPatch,
    } as T;
  };

  const patchList = (list: readonly T[], sliceKind: SliceKind): T[] =>
    list.map((book) => {
      const nextStatus = statusById.get(book.id);
      return nextStatus === undefined
        ? book
        : patchBookStatus(book, nextStatus, sliceKind);
    });

  const nextServerBooks = patchList(slices.serverBooks, "unfiltered");
  const nextServerShortlistBooks = patchList(
    slices.serverShortlistBooks ?? [],
    "other",
  );
  const nextServerDecisions = patchList(slices.serverDecisions, "other");
  const nextDigestBooks = patchList(slices.digestReviewBooks, "digest");
  const nextAdditionalDiscover = patchList(
    slices.additionalDiscoverBooks,
    "unfiltered",
  );
  const nextAdditionalDecisions = patchList(
    slices.additionalDecisionBooks,
    "other",
  );
  const nextFilteredDiscover = patchList(
    slices.filteredDiscoverBooks,
    "filtered",
  );
  const nextQueriedDecisions = patchList(slices.queriedDecisionBooks, "other");
  const nextDetachedBooks = new Map<number, T>();
  for (const [id, book] of slices.detachedBooks.entries()) {
    const nextStatus = statusById.get(id);
    nextDetachedBooks.set(
      id,
      nextStatus === undefined
        ? book
        : patchBookStatus(book, nextStatus, "other"),
    );
  }

  const inDiscoverSlices = new Set<number>();
  for (const book of nextServerBooks) inDiscoverSlices.add(book.id);
  for (const book of nextAdditionalDiscover) inDiscoverSlices.add(book.id);

  const inFilteredDiscoverSlice = new Set<number>();
  for (const book of nextFilteredDiscover) inFilteredDiscoverSlice.add(book.id);

  const inShortlistSlice = new Set<number>();
  for (const book of nextServerShortlistBooks) inShortlistSlice.add(book.id);

  const inDecisionSlices = new Set<number>();
  for (const book of nextServerDecisions) inDecisionSlices.add(book.id);
  for (const book of nextAdditionalDecisions) inDecisionSlices.add(book.id);

  const inQueriedDecisionSlice = new Set<number>();
  for (const book of nextQueriedDecisions) inQueriedDecisionSlice.add(book.id);

  const insertRecommendedByScore = (list: T[], candidate: T) => {
    const targetScore =
      typeof candidate.score === "number" ? candidate.score : -Infinity;
    const insertIndex = list.findIndex(
      (existing) =>
        existing.status === "recommended" &&
        typeof existing.score === "number" &&
        existing.score < targetScore,
    );
    if (insertIndex >= 0) {
      list.splice(insertIndex, 0, candidate);
    } else {
      list.push(candidate);
    }
  };

  const matchesQueriedDecision = (book: T) => {
    const statusOk =
      options.queriedDecisionApiStatus === "waiting"
        ? isBookDeferred(book as { status: string; series_held?: boolean | null })
        : options.queriedDecisionApiStatus === "rejected"
          ? book.status === "rejected"
          : options.queriedDecisionApiStatus === "dnf"
            ? book.status === "dnf"
            : isDecisionStatus(book.status);
    return (
      statusOk &&
      (!options.queriedDecisionMatcher || options.queriedDecisionMatcher(book))
    );
  };

  const unknownBookIds: number[] = [];
  for (const [id, nextStatus] of statusById.entries()) {
    const known = knownById.get(id) ?? options.fallbackSnapshots?.get(id);
    if (!known) {
      unknownBookIds.push(id);
      continue;
    }
    if (nextStatus === "read" || nextStatus === "new" || nextStatus === "checked") {
      nextDetachedBooks.delete(id);
      continue;
    }

    if (nextStatus === "saved" || nextStatus === "imported") {
      const updatedBook = patchBookStatus(known, nextStatus, "other", true);
      if (hasShortlistSlice) {
        if (!inShortlistSlice.has(id)) {
          nextServerShortlistBooks.unshift(updatedBook);
          inShortlistSlice.add(id);
        }
        nextDetachedBooks.delete(id);
      } else if (!inDiscoverSlices.has(id) && !inDecisionSlices.has(id)) {
        nextDetachedBooks.set(id, updatedBook);
      }
      continue;
    }

    if (isDecisionStatus(nextStatus)) {
      const updatedBook = patchBookStatus(known, nextStatus, "other", true);
      if (!inDecisionSlices.has(id)) {
        nextServerDecisions.unshift(updatedBook);
        inDecisionSlices.add(id);
      }
      if (
        options.hasLoadedQueriedDecisions &&
        !inQueriedDecisionSlice.has(id) &&
        matchesQueriedDecision(updatedBook)
      ) {
        nextQueriedDecisions.unshift(updatedBook);
        inQueriedDecisionSlice.add(id);
      }
      continue;
    }

    if (nextStatus === "recommended") {
      if (!inDiscoverSlices.has(id)) {
        const updatedUnfiltered = patchBookStatus(
          known,
          nextStatus,
          "unfiltered",
          true,
        );
        insertRecommendedByScore(nextServerBooks, updatedUnfiltered);
        inDiscoverSlices.add(id);
      }
      if (options.hasLoadedActiveFilter && !inFilteredDiscoverSlice.has(id)) {
        const updatedFiltered = patchBookStatus(
          known,
          nextStatus,
          "filtered",
          true,
        );
        if (
          !options.activeFilterMatcher ||
          options.activeFilterMatcher(updatedFiltered)
        ) {
          insertRecommendedByScore(nextFilteredDiscover, updatedFiltered);
          inFilteredDiscoverSlice.add(id);
        }
      }
    }
  }

  return {
    serverBooks: nextServerBooks,
    ...(hasShortlistSlice
      ? { serverShortlistBooks: nextServerShortlistBooks }
      : {}),
    serverDecisions: nextServerDecisions,
    digestReviewBooks: nextDigestBooks,
    additionalDiscoverBooks: nextAdditionalDiscover,
    additionalDecisionBooks: nextAdditionalDecisions,
    filteredDiscoverBooks: nextFilteredDiscover,
    queriedDecisionBooks: nextQueriedDecisions,
    detachedBooks: nextDetachedBooks,
    unfilteredDiscoverOffset: countDistinctStatusBooks(
      [nextServerBooks, nextAdditionalDiscover],
      (status) => status === "recommended",
    ),
    unfilteredDecisionOffset: countDistinctStatusBooks(
      [nextServerDecisions, nextAdditionalDecisions],
      isDecisionStatus,
    ),
    filteredDiscoverOffset: countDistinctStatusBooks(
      [nextFilteredDiscover],
      (status) => status === "recommended",
    ),
    queriedDecisionOffset: new Set(
      nextQueriedDecisions.filter(matchesQueriedDecision).map((book) => book.id),
    ).size,
    unknownBookIds,
  };
}

export function reconcileUnknownBookDeltas(params: {
  unknownBookIds: readonly number[];
  updates: readonly BookStatusDelta[];
  previousStatuses?: ReadonlyMap<number, string>;
  hydratedSlices: HydratedOverviewSlices;
  workspaceShortlistCount: number;
  shortlistTotalCount: number;
  reconcileShortlistAdditions?: boolean;
}): {
  hydratedSlices: HydratedOverviewSlices;
  workspaceShortlistCount: number;
  shouldResetBaselineShortlistIds: boolean;
  changed: boolean;
} {
  if (!params.unknownBookIds.length || !params.updates.length) {
    return {
      hydratedSlices: params.hydratedSlices,
      workspaceShortlistCount: params.workspaceShortlistCount,
      shouldResetBaselineShortlistIds: false,
      changed: false,
    };
  }

  const unknownIdSet = new Set(params.unknownBookIds);
  const unknownStatusById = new Map<number, string>();
  for (const entry of params.updates) {
    if (unknownIdSet.has(entry.id)) {
      unknownStatusById.set(entry.id, entry.status);
    }
  }
  if (unknownStatusById.size === 0) {
    return {
      hydratedSlices: params.hydratedSlices,
      workspaceShortlistCount: params.workspaceShortlistCount,
      shouldResetBaselineShortlistIds: false,
      changed: false,
    };
  }

  const reconcileAdditions = params.reconcileShortlistAdditions !== false;
  let addedShortlistCount = 0;
  let removedShortlistCount = 0;
  let touchedDiscover = false;
  let touchedDecisions = false;

  for (const [id, nextStatus] of unknownStatusById.entries()) {
    const previousStatus = params.previousStatuses?.get(id);
    const wasShortlist =
      previousStatus !== undefined && isShortlistBookStatus(previousStatus);
    const isShortlist = isShortlistBookStatus(nextStatus);

    if (reconcileAdditions && isShortlist && !wasShortlist) {
      addedShortlistCount += 1;
    } else if (wasShortlist && !isShortlist) {
      removedShortlistCount += 1;
    }

    if (nextStatus === "recommended" || previousStatus === "recommended") {
      touchedDiscover = true;
    }
    if (
      isDecisionStatus(nextStatus) ||
      (previousStatus !== undefined && isDecisionStatus(previousStatus))
    ) {
      touchedDecisions = true;
    }
  }

  let nextHydratedSlices = params.hydratedSlices;
  let nextWorkspaceShortlistCount = params.workspaceShortlistCount;
  let shouldResetBaselineShortlistIds = false;
  let changed = false;

  const ensureHydratedCopy = () => {
    if (nextHydratedSlices === params.hydratedSlices) {
      nextHydratedSlices = { ...params.hydratedSlices };
    }
  };

  if (addedShortlistCount > 0 || removedShortlistCount > 0) {
    const netShortlistDelta = addedShortlistCount - removedShortlistCount;
    if (nextHydratedSlices.saved) {
      ensureHydratedCopy();
      nextHydratedSlices.saved = false;
      nextWorkspaceShortlistCount = Math.max(
        0,
        params.shortlistTotalCount + netShortlistDelta,
      );
      shouldResetBaselineShortlistIds = true;
      changed = true;
    } else {
      const updatedCount = Math.max(
        0,
        nextWorkspaceShortlistCount + netShortlistDelta,
      );
      if (updatedCount !== nextWorkspaceShortlistCount) {
        nextWorkspaceShortlistCount = updatedCount;
        changed = true;
      }
    }
  }

  if (touchedDiscover && nextHydratedSlices.discover) {
    ensureHydratedCopy();
    nextHydratedSlices.discover = false;
    changed = true;
  }

  if (touchedDecisions && nextHydratedSlices.decisions) {
    ensureHydratedCopy();
    nextHydratedSlices.decisions = false;
    changed = true;
  }

  return {
    hydratedSlices: nextHydratedSlices,
    workspaceShortlistCount: nextWorkspaceShortlistCount,
    shouldResetBaselineShortlistIds,
    changed,
  };
}

export function applySourceEnabledToBookSlices<
  T extends {
    id: number;
    status: string;
    score?: number;
    source_id?: number | null;
    source_enabled?: boolean;
  },
>(
  slices: WorkspaceBookSlices<T>,
  toggle: { id: number; enabled: boolean; isDefault?: boolean },
): {
  serverBooks: T[];
  serverShortlistBooks: T[];
  serverDecisions: T[];
  digestReviewBooks: T[];
  additionalDiscoverBooks: T[];
  additionalDecisionBooks: T[];
  filteredDiscoverBooks: T[];
  queriedDecisionBooks: T[];
  detachedBooks: Map<number, T>;
} {
  const matchesBook = (book: T) =>
    toggle.isDefault
      ? book.source_id == null || book.source_id === toggle.id
      : book.source_id === toggle.id;
  const patchList = (list: readonly T[]): T[] =>
    list.map((book) =>
      matchesBook(book) && book.source_enabled !== toggle.enabled
        ? { ...book, source_enabled: toggle.enabled }
        : book,
    );
  const nextDetached = new Map<number, T>();
  for (const [id, book] of slices.detachedBooks.entries()) {
    nextDetached.set(
      id,
      matchesBook(book) && book.source_enabled !== toggle.enabled
        ? { ...book, source_enabled: toggle.enabled }
        : book,
    );
  }
  return {
    serverBooks: patchList(slices.serverBooks),
    serverShortlistBooks: patchList(slices.serverShortlistBooks ?? []),
    serverDecisions: patchList(slices.serverDecisions),
    digestReviewBooks: patchList(slices.digestReviewBooks),
    additionalDiscoverBooks: patchList(slices.additionalDiscoverBooks),
    additionalDecisionBooks: patchList(slices.additionalDecisionBooks),
    filteredDiscoverBooks: patchList(slices.filteredDiscoverBooks),
    queriedDecisionBooks: patchList(slices.queriedDecisionBooks),
    detachedBooks: nextDetached,
  };
}

export function applyCandidateEligibilityPatchToBook<
  T extends {
    id: number;
    source_id?: number | null;
    source_name?: string | null;
    source_enabled?: boolean;
    source_filter_eligible?: boolean;
    quality_status?: string | null;
    explanation?: string[];
    reason?: string;
  },
>(book: T, patch: CandidateEligibilityPatch): T {
  let changed = false;
  const next: Record<string, unknown> = {};
  if (patch.source_id !== undefined && patch.source_id !== book.source_id) {
    next.source_id = patch.source_id;
    changed = true;
  }
  if (patch.source_name !== undefined && patch.source_name !== book.source_name) {
    next.source_name = patch.source_name;
    changed = true;
  }
  if (
    patch.source_enabled !== undefined &&
    patch.source_enabled !== book.source_enabled
  ) {
    next.source_enabled = patch.source_enabled;
    changed = true;
  }
  if (
    patch.source_filter_eligible !== undefined &&
    patch.source_filter_eligible !== book.source_filter_eligible
  ) {
    next.source_filter_eligible = patch.source_filter_eligible;
    changed = true;
  }
  if (
    patch.quality_status !== undefined &&
    patch.quality_status !== book.quality_status
  ) {
    next.quality_status = patch.quality_status;
    changed = true;
  }
  if (patch.explanation !== undefined) {
    const prevExplanation = book.explanation ?? [];
    const sameExplanation =
      prevExplanation.length === patch.explanation.length &&
      prevExplanation.every((entry, idx) => entry === patch.explanation![idx]);
    if (!sameExplanation) {
      next.explanation = [...patch.explanation];
      changed = true;
    }
    const nextReason = patch.reason ?? patch.explanation.join(" · ");
    if (nextReason !== book.reason) {
      next.reason = nextReason;
      changed = true;
    }
  } else if (patch.reason !== undefined && patch.reason !== book.reason) {
    next.reason = patch.reason;
    changed = true;
  }
  return changed ? ({ ...book, ...next } as T) : book;
}

export function applyCandidateEligibilityToBookSlices<
  T extends {
    id: number;
    status: string;
    score?: number;
    source_id?: number | null;
    source_name?: string | null;
    source_enabled?: boolean;
    source_filter_eligible?: boolean;
    quality_status?: string | null;
    explanation?: string[];
    reason?: string;
  },
>(
  slices: WorkspaceBookSlices<T>,
  patches: readonly CandidateEligibilityPatch[],
): {
  serverBooks: T[];
  serverShortlistBooks: T[];
  serverDecisions: T[];
  digestReviewBooks: T[];
  additionalDiscoverBooks: T[];
  additionalDecisionBooks: T[];
  filteredDiscoverBooks: T[];
  queriedDecisionBooks: T[];
  detachedBooks: Map<number, T>;
} {
  const byId = new Map<number, CandidateEligibilityPatch>();
  for (const patch of patches) {
    if (Number.isInteger(patch.id) && patch.id > 0) {
      byId.set(patch.id, patch);
    }
  }
  const patchList = (list: readonly T[]): T[] =>
    list.map((book) => {
      const patch = byId.get(book.id);
      return patch ? applyCandidateEligibilityPatchToBook(book, patch) : book;
    });
  const nextDetached = new Map<number, T>();
  for (const [id, book] of slices.detachedBooks.entries()) {
    const patch = byId.get(id);
    nextDetached.set(
      id,
      patch ? applyCandidateEligibilityPatchToBook(book, patch) : book,
    );
  }
  return {
    serverBooks: patchList(slices.serverBooks),
    serverShortlistBooks: patchList(slices.serverShortlistBooks ?? []),
    serverDecisions: patchList(slices.serverDecisions),
    digestReviewBooks: patchList(slices.digestReviewBooks),
    additionalDiscoverBooks: patchList(slices.additionalDiscoverBooks),
    additionalDecisionBooks: patchList(slices.additionalDecisionBooks),
    filteredDiscoverBooks: patchList(slices.filteredDiscoverBooks),
    queriedDecisionBooks: patchList(slices.queriedDecisionBooks),
    detachedBooks: nextDetached,
  };
}

export function applyReadHistoryDelta<
  THistory extends {
    id: number;
    title: string;
    author: string;
    rating: number | null;
    read_at: string | null;
  },
>(params: {
  history: readonly THistory[];
  readCount: number;
  delta: ReadHistoryDelta;
  maxRecent?: number;
}): { history: THistory[]; readCount: number } {
  const maxRecent = params.maxRecent ?? 16;
  const existingIndex = params.history.findIndex(
    (item) => item.id === params.delta.id,
  );
  const existingRecord =
    existingIndex >= 0
      ? (params.history[existingIndex] as THistory & {
          additional_authors?: string;
          isbn?: string | null;
          source?: string;
          created_at?: string;
          review?: string;
          review_dimensions?: ReviewDimensions;
          tags?: string[];
          country?: string | null;
          content_warnings?: string | null;
        })
      : undefined;
  const entry = {
    ...(existingRecord ?? {}),
    id: params.delta.id,
    title: params.delta.title,
    author: params.delta.author,
    rating: params.delta.rating,
    read_at: params.delta.read_at,
    ...(params.delta.additional_authors !== undefined
      ? {
          additional_authors:
            params.delta.additional_authors ||
            existingRecord?.additional_authors ||
            "",
        }
      : {}),
    ...(params.delta.isbn !== undefined
      ? { isbn: params.delta.isbn ?? existingRecord?.isbn ?? null }
      : {}),
    ...(params.delta.source !== undefined
      ? { source: params.delta.source }
      : {}),
    ...(params.delta.created_at !== undefined
      ? { created_at: params.delta.created_at }
      : {}),
    ...(params.delta.review !== undefined
      ? { review: params.delta.review }
      : {}),
    ...(params.delta.review_dimensions !== undefined
      ? { review_dimensions: { ...params.delta.review_dimensions } }
      : {}),
    ...(params.delta.tags !== undefined
      ? { tags: [...params.delta.tags] }
      : {}),
    ...(params.delta.country !== undefined
      ? { country: params.delta.country ?? existingRecord?.country ?? null }
      : {}),
    ...(params.delta.content_warnings !== undefined
      ? { content_warnings: params.delta.content_warnings }
      : {}),
  } as THistory;

  const remaining = params.history.filter((item) => item.id !== params.delta.id);
  const nextHistory = [entry, ...remaining].slice(0, maxRecent);
  const nextReadCount =
    params.delta.already_present || existingIndex >= 0
      ? params.readCount
      : params.readCount + 1;

  return {
    history: nextHistory,
    readCount: nextReadCount,
  };
}

export type MergedReadHistoryEntry = {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  read_at: string | null;
  source?: string;
  created_at?: string;
};

export function applyMergedReadHistory<THistory extends MergedReadHistoryEntry>(params: {
  history: readonly THistory[];
  readCount: number;
  merged: THistory;
  absorbedIds: readonly number[];
  maxRecent?: number;
}): { history: THistory[]; readCount: number } {
  const absorbedSet = new Set<number>();
  for (const id of params.absorbedIds) {
    if (id !== params.merged.id) {
      absorbedSet.add(id);
    }
  }

  let keeperFound = false;
  let absorbedFound = false;
  const nextHistory: THistory[] = [];
  for (const item of params.history) {
    if (absorbedSet.has(item.id)) {
      absorbedFound = true;
      continue;
    }
    if (item.id === params.merged.id) {
      keeperFound = true;
      nextHistory.push({
        ...item,
        title: params.merged.title,
        author: params.merged.author,
        rating: params.merged.rating,
        read_at: params.merged.read_at,
        ...(params.merged.source !== undefined
          ? { source: params.merged.source }
          : {}),
        ...(params.merged.created_at !== undefined
          ? { created_at: params.merged.created_at }
          : {}),
      });
    } else {
      nextHistory.push(item);
    }
  }

  if (!keeperFound && absorbedFound) {
    nextHistory.push(params.merged);
  }

  return {
    history:
      keeperFound || absorbedFound
        ? nextHistory
            .sort(compareRecentReadsOrder)
            .slice(0, params.maxRecent ?? 12)
        : nextHistory,
    readCount: Math.max(0, params.readCount - absorbedSet.size),
  };
}

export type DrainedSliceRefillInput = {
  loadedCount: number;
  visibleCount?: number;
  hasMore: boolean;
  loading: boolean;
  pending?: boolean;
  loadError?: string | null;
  hydrated?: boolean;
  hasUncommittedOverrides?: boolean;
};

export function shouldRefillDrainedSlice({
  loadedCount,
  visibleCount = loadedCount,
  hasMore,
  loading,
  pending = false,
  loadError = "",
  hydrated = true,
  hasUncommittedOverrides = false,
}: DrainedSliceRefillInput): boolean {
  if (!hydrated || hasUncommittedOverrides) return false;
  if (loadedCount > 0 || visibleCount > 0) return false;
  if (!hasMore) return false;
  if (loading || pending) return false;
  if (Boolean(loadError?.trim())) return false;
  return true;
}

export function shouldResetReadingHistoryAfterAction(action: string, reloadedWorkspace: boolean) {
  return (
    action.startsWith("read-") ||
    action.startsWith("shortlist-read-") ||
    (action === "goodreads-rss" && reloadedWorkspace) ||
    action === "csv-import" ||
    action === "goodreads-csv" ||
    action === "restore-backup" ||
    action === "embeddings" ||
    action === "rebuild-embeddings"
  );
}

export function isOneTimeSourceCompleted(source: {
  last_scanned_at?: string | null;
  last_attempted_at?: string | null;
  last_status?: string | null;
}): boolean {
  const lastStatus = String(source.last_status ?? "");
  if (lastStatus.startsWith("deferred:")) return false;
  return Boolean(
    source.last_scanned_at ||
      (source.last_attempted_at &&
        (lastStatus === "empty:0" ||
          lastStatus === "filtered:0" ||
          lastStatus === "unverified:0")),
  );
}

export function shouldReloadForSourceToggle<
  T extends { status: string; source_id?: number | null },
>(params: {
  reloadWorkspace?: boolean;
  toggle?: SourceToggleDelta | null;
  activeBooks?: readonly T[];
}): boolean {
  if (params.reloadWorkspace === true) return true;
  const toggle = params.toggle;
  if (!toggle || Boolean(toggle.enabled)) return false;
  if (
    (toggle.demotedCandidates ?? 0) > 0 ||
    (toggle.affectedRecommended ?? 0) > 0 ||
    (toggle.purgedDemo ?? 0) > 0
  ) {
    return true;
  }
  if (!params.activeBooks) return false;
  return params.activeBooks.some(
    (book) =>
      book.status === "recommended" &&
      (toggle.isDefault
        ? book.source_id == null || book.source_id === toggle.id
        : book.source_id === toggle.id),
  );
}
