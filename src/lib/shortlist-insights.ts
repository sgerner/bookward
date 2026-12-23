import { normalizeAudioMinutes } from "./audio-duration.js";
import {
  BOOK_FORMAT_OPTIONS,
  normalizeBookFormat,
  type BookFormat,
} from "./book-format.js";
import {
  MOOD_OPTIONS,
  PACE_OPTIONS,
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPace,
} from "./mood-pace.js";
import { matchesBookLength } from "./page-state.js";
import {
  SHORTLIST_TIME_BUDGET_DEFINITIONS,
  classifyTimeBudgetBucket,
  estimateBookFinishTime,
  estimateListeningMinutes,
  normalizeReadingSpeedPreferences,
  type ReadingSpeedPreferences,
  type ShortlistTimeBudgetKey,
} from "./reading-time.js";
import { parseSavedAtMs } from "./shortlist-picker.js";

const DAY_MS = 86_400_000;
const AGE_UNDER_30_DAYS_LIMIT = 30;
const AGE_1_TO_6_MONTHS_LIMIT = 180;
const AGE_6_TO_12_MONTHS_LIMIT = 365;

export const DEFAULT_MAX_TOP_GENRES = 8;
export const DEFAULT_MAX_TOP_MOODS = 8;

export type ShortlistAgeBucketKey =
  | "under_30d"
  | "1_to_6m"
  | "6_to_12m"
  | "over_1y"
  | "unknown";

export type ShortlistAgeBucketFilter = "" | ShortlistAgeBucketKey;

export type ShortlistFormatBucketKey = BookFormat | "unspecified";

export type ShortlistLengthBucketKey = "short" | "medium" | "long" | "unknown";

export type ShortlistAgeBucketDefinition = {
  readonly key: ShortlistAgeBucketKey;
  readonly label: string;
};

export const SHORTLIST_AGE_BUCKET_DEFINITIONS: readonly ShortlistAgeBucketDefinition[] =
  [
    { key: "under_30d", label: "< 30 days" },
    { key: "1_to_6m", label: "1-6 months" },
    { key: "6_to_12m", label: "6-12 months" },
    { key: "over_1y", label: "1+ year" },
    { key: "unknown", label: "Unknown date" },
  ] as const;

const AGE_BUCKET_LABELS = new Map<ShortlistAgeBucketKey, string>(
  SHORTLIST_AGE_BUCKET_DEFINITIONS.map((def) => [def.key, def.label]),
);

export type ShortlistFormatBucketDefinition = {
  readonly key: ShortlistFormatBucketKey;
  readonly label: string;
};

export const SHORTLIST_FORMAT_BUCKET_DEFINITIONS: readonly ShortlistFormatBucketDefinition[] =
  [
    ...BOOK_FORMAT_OPTIONS.map((opt) => ({
      key: opt.value as ShortlistFormatBucketKey,
      label: opt.label,
    })),
    { key: "unspecified", label: "Unspecified" },
  ] as const;

export type ShortlistLengthBucketDefinition = {
  readonly key: ShortlistLengthBucketKey;
  readonly label: string;
};

export const SHORTLIST_LENGTH_BUCKET_DEFINITIONS: readonly ShortlistLengthBucketDefinition[] =
  [
    { key: "short", label: "Short (<300p)" },
    { key: "medium", label: "Medium (300–499p)" },
    { key: "long", label: "Long (500p+)" },
    { key: "unknown", label: "Unknown" },
  ] as const;

export type ShortlistInsightsSourceBook = {
  saved_at?: string | null;
  owned?: boolean | null;
  book_format?: BookFormat | string | null;
  page_count?: number | null;
  audio_minutes?: number | null;
  genres?: readonly string[] | null;
  moods?: readonly (BookMood | string)[] | null;
  pace?: BookPace | string | null;
};

export type ShortlistBucketSummary<K extends string> = {
  key: K;
  label: string;
  count: number;
  percentage: number;
};

export type ShortlistTopGenreSummary = {
  key: string;
  name: string;
  count: number;
  percentage: number;
};

export type ShortlistInsightsSummary = {
  totalBooks: number;
  ownedCount: number;
  ownedPercentage: number;
  staleCount: number;
  totalAudioMinutes: number;
  adjustedAudioMinutes: number;
  booksWithAudioDuration: number;
  speedPreferences: ReadingSpeedPreferences;
  ageBuckets: ShortlistBucketSummary<ShortlistAgeBucketKey>[];
  formatBuckets: ShortlistBucketSummary<ShortlistFormatBucketKey>[];
  lengthBuckets: ShortlistBucketSummary<ShortlistLengthBucketKey>[];
  timeBudgetBuckets: ShortlistBucketSummary<ShortlistTimeBudgetKey>[];
  topGenres: ShortlistTopGenreSummary[];
  paceBuckets: ShortlistBucketSummary<BookPace>[];
  topMoods: ShortlistBucketSummary<BookMood>[];
};

