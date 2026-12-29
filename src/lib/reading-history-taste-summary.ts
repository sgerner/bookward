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
import type { ReadingGoal } from "./reading-goals.js";
import {
  parseCalendarDateParts,
  parsePartialCalendarDate,
} from "./reading-history-dates.js";
import {
  extractReadContributors,
  normalizeContributorKey,
} from "./reading-history-metadata.js";
import {
  computeWorldCoverageSummary,
  type WorldCoverageSummary,
} from "./world-coverage.js";

/** Aligned with engine/afterword_engine/read_profile.py rating tiers. */
export const POSITIVE_RATING_MIN = 3.5;
export const NEGATIVE_RATING_MAX = 2.5;

export type ReadingHistoryStarBandKey = "5" | "4" | "3" | "2" | "1" | "unrated";
export type ReadingHistoryRatingFilter =
  | "all"
  | "rated"
  | ReadingHistoryStarBandKey;
export type ReadingHistoryLengthBucketKey = "short" | "medium" | "long" | "unknown";
export type ReadingHistoryLengthFilter = "all" | ReadingHistoryLengthBucketKey;
export type ReadingHistoryYearFilter = "all" | "undated" | string;

export type TasteSummaryCompletionLike = {
  read_at: string | null;
  book_format?: BookFormat | string | null;
  audio_minutes?: number | null;
};

export type StarBandDefinition = {
  readonly key: ReadingHistoryStarBandKey;
  readonly label: string;
};

export const STAR_BAND_DEFINITIONS: readonly StarBandDefinition[] = [
  { key: "5", label: "5★ (4.5–5)" },
  { key: "4", label: "4★ (3.5–4.25)" },
  { key: "3", label: "3★ (2.75–3.25)" },
  { key: "2", label: "2★ (1.5–2.5)" },
  { key: "1", label: "1★ (0.25–1.25)" },
  { key: "unrated", label: "Unrated" },
] as const;

export type LengthBucketDefinition = {
  readonly key: ReadingHistoryLengthBucketKey;
  readonly label: string;
};

export const LENGTH_BUCKET_DEFINITIONS: readonly LengthBucketDefinition[] = [
  { key: "short", label: "Short (<300p)" },
  { key: "medium", label: "Medium (300–499p)" },
  { key: "long", label: "Long (500p+)" },
  { key: "unknown", label: "Unknown" },
] as const;

export type TasteSummarySourceItem = {
  author: string;
  additional_authors?: string | null;
  rating: number | null;
  read_at: string | null;
  completions?: readonly TasteSummaryCompletionLike[];
  page_count?: number | null;
  audio_minutes?: number | null;
  genres?: readonly string[] | null;
  book_format?: BookFormat | string | null;
  moods?: readonly string[] | null;
  pace?: string | null;
  recommended_by?: string | null;
  translator?: string | null;
  original_language?: string | null;
  country?: string | null;
};

export type RatingBandSummary = {
  key: ReadingHistoryStarBandKey;
  label: string;
  count: number;
  percentage: number;
};

export type LengthBucketSummary = {
  key: ReadingHistoryLengthBucketKey;
  label: string;
  count: number;
  percentage: number;
};

