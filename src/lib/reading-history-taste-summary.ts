import {
  parseCalendarDateParts,
  parsePartialCalendarDate,
} from "./reading-history-dates.js";
import {
  extractReadContributors,
  normalizeContributorKey,
} from "./reading-history-metadata.js";

/** Aligned with engine/afterword_engine/read_profile.py rating tiers. */
export const POSITIVE_RATING_MIN = 3.5;
export const NEGATIVE_RATING_MAX = 2.5;

export type ReadingHistoryStarBandKey = "5" | "4" | "3" | "2" | "1" | "unrated";
export type ReadingHistoryRatingFilter =
  | "all"
  | "rated"
  | ReadingHistoryStarBandKey;
export type ReadingHistoryYearFilter = "all" | "undated" | string;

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

export type TasteSummaryCompletionLike = {
  read_at: string | null;
};

export type TasteSummarySourceItem = {
  author: string;
  additional_authors?: string | null;
  rating: number | null;
  read_at: string | null;
  completions?: readonly TasteSummaryCompletionLike[];
};

export type RatingBandSummary = {
  key: ReadingHistoryStarBandKey;
  label: string;
  count: number;
  percentage: number;
};

export type TopAuthorSummary = {
  key: string;
  name: string;
  bookCount: number;
  ratedCount: number;
  meanRating: number | null;
};

export type ReadingYearSummary = {
  year: string;
  count: number;
  percentage: number;
};

export type ReadingHistoryTasteSummary = {
  totalBooks: number;
  ratedCount: number;
  unratedCount: number;
  meanRating: number | null;
  positiveCount: number;
  positiveShare: number | null;
  ratingBands: RatingBandSummary[];
  topAuthors: TopAuthorSummary[];
  years: ReadingYearSummary[];
  undatedCount: number;
  undatedPercentage: number;
};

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

export function matchesYearFilter(
  item: Pick<TasteSummarySourceItem, "read_at" | "completions">,
  yearFilter: ReadingHistoryYearFilter,
): boolean {
  if (yearFilter === "all") return true;
  const years = extractItemCompletionYears(item);
  if (yearFilter === "undated") {
    return years.every((year) => year === null);
  }
  return years.some((year) => year === yearFilter);
}

export function computeReadingHistoryTasteSummary(
  items: readonly TasteSummarySourceItem[],
): ReadingHistoryTasteSummary {
  const totalBooks = items.length;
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

  const authorMap = new Map<
    string,
    { name: string; bookCount: number; ratedCount: number; ratingSum: number }
  >();
  const yearCounts = new Map<string, number>();

  for (const item of items) {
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

    const itemYears = extractItemCompletionYears(item);
    for (const year of itemYears) {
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

  const ratingBands: RatingBandSummary[] = STAR_BAND_DEFINITIONS.map((def) => {
    const count = bandCounts[def.key];
    return {
      key: def.key,
      label: def.label,
      count,
      percentage: totalBooks > 0 ? (count / totalBooks) * 100 : 0,
    };
  });

  const topAuthors: TopAuthorSummary[] = Array.from(authorMap.entries())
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

  return {
    totalBooks,
    ratedCount,
    unratedCount,
    meanRating,
    positiveCount,
    positiveShare,
    ratingBands,
    topAuthors,
    years,
    undatedCount,
    undatedPercentage,
  };
}