export type ComputeShortlistInsightsOptions = {
  nowMs?: number;
  maxTopGenres?: number;
  maxTopMoods?: number;
  speedPreferences?: Partial<ReadingSpeedPreferences> | null;
};

export function classifyShortlistAgeBucket(
  savedAt: string | null | undefined,
  nowMs: number = Date.now(),
): ShortlistAgeBucketKey {
  const savedAtMs = parseSavedAtMs(savedAt);
  if (savedAtMs === null) return "unknown";
  const elapsedDays = (nowMs - savedAtMs) / DAY_MS;
  if (elapsedDays < AGE_UNDER_30_DAYS_LIMIT) return "under_30d";
  if (elapsedDays < AGE_1_TO_6_MONTHS_LIMIT) return "1_to_6m";
  if (elapsedDays < AGE_6_TO_12_MONTHS_LIMIT) return "6_to_12m";
  return "over_1y";
}

export function matchesShortlistAgeBucket(
  savedAt: string | null | undefined,
  bucket: ShortlistAgeBucketFilter,
  nowMs: number = Date.now(),
): boolean {
  if (!bucket) return true;
  return classifyShortlistAgeBucket(savedAt, nowMs) === bucket;
}

export function formatShortlistAgeBucketLabel(
  bucket: ShortlistAgeBucketFilter,
): string {
  if (!bucket) return "";
  return AGE_BUCKET_LABELS.get(bucket) ?? "";
}

function classifyShortlistLength(
  pageCount: number | null | undefined,
): ShortlistLengthBucketKey {
  if (matchesBookLength(pageCount, "short")) return "short";
  if (matchesBookLength(pageCount, "medium")) return "medium";
  if (matchesBookLength(pageCount, "long")) return "long";
  return "unknown";
}

function toPercentage(count: number, total: number): number {
  if (total <= 0 || count <= 0) return 0;
  return Math.round((count / total) * 1000) / 10;
}