export type TopGenreSummary = {
  key: string;
  name: string;
  count: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type MoodSummary = {
  key: BookMood;
  label: string;
  count: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type PaceSummary = {
  key: BookPace;
  label: string;
  count: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type FormatSummaryKey = BookFormat | "unspecified";

export type FormatSummary = {
  key: FormatSummaryKey;
  label: string;
  count: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type TopAuthorSummary = {
  key: string;
  name: string;
  bookCount: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type TopRecommenderSummary = {
  key: string;
  name: string;
  bookCount: number;
  ratedCount: number;
  positiveCount: number;
  meanRating: number | null;
  hitRate: number | null;
  percentage: number;
};

export type ReadingYearSummary = {
  year: string;
  count: number;
  percentage: number;
};

export type ReadingHistoryTasteSummary = {
  totalBooks: number;
  totalPages: number;
  booksWithPageCount: number;
  averagePages: number | null;
  ratedCount: number;
  unratedCount: number;
  meanRating: number | null;
  positiveCount: number;
  positiveShare: number | null;
  ratingBands: RatingBandSummary[];
  lengthBuckets: LengthBucketSummary[];
  topGenres: TopGenreSummary[];
  moods: MoodSummary[];
  paces: PaceSummary[];
  formats: FormatSummary[];
  topAuthors: TopAuthorSummary[];
  topRecommenders: TopRecommenderSummary[];
  years: ReadingYearSummary[];
  undatedCount: number;
  undatedPercentage: number;
  worldCoverage: WorldCoverageSummary;
};

const MOOD_LABEL_BY_KEY = new Map<BookMood, string>(
  MOOD_OPTIONS.map((opt) => [opt.value, opt.label]),
);

function parseValidRating(rating: number | null | undefined): number | null {
  if (
    typeof rating !== "number" ||
    !Number.isFinite(rating) ||
    rating <= 0 ||
    rating > 5
  ) {
    return null;
  }
  return rating;
}

function parseValidPageCount(
  pageCount: number | null | undefined,
): number | null {
  if (
    typeof pageCount !== "number" ||
    !Number.isFinite(pageCount) ||
    pageCount <= 0
  ) {
    return null;
  }
  return Math.round(pageCount);
}

export function classifyRatingBand(
  rating: number | null | undefined,
): ReadingHistoryStarBandKey {
  const valid = parseValidRating(rating);
  if (valid === null) return "unrated";
  if (valid >= 4.5) return "5";
  if (valid >= POSITIVE_RATING_MIN) return "4";
  if (valid > NEGATIVE_RATING_MAX) return "3";
  if (valid >= 1.5) return "2";
  return "1";
}

export function classifyBookLength(
  pageCount: number | null | undefined,
): ReadingHistoryLengthBucketKey {
  const valid = parseValidPageCount(pageCount);
  if (valid === null) return "unknown";
  if (matchesBookLength(valid, "short")) return "short";
  if (matchesBookLength(valid, "medium")) return "medium";
  if (matchesBookLength(valid, "long")) return "long";
  return "unknown";
}

export function normalizeGenreKey(genre: string): string {
  return genre.trim().replace(/\s+/g, " ").toLowerCase();
}

/**
 * Extracts a 4-digit completion year strictly from `read_at` (`YYYY`, `YYYY-MM`,
 * `YYYY-MM-DD`, slash-delimited equivalents, or ISO datetime prefix).
 * Returns `null` when `read_at` is missing or unparseable; never uses `created_at`.
 */
export function extractCompletionYear(
  readAt: string | null | undefined,
): string | null {
  if (!readAt) return null;
  const trimmed = readAt.trim();
  if (!trimmed) return null;

  const partial = parsePartialCalendarDate(trimmed);
  if (partial) {
    return String(partial.year);
  }

  const normalizedSlashes = trimmed.replace(/\//g, "-");
  if (/^\d{4}-\d{2}-\d{2}$/.test(normalizedSlashes)) {
    const parts = parseCalendarDateParts(normalizedSlashes);
    return parts ? String(parts.year) : null;
  }

  if (/^\d{4}-\d{2}-\d{2}[ T]/.test(normalizedSlashes)) {
    const parts = parseCalendarDateParts(normalizedSlashes.slice(0, 10));
    return parts ? String(parts.year) : null;
  }

  return null;
}

export function matchesRatingFilter(
  item: Pick<TasteSummarySourceItem, "rating">,
  filter: ReadingHistoryRatingFilter,
): boolean {
  if (filter === "all") return true;
  const valid = parseValidRating(item.rating);
  if (filter === "rated") return valid !== null;
  if (filter === "unrated") return valid === null;
  return classifyRatingBand(valid) === filter;
}

export function matchesLengthFilter(
  item: Pick<TasteSummarySourceItem, "page_count">,
  filter: ReadingHistoryLengthFilter,
): boolean {
  if (filter === "all") return true;
  return classifyBookLength(item.page_count) === filter;
}

export function matchesGenreFilter(
  item: Pick<TasteSummarySourceItem, "genres">,
  genreKey: string | null,
): boolean {
  if (!genreKey) return true;
  if (!Array.isArray(item.genres) || item.genres.length === 0) return false;
  return item.genres.some(
    (genre) => typeof genre === "string" && normalizeGenreKey(genre) === genreKey,
  );
}

function extractItemCompletionYears(
  item: Pick<TasteSummarySourceItem, "read_at" | "completions">,
): Array<string | null> {
  if (Array.isArray(item.completions) && item.completions.length > 0) {
    return item.completions.map((completion) =>
      extractCompletionYear(completion.read_at),
    );
  }
  return [extractCompletionYear(item.read_at)];
}

export function matchesAuthorFilter(
  item: Pick<TasteSummarySourceItem, "author" | "additional_authors">,
  authorKey: string | null,
): boolean {
  if (!authorKey) return true;
  const contributors = extractReadContributors(
    item.author,
    item.additional_authors,
  );
  return contributors.some(
    (contributor) => normalizeContributorKey(contributor) === authorKey,
  );
}

export function matchesYearFilter(
  item: Pick<TasteSummarySourceItem, "read_at" | "completions">,
  yearFilter: ReadingHistoryYearFilter,
): boolean {
  if (yearFilter === "all") return true;
  const years = extractItemCompletionYears(item);
  if (yearFilter === "undated") return years.some((year) => year === null);
  return years.some((year) => year === yearFilter);
}

export function computeReadingHistoryTasteSummary(
  items: readonly TasteSummarySourceItem[],
): ReadingHistoryTasteSummary {
  const totalBooks = items.length;
  let totalPages = 0;
  let booksWithPageCount = 0;
  let ratedCount = 0;
  let ratingSum = 0;
  let positiveCount = 0;
  let undatedCount = 0;

  const bandCounts: Record<ReadingHistoryStarBandKey, number> = {
    "5": 0,
    "4": 0,
    "3": 0,
    "2": 0,
    "1": 0,
    unrated: 0,
  };

  const lengthCounts: Record<ReadingHistoryLengthBucketKey, number> = {
    short: 0,
    medium: 0,
    long: 0,
    unknown: 0,
  };

  const genreMap = new Map<
    string,
    { name: string; count: number; ratedCount: number; ratingSum: number }
  >();
  const moodMap = new Map<
    BookMood,
    { label: string; count: number; ratedCount: number; ratingSum: number }
  >();
  const paceStats: Record<
    BookPace,
    { count: number; ratedCount: number; ratingSum: number }
  > = {
    slow: { count: 0, ratedCount: 0, ratingSum: 0 },
    medium: { count: 0, ratedCount: 0, ratingSum: 0 },
    fast: { count: 0, ratedCount: 0, ratingSum: 0 },
  };
  const formatStats: Record<
    FormatSummaryKey,
    { count: number; ratedCount: number; ratingSum: number }
  > = {
    print: { count: 0, ratedCount: 0, ratingSum: 0 },
    ebook: { count: 0, ratedCount: 0, ratingSum: 0 },
    audiobook: { count: 0, ratedCount: 0, ratingSum: 0 },
    unspecified: { count: 0, ratedCount: 0, ratingSum: 0 },
  };

  const authorMap = new Map<
    string,
    { name: string; bookCount: number; ratedCount: number; ratingSum: number }
  >();
  const recommenderMap = new Map<
    string,
    {
      name: string;
      bookCount: number;
      ratedCount: number;
      positiveCount: number;
      ratingSum: number;
    }
  >();
  const yearCounts = new Map<string, number>();

  for (const item of items) {
    const validPages = parseValidPageCount(item.page_count);
    if (validPages !== null) {
      totalPages += validPages;
      booksWithPageCount += 1;
    }
    lengthCounts[classifyBookLength(validPages)] += 1;

    const validRating = parseValidRating(item.rating);
    const band = classifyRatingBand(validRating);
    bandCounts[band] += 1;

    if (validRating !== null) {
      ratedCount += 1;
      ratingSum += validRating;
      if (validRating >= POSITIVE_RATING_MIN) {
        positiveCount += 1;
      }
    }

    if (Array.isArray(item.genres) && item.genres.length > 0) {
      const seenGenres = new Set<string>();
      for (const rawGenre of item.genres) {
        if (typeof rawGenre !== "string") continue;
        const cleaned = rawGenre.trim().replace(/\s+/g, " ");
        if (!cleaned) continue;
        const key = cleaned.toLowerCase();
        if (seenGenres.has(key)) continue;
        seenGenres.add(key);
        let bucket = genreMap.get(key);
        if (!bucket) {
          bucket = { name: cleaned, count: 0, ratedCount: 0, ratingSum: 0 };
          genreMap.set(key, bucket);
        }
        bucket.count += 1;
        if (validRating !== null) {
          bucket.ratedCount += 1;
          bucket.ratingSum += validRating;
        }
      }
    }

    const normalizedMoods = normalizeMoods(item.moods);
    for (const mood of normalizedMoods) {
      let bucket = moodMap.get(mood);
      if (!bucket) {
        bucket = {
          label: MOOD_LABEL_BY_KEY.get(mood) ?? mood,
          count: 0,
          ratedCount: 0,
          ratingSum: 0,
        };
        moodMap.set(mood, bucket);
      }
      bucket.count += 1;
      if (validRating !== null) {
        bucket.ratedCount += 1;
        bucket.ratingSum += validRating;
      }
    }

    const normalizedPace = normalizePace(item.pace);
    if (normalizedPace !== null) {
      const paceBucket = paceStats[normalizedPace];
      paceBucket.count += 1;
      if (validRating !== null) {
        paceBucket.ratedCount += 1;
        paceBucket.ratingSum += validRating;
      }
    }

    const formatKey: FormatSummaryKey =
      normalizeBookFormat(item.book_format) ?? "unspecified";
    const formatBucket = formatStats[formatKey];
    formatBucket.count += 1;
    if (validRating !== null) {
      formatBucket.ratedCount += 1;
      formatBucket.ratingSum += validRating;
    }

    const contributors = extractReadContributors(
      item.author,
      item.additional_authors,
    );
    for (const contributor of contributors) {
      const key = normalizeContributorKey(contributor);
      if (!key) continue;
      let bucket = authorMap.get(key);
      if (!bucket) {
        bucket = {
          name: contributor,
          bookCount: 0,
          ratedCount: 0,
          ratingSum: 0,
        };
        authorMap.set(key, bucket);
      }
      bucket.bookCount += 1;
      if (validRating !== null) {
        bucket.ratedCount += 1;
        bucket.ratingSum += validRating;
      }
    }

    if (typeof item.recommended_by === "string") {
      const cleanedRecommender = item.recommended_by
        .replace(/[\r\n]+/g, " ")
        .replace(/\s+/g, " ")
        .trim();
      if (cleanedRecommender) {
        const recommenderKey = cleanedRecommender.toLowerCase();
        let recBucket = recommenderMap.get(recommenderKey);
        if (!recBucket) {
          recBucket = {
            name: cleanedRecommender,
            bookCount: 0,
            ratedCount: 0,
            positiveCount: 0,
            ratingSum: 0,
          };
          recommenderMap.set(recommenderKey, recBucket);
        }
        recBucket.bookCount += 1;
        if (validRating !== null) {
          recBucket.ratedCount += 1;
          recBucket.ratingSum += validRating;
          if (validRating >= POSITIVE_RATING_MIN) {
            recBucket.positiveCount += 1;
          }
        }
      }
    }

    for (const year of extractItemCompletionYears(item)) {
      if (year === null) {
        undatedCount += 1;
      } else {
        yearCounts.set(year, (yearCounts.get(year) ?? 0) + 1);
      }
    }
  }

  const unratedCount = totalBooks - ratedCount;
  const meanRating = ratedCount > 0 ? ratingSum / ratedCount : null;
  const positiveShare = ratedCount > 0 ? positiveCount / ratedCount : null;
  const averagePages =
    booksWithPageCount > 0 ? totalPages / booksWithPageCount : null;

  const ratingBands: RatingBandSummary[] = STAR_BAND_DEFINITIONS.map((def) => {
    const count = bandCounts[def.key];
    return {
      key: def.key,
      label: def.label,
      count,
      percentage: totalBooks > 0 ? (count / totalBooks) * 100 : 0,
    };
  });

  const lengthBuckets: LengthBucketSummary[] = LENGTH_BUCKET_DEFINITIONS.map(
    (def) => {
      const count = lengthCounts[def.key];
      return {
        key: def.key,
        label: def.label,
        count,
        percentage: totalBooks > 0 ? (count / totalBooks) * 100 : 0,
      };
    },
  );

  const topGenres: TopGenreSummary[] = Array.from(genreMap.entries())
    .map(([key, bucket]) => ({
      key,
      name: bucket.name,
      count: bucket.count,
      ratedCount: bucket.ratedCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
      percentage: totalBooks > 0 ? (bucket.count / totalBooks) * 100 : 0,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) {
        return right.count - left.count;
      }
      return left.name.localeCompare(right.name);
    })
    .slice(0, 5);

  const moods: MoodSummary[] = Array.from(moodMap.entries())
    .map(([key, bucket]) => ({
      key,
      label: bucket.label,
      count: bucket.count,
      ratedCount: bucket.ratedCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
      percentage: totalBooks > 0 ? (bucket.count / totalBooks) * 100 : 0,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) {
        return right.count - left.count;
      }
      const leftMean = left.meanRating ?? -1;
      const rightMean = right.meanRating ?? -1;
      if (rightMean !== leftMean) {
        return rightMean - leftMean;
      }
      return left.label.localeCompare(right.label);
    });

  const paces: PaceSummary[] = PACE_OPTIONS.map((opt) => {
    const bucket = paceStats[opt.value];
    return {
      key: opt.value,
      label: opt.label,
      count: bucket.count,
      ratedCount: bucket.ratedCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
      percentage: totalBooks > 0 ? (bucket.count / totalBooks) * 100 : 0,
    };
  });

  const formats: FormatSummary[] = [
    ...BOOK_FORMAT_OPTIONS.map((opt) => {
      const bucket = formatStats[opt.value];
      return {
        key: opt.value as FormatSummaryKey,
        label: opt.label,
        count: bucket.count,
        ratedCount: bucket.ratedCount,
        meanRating:
          bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
        percentage: totalBooks > 0 ? (bucket.count / totalBooks) * 100 : 0,
      };
    }),
    {
      key: "unspecified" as FormatSummaryKey,
      label: "Unspecified",
      count: formatStats.unspecified.count,
      ratedCount: formatStats.unspecified.ratedCount,
      meanRating:
        formatStats.unspecified.ratedCount > 0
          ? formatStats.unspecified.ratingSum /
            formatStats.unspecified.ratedCount
          : null,
      percentage:
        totalBooks > 0
          ? (formatStats.unspecified.count / totalBooks) * 100
          : 0,
    },
  ];

  const sortedAuthors = Array.from(authorMap.entries())
    .map(([key, bucket]) => ({
      key,
      name: bucket.name,
      bookCount: bucket.bookCount,
      ratedCount: bucket.ratedCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
    }))
    .sort((left, right) => {
      if (right.bookCount !== left.bookCount) {
        return right.bookCount - left.bookCount;
      }
      const leftMean = left.meanRating ?? -1;
      const rightMean = right.meanRating ?? -1;
      if (rightMean !== leftMean) {
        return rightMean - leftMean;
      }
      return left.name.localeCompare(right.name);
    })
    .slice(0, 5);

  const maxAuthorBookCount = Math.max(
    ...sortedAuthors.map((author) => author.bookCount),
    0,
  );
  const topAuthors: TopAuthorSummary[] = sortedAuthors.map((author) => ({
    ...author,
    percentage:
      maxAuthorBookCount > 0
        ? (author.bookCount / maxAuthorBookCount) * 100
        : 0,
  }));

  const sortedRecommenders = Array.from(recommenderMap.entries())
    .map(([key, bucket]) => ({
      key,
      name: bucket.name,
      bookCount: bucket.bookCount,
      ratedCount: bucket.ratedCount,
      positiveCount: bucket.positiveCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
      hitRate:
        bucket.ratedCount > 0 ? bucket.positiveCount / bucket.ratedCount : null,
    }))
    .sort((left, right) => {
      if (right.bookCount !== left.bookCount) {
        return right.bookCount - left.bookCount;
      }
      const leftMean = left.meanRating ?? -1;
      const rightMean = right.meanRating ?? -1;
      if (rightMean !== leftMean) {
        return rightMean - leftMean;
      }
      return left.name.localeCompare(right.name);
    })
    .slice(0, 5);

  const maxRecommenderBookCount = Math.max(
    ...sortedRecommenders.map((recommender) => recommender.bookCount),
    0,
  );
  const topRecommenders: TopRecommenderSummary[] = sortedRecommenders.map(
    (recommender) => ({
      ...recommender,
      percentage:
        maxRecommenderBookCount > 0
          ? (recommender.bookCount / maxRecommenderBookCount) * 100
          : 0,
    }),
  );

  const sortedYearEntries = Array.from(yearCounts.entries()).sort(
    ([leftYear], [rightYear]) => Number(rightYear) - Number(leftYear),
  );
  const maxYearBucket = Math.max(
    undatedCount,
    ...sortedYearEntries.map(([, count]) => count),
    0,
  );

  const years: ReadingYearSummary[] = sortedYearEntries.map(([year, count]) => ({
    year,
    count,
    percentage: maxYearBucket > 0 ? (count / maxYearBucket) * 100 : 0,
  }));

  const undatedPercentage =
    maxYearBucket > 0 ? (undatedCount / maxYearBucket) * 100 : 0;
  const worldCoverage = computeWorldCoverageSummary(items);

  return {
    totalBooks,
    totalPages,
    booksWithPageCount,
    averagePages,
    ratedCount,
    unratedCount,
    meanRating,
    positiveCount,
    positiveShare,
    ratingBands,
    lengthBuckets,
    topGenres,
    moods,
    paces,
    formats,
    topAuthors,
    topRecommenders,
    years,
    undatedCount,
    undatedPercentage,
    worldCoverage,
  };
}

export type YearlyReadingGoalProgress = {
  year: string;
  booksRead: number;
  pagesRead: number;
  booksWithPageCount: number;
  listeningMinutes: number;
  listeningHours: number;
  booksWithAudioMinutes: number;
  booksTarget: number | null;
  pagesTarget: number | null;
  hoursTarget: number | null;
  booksPercent: number | null;
  pagesPercent: number | null;
  hoursPercent: number | null;
  hasGoal: boolean;
};

export function computeYearlyReadingGoalProgress(
  items: readonly TasteSummarySourceItem[],
  year: string,
  goal: ReadingGoal | null | undefined,
): YearlyReadingGoalProgress {
  let booksRead = 0;
  let pagesRead = 0;
  let booksWithPageCount = 0;
  let listeningMinutes = 0;
  let booksWithAudioMinutes = 0;

  for (const item of items) {
    const parentAudio = normalizeAudioMinutes(item.audio_minutes);
    const matchedCompletions: Array<{ audioMinutes: number | null }> = [];
    if (Array.isArray(item.completions) && item.completions.length > 0) {
      for (const completion of item.completions) {
        if (extractCompletionYear(completion.read_at) !== year) continue;
        const explicitFormat = normalizeBookFormat(completion.book_format);
        const explicitAudio = normalizeAudioMinutes(completion.audio_minutes);
        const effectiveAudio =
          explicitAudio ??
          (explicitFormat !== null && explicitFormat !== "audiobook"
            ? null
            : parentAudio);
        matchedCompletions.push({ audioMinutes: effectiveAudio });
      }
    } else if (extractCompletionYear(item.read_at) === year) {
      matchedCompletions.push({ audioMinutes: parentAudio });
    }

    const completionsInYear = matchedCompletions.length;
    if (completionsInYear <= 0) continue;
    booksRead += completionsInYear;
    const validPages = parseValidPageCount(item.page_count);
    if (validPages !== null) {
      pagesRead += validPages * completionsInYear;
      booksWithPageCount += completionsInYear;
    }
    for (const completion of matchedCompletions) {
      if (completion.audioMinutes !== null) {
        listeningMinutes += completion.audioMinutes;
        booksWithAudioMinutes += 1;
      }
    }
  }

  const listeningHours = listeningMinutes / 60;
  const booksTarget =
    typeof goal?.books_target === "number" && goal.books_target > 0
      ? goal.books_target
      : null;
  const pagesTarget =
    typeof goal?.pages_target === "number" && goal.pages_target > 0
      ? goal.pages_target
      : null;
  const hoursTarget =
    typeof goal?.hours_target === "number" && goal.hours_target > 0
      ? goal.hours_target
      : null;

  return {
    year,
    booksRead,
    pagesRead,
    booksWithPageCount,
    listeningMinutes,
    listeningHours,
    booksWithAudioMinutes,
    booksTarget,
    pagesTarget,
    hoursTarget,
    booksPercent:
      booksTarget !== null
        ? Math.min(100, (booksRead / booksTarget) * 100)
        : null,
    pagesPercent:
      pagesTarget !== null
        ? Math.min(100, (pagesRead / pagesTarget) * 100)
        : null,
    hoursPercent:
      hoursTarget !== null
        ? Math.min(100, (listeningHours / hoursTarget) * 100)
        : null,
    hasGoal: booksTarget !== null || pagesTarget !== null || hoursTarget !== null,
  };
}

export type YearlyReadingGoalMetadataGaps = {
  missingPageCount: number;
  missingAudioMinutes: number;
};

export function computeYearlyReadingGoalMetadataGaps(
  items: readonly TasteSummarySourceItem[],
  year: string,
): YearlyReadingGoalMetadataGaps {
  let missingPageCount = 0;
  let missingAudioMinutes = 0;

  for (const item of items) {
    const completedInYear = extractItemCompletionYears(item).some(
      (entryYear) => entryYear === year,
    );
    if (!completedInYear) continue;
    if (parseValidPageCount(item.page_count) === null) {
      missingPageCount += 1;
    }
    if (
      normalizeBookFormat(item.book_format) === "audiobook" &&
      normalizeAudioMinutes(item.audio_minutes) === null
    ) {
      missingAudioMinutes += 1;
    }
  }

  return {
    missingPageCount,
    missingAudioMinutes,
  };
}