export function computeShortlistInsights(
  books: readonly ShortlistInsightsSourceBook[],
  options: ComputeShortlistInsightsOptions = {},
): ShortlistInsightsSummary {
  const nowMs = options.nowMs ?? Date.now();
  const maxTopGenres = options.maxTopGenres ?? DEFAULT_MAX_TOP_GENRES;
  const maxTopMoods = options.maxTopMoods ?? DEFAULT_MAX_TOP_MOODS;
  const speedPreferences = normalizeReadingSpeedPreferences(
    options.speedPreferences,
  );
  const totalBooks = books.length;

  let ownedCount = 0;
  let totalAudioMinutes = 0;
  let adjustedAudioMinutes = 0;
  let booksWithAudioDuration = 0;

  const ageCounts: Record<ShortlistAgeBucketKey, number> = {
    under_30d: 0,
    "1_to_6m": 0,
    "6_to_12m": 0,
    over_1y: 0,
    unknown: 0,
  };

  const formatCounts: Record<ShortlistFormatBucketKey, number> = {
    print: 0,
    ebook: 0,
    audiobook: 0,
    unspecified: 0,
  };

  const lengthCounts: Record<ShortlistLengthBucketKey, number> = {
    short: 0,
    medium: 0,
    long: 0,
    unknown: 0,
  };

  const timeBudgetCounts: Record<ShortlistTimeBudgetKey, number> = {
    under_4h: 0,
    "4_to_8h": 0,
    "8_to_15h": 0,
    over_15h: 0,
    unknown: 0,
  };

  const paceCounts: Record<BookPace, number> = {
    slow: 0,
    medium: 0,
    fast: 0,
  };

  const moodCounts = new Map<BookMood, number>();
  const genreMap = new Map<string, { name: string; count: number }>();

  for (const book of books) {
    if (book.owned) {
      ownedCount += 1;
    }

    const ageKey = classifyShortlistAgeBucket(book.saved_at, nowMs);
    ageCounts[ageKey] += 1;

    const normalizedFormat = normalizeBookFormat(book.book_format);
    formatCounts[normalizedFormat ?? "unspecified"] += 1;

    const lengthKey = classifyShortlistLength(book.page_count);
    lengthCounts[lengthKey] += 1;

    const audioMinutes = normalizeAudioMinutes(book.audio_minutes);
    if (audioMinutes !== null) {
      totalAudioMinutes += audioMinutes;
      adjustedAudioMinutes +=
        estimateListeningMinutes(
          audioMinutes,
          speedPreferences.audioPlaybackSpeed,
        ) ?? 0;
      booksWithAudioDuration += 1;
    }

    const timeEstimate = estimateBookFinishTime(book, speedPreferences);
    const timeBudgetKey = classifyTimeBudgetBucket(
      timeEstimate.effectiveMinutes,
    );
    timeBudgetCounts[timeBudgetKey] += 1;

    const normalizedPace = normalizePace(book.pace);
    if (normalizedPace) {
      paceCounts[normalizedPace] += 1;
    }

    for (const mood of normalizeMoods(book.moods)) {
      moodCounts.set(mood, (moodCounts.get(mood) ?? 0) + 1);
    }

    if (Array.isArray(book.genres) && book.genres.length > 0) {
      const seenGenres = new Set<string>();
      for (const rawGenre of book.genres) {
        if (typeof rawGenre !== "string") continue;
        const cleaned = rawGenre.trim().replace(/\s+/g, " ");
        if (!cleaned) continue;
        const key = cleaned.toLowerCase();
        if (seenGenres.has(key)) continue;
        seenGenres.add(key);
        let entry = genreMap.get(key);
        if (!entry) {
          entry = { name: cleaned, count: 0 };
          genreMap.set(key, entry);
        }
        entry.count += 1;
      }
    }
  }

  const staleCount = ageCounts["6_to_12m"] + ageCounts.over_1y;
  const ownedPercentage =
    totalBooks > 0 ? Math.round((ownedCount / totalBooks) * 100) : 0;

  const ageBuckets: ShortlistBucketSummary<ShortlistAgeBucketKey>[] =
    SHORTLIST_AGE_BUCKET_DEFINITIONS.map((def) => ({
      key: def.key,
      label: def.label,
      count: ageCounts[def.key],
      percentage: toPercentage(ageCounts[def.key], totalBooks),
    }));

  const formatBuckets: ShortlistBucketSummary<ShortlistFormatBucketKey>[] =
    SHORTLIST_FORMAT_BUCKET_DEFINITIONS.map((def) => ({
      key: def.key,
      label: def.label,
      count: formatCounts[def.key],
      percentage: toPercentage(formatCounts[def.key], totalBooks),
    }));

  const lengthBuckets: ShortlistBucketSummary<ShortlistLengthBucketKey>[] =
    SHORTLIST_LENGTH_BUCKET_DEFINITIONS.map((def) => ({
      key: def.key,
      label: def.label,
      count: lengthCounts[def.key],
      percentage: toPercentage(lengthCounts[def.key], totalBooks),
    }));

  const timeBudgetBuckets: ShortlistBucketSummary<ShortlistTimeBudgetKey>[] =
    SHORTLIST_TIME_BUDGET_DEFINITIONS.map((def) => ({
      key: def.key,
      label: def.label,
      count: timeBudgetCounts[def.key],
      percentage: toPercentage(timeBudgetCounts[def.key], totalBooks),
    }));

  const topGenres: ShortlistTopGenreSummary[] = [...genreMap.entries()]
    .map(([key, entry]) => ({
      key,
      name: entry.name,
      count: entry.count,
      percentage: toPercentage(entry.count, totalBooks),
    }))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.name.localeCompare(right.name, "en");
    })
    .slice(0, Math.max(0, maxTopGenres));

  const paceBuckets: ShortlistBucketSummary<BookPace>[] = PACE_OPTIONS.map(
    (opt) => ({
      key: opt.value,
      label: opt.label,
      count: paceCounts[opt.value],
      percentage: toPercentage(paceCounts[opt.value], totalBooks),
    }),
  );

  const topMoods: ShortlistBucketSummary<BookMood>[] = MOOD_OPTIONS.map(
    (opt) => {
      const count = moodCounts.get(opt.value) ?? 0;
      return {
        key: opt.value,
        label: opt.label,
        count,
        percentage: toPercentage(count, totalBooks),
      };
    },
  )
    .filter((entry) => entry.count > 0)
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.label.localeCompare(right.label, "en");
    })
    .slice(0, Math.max(0, maxTopMoods));

  return {
    totalBooks,
    ownedCount,
    ownedPercentage,
    staleCount,
    totalAudioMinutes,
    adjustedAudioMinutes,
    booksWithAudioDuration,
    speedPreferences,
    ageBuckets,
    formatBuckets,
    lengthBuckets,
    timeBudgetBuckets,
    topGenres,
    paceBuckets,
    topMoods,
  };
}
