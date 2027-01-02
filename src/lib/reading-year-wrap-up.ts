import {
  formatAudioDuration,
  formatListeningHours,
  normalizeAudioMinutes,
} from "./audio-duration.js";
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
import {
  computeYearScopedSpending,
  type YearScopedSpendingSummary,
  type SpendingSourceItem,
} from "./book-spending.js";
import {
  formatDnfReasonLabel,
  isRevisitLaterDnfBook,
  normalizeDnfAffectsTaste,
  normalizeDnfReason,
  type DnfReason,
} from "./dnf-reasons.js";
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
  computeYearlyReadingGoalProgress,
  type MoodSummary,
  type PaceSummary,
  type TasteSummarySourceItem,
  type TopAuthorSummary,
  type TopGenreSummary,
  type YearlyReadingGoalProgress,
} from "./reading-history-taste-summary.js";
import {
  computeWorldCoverageSummary,
  type WorldCoverageSummary,
} from "./world-coverage.js";
import {
  computeDeweyBreakdown,
  type ClassificationSourceItem,
  type DeweyBreakdownSummary,
} from "./call-numbers.js";

export type CompletionDatePrecision = "day" | "month" | "year";

export type ParsedCompletionDate = {
  year: string;
  month: number | null;
  day: number | null;
  precision: CompletionDatePrecision;
  sortKey: string;
};

export type WrapUpCompletionLike = {
  id?: number;
  read_at: string | null;
  rating?: number | null;
  book_format?: BookFormat | string | null;
  narrator?: string | null;
  audio_minutes?: number | null;
};

export type WrapUpSourceItem = Omit<TasteSummarySourceItem, "completions"> &
  Pick<SpendingSourceItem, "copies"> &
  ClassificationSourceItem & {
    id?: number;
    title: string;
    completions?: readonly WrapUpCompletionLike[];
    book_format?: BookFormat | string | null;
    owned?: boolean | null;
    is_favorite?: boolean | null;
    cover_url?: string | null;
    acquisition_source?: string | null;
    acquired_at?: string | null;
    purchase_price?: string | null;
  };

export type WrapUpDnfDecisionItem = {
  id?: number;
  title?: string;
  author?: string;
  status: string;
  dnf_reason?: DnfReason | string | null;
  affects_taste?: boolean | null;
};

export type MonthlyReadingBucket = {
  month: number;
  shortLabel: string;
  label: string;
  count: number;
  percentage: number;
};

export type FormatMixKey = BookFormat | "unspecified";

export type FormatMixBucket = {
  key: FormatMixKey;
  label: string;
  count: number;
  ratedCount: number;
  meanRating: number | null;
  percentage: number;
};

export type OwnershipSplit = {
  ownedCount: number;
  notOwnedCount: number;
  ownedPercentage: number;
  notOwnedPercentage: number;
};

export type DnfReasonCount = {
  key: string;
  label: string;
  count: number;
  situational: boolean;
};

export type DnfWrapUpSummary = {
  totalCount: number;
  situationalCount: number;
  tasteAffectingCount: number;
  byReason: DnfReasonCount[];
  hasMoreUnloaded: boolean;
};

export type YearlyBookHighlight = {
  id?: number;
  title: string;
  author: string;
  rating: number | null;
  pageCount: number | null;
  audioMinutes?: number | null;
  isFavorite?: boolean;
};

export type BusiestMonthHighlight = {
  count: number;
  months: MonthlyReadingBucket[];
  label: string;
};

export type ReadingYearWrapUp = {
  year: string;
  totalCompletions: number;
  uniqueBooksFinished: number;
  rereadCompletions: number;
  totalPages: number;
  completionsWithPageCount: number;
  averagePages: number | null;
  totalListeningMinutes: number;
  totalListeningHours: number;
  formattedListeningHours: string;
  completionsWithAudioMinutes: number;
  averageListeningMinutes: number | null;
  ratedCount: number;
  unratedCount: number;
  meanRating: number | null;
  goalProgress: YearlyReadingGoalProgress;
  months: MonthlyReadingBucket[];
  yearOnlyCount: number;
  formatMix: FormatMixBucket[];
  ownership: OwnershipSplit;
  dnf: DnfWrapUpSummary;
  favoriteBooks: YearlyBookHighlight[];
  highestRatedBooks: YearlyBookHighlight[];
  longestBook: YearlyBookHighlight | null;
  shortestBook: YearlyBookHighlight | null;
  longestAudiobook: YearlyBookHighlight | null;
  shortestAudiobook: YearlyBookHighlight | null;
  busiestMonth: BusiestMonthHighlight | null;
  topGenres: TopGenreSummary[];
  topAuthors: TopAuthorSummary[];
  moods: MoodSummary[];
  paces: PaceSummary[];
  spending: YearScopedSpendingSummary;
  worldCoverage: WorldCoverageSummary;
  deweyBreakdown: DeweyBreakdownSummary;
};

export type WrapUpDimensionShift = {
  key: string;
  label: string;
  primaryCount: number;
  baselineCount: number;
  countDelta: number;
  primaryPercentage: number;
  baselinePercentage: number;
  percentageDelta: number;
  primaryMeanRating: number | null;
  baselineMeanRating: number | null;
  ratingDelta: number | null;
};

export type ReadingYearWrapUpComparison = {
  primaryYear: string;
  baselineYear: string;
  completionsDelta: number;
  uniqueBooksDelta: number;
  totalPagesDelta: number;
  listeningMinutesDelta: number;
  listeningHoursDelta: number;
  meanRatingDelta: number | null;
  formatShifts: WrapUpDimensionShift[];
  moodShifts: WrapUpDimensionShift[];
  paceShifts: WrapUpDimensionShift[];
};

const MOOD_LABEL_BY_KEY = new Map<BookMood, string>(
  MOOD_OPTIONS.map((opt) => [opt.value, opt.label]),
);

const MONTH_DEFINITIONS: ReadonlyArray<{
  month: number;
  shortLabel: string;
  label: string;
}> = [
  { month: 1, shortLabel: "Jan", label: "January" },
  { month: 2, shortLabel: "Feb", label: "February" },
  { month: 3, shortLabel: "Mar", label: "March" },
  { month: 4, shortLabel: "Apr", label: "April" },
  { month: 5, shortLabel: "May", label: "May" },
  { month: 6, shortLabel: "Jun", label: "June" },
  { month: 7, shortLabel: "Jul", label: "July" },
  { month: 8, shortLabel: "Aug", label: "August" },
  { month: 9, shortLabel: "Sep", label: "September" },
  { month: 10, shortLabel: "Oct", label: "October" },
  { month: 11, shortLabel: "Nov", label: "November" },
  { month: 12, shortLabel: "Dec", label: "December" },
];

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

/**
 * Parses an explicit `read_at` string (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`,
 * slash-delimited equivalents, or ISO datetime prefix) into year, optional month,
 * and precision. Never inspects `created_at`.
 */
export function extractCompletionDatePrecision(
  readAt: string | null | undefined,
): ParsedCompletionDate | null {
  if (!readAt) return null;
  const trimmed = readAt.trim();
  if (!trimmed) return null;

  const partial = parsePartialCalendarDate(trimmed);
  if (partial) {
    const yearStr = String(partial.year);
    if (partial.kind === "year") {
      return {
        year: yearStr,
        month: null,
        day: null,
        precision: "year",
        sortKey: `${yearStr}-00-00`,
      };
    }
    const mm = String(partial.month).padStart(2, "0");
    return {
      year: yearStr,
      month: partial.month,
      day: null,
      precision: "month",
      sortKey: `${yearStr}-${mm}-00`,
    };
  }

  const normalizedSlashes = trimmed.replace(/\//g, "-");
  if (/^\d{4}-\d{2}-\d{2}$/.test(normalizedSlashes)) {
    const parts = parseCalendarDateParts(normalizedSlashes);
    if (!parts) return null;
    return {
      year: String(parts.year),
      month: parts.month,
      day: parts.day,
      precision: "day",
      sortKey: parts.iso,
    };
  }

  if (/^\d{4}-\d{2}-\d{2}[ T]/.test(normalizedSlashes)) {
    const parts = parseCalendarDateParts(normalizedSlashes.slice(0, 10));
    if (!parts) return null;
    return {
      year: String(parts.year),
      month: parts.month,
      day: parts.day,
      precision: "day",
      sortKey: parts.iso,
    };
  }

  return null;
}

export type IndexedCompletion = {
  parsed: ParsedCompletionDate | null;
  rating: number | null;
  format: BookFormat | null;
  audioMinutes: number | null;
  originalIndex: number;
};

function resolveCompletionAudioMinutes(
  completionAudioMinutes: number | null | undefined,
  completionFormat: BookFormat | null,
  parentAudioMinutes: number | null,
): number | null {
  const explicit = normalizeAudioMinutes(completionAudioMinutes);
  if (explicit !== null) return explicit;
  if (completionFormat !== null && completionFormat !== "audiobook") {
    return null;
  }
  return parentAudioMinutes;
}

export function resolveChronologicalCompletions(
  item: Pick<
    WrapUpSourceItem,
    "read_at" | "rating" | "completions" | "book_format" | "audio_minutes"
  >,
): IndexedCompletion[] {
  const itemRating = parseValidRating(item.rating);
  const parentFormat = normalizeBookFormat(item.book_format);
  const parentAudioMinutes = normalizeAudioMinutes(item.audio_minutes);
  const rawList: IndexedCompletion[] =
    Array.isArray(item.completions) && item.completions.length > 0
      ? item.completions.map((completion, index) => {
          const explicitFormat = normalizeBookFormat(completion.book_format);
          return {
            parsed: extractCompletionDatePrecision(completion.read_at),
            rating: parseValidRating(completion.rating) ?? itemRating,
            format: explicitFormat ?? parentFormat,
            audioMinutes: resolveCompletionAudioMinutes(
              completion.audio_minutes,
              explicitFormat,
              parentAudioMinutes,
            ),
            originalIndex: index,
          };
        })
      : [
          {
            parsed: extractCompletionDatePrecision(item.read_at),
            rating: itemRating,
            format: parentFormat,
            audioMinutes: parentAudioMinutes,
            originalIndex: 0,
          },
        ];

  return rawList.sort((left, right) => {
    if (left.parsed && right.parsed) {
      if (left.parsed.sortKey !== right.parsed.sortKey) {
        return left.parsed.sortKey.localeCompare(right.parsed.sortKey);
      }
      return left.originalIndex - right.originalIndex;
    }
    if (left.parsed) return -1;
    if (right.parsed) return 1;
    return left.originalIndex - right.originalIndex;
  });
}

/**
 * Returns all 4-digit years that have at least one explicit completion date,
 * sorted descending (most recent year first).
 */
export function collectWrapUpYears(
  items: readonly Pick<WrapUpSourceItem, "read_at" | "completions">[],
): string[] {
  const years = new Set<string>();
  for (const item of items) {
    if (Array.isArray(item.completions) && item.completions.length > 0) {
      for (const completion of item.completions) {
        const parsed = extractCompletionDatePrecision(completion.read_at);
        if (parsed) years.add(parsed.year);
      }
    } else {
      const parsed = extractCompletionDatePrecision(item.read_at);
      if (parsed) years.add(parsed.year);
    }
  }
  return Array.from(years).sort((left, right) => Number(right) - Number(left));
}

export function summarizeDnfDecisions(
  decisions: readonly WrapUpDnfDecisionItem[] = [],
  hasMoreUnloaded = false,
): DnfWrapUpSummary {
  let situationalCount = 0;
  let tasteAffectingCount = 0;
  const reasonMap = new Map<
    string,
    { label: string; count: number; situational: boolean }
  >();

  for (const item of decisions) {
    if (item.status !== "dnf") continue;
    const normalizedReason = normalizeDnfReason(item.dnf_reason);
    const normalizedAffectsTaste = normalizeDnfAffectsTaste(item.affects_taste);
    const situational = isRevisitLaterDnfBook({
      status: item.status,
      dnf_reason: normalizedReason,
      affects_taste: normalizedAffectsTaste,
    });

    if (situational) {
      situationalCount += 1;
    } else {
      tasteAffectingCount += 1;
    }

    const reasonKey = normalizedReason ?? "unspecified";
    const reasonLabel = formatDnfReasonLabel(normalizedReason) ?? "Unspecified";
    const bucketKey = `${reasonKey}:${situational ? "s" : "t"}`;
    const existing = reasonMap.get(bucketKey);
    if (existing) {
      existing.count += 1;
    } else {
      reasonMap.set(bucketKey, {
        label: reasonLabel,
        count: 1,
        situational,
      });
    }
  }

  const byReason: DnfReasonCount[] = Array.from(reasonMap.entries())
    .map(([key, bucket]) => ({
      key,
      label: bucket.label,
      count: bucket.count,
      situational: bucket.situational,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.label.localeCompare(right.label);
    });

  return {
    totalCount: situationalCount + tasteAffectingCount,
    situationalCount,
    tasteAffectingCount,
    byReason,
    hasMoreUnloaded: Boolean(hasMoreUnloaded),
  };
}

export function computeReadingYearWrapUp(
  items: readonly WrapUpSourceItem[],
  year: string,
  options?: {
    goal?: ReadingGoal | null;
    dnfDecisions?: readonly WrapUpDnfDecisionItem[];
    decisionsHasMore?: boolean;
  },
): ReadingYearWrapUp {
  const monthCounts = new Array<number>(12).fill(0);
  let yearOnlyCount = 0;
  let totalCompletions = 0;
  let uniqueBooksFinished = 0;
  let rereadCompletions = 0;
  let totalPages = 0;
  let completionsWithPageCount = 0;
  let totalListeningMinutes = 0;
  let completionsWithAudioMinutes = 0;
  let ratedCount = 0;
  let ratingSum = 0;

  const formatStats: Record<
    FormatMixKey,
    { count: number; ratedCount: number; ratingSum: number }
  > = {
    print: { count: 0, ratedCount: 0, ratingSum: 0 },
    ebook: { count: 0, ratedCount: 0, ratingSum: 0 },
    audiobook: { count: 0, ratedCount: 0, ratingSum: 0 },
    unspecified: { count: 0, ratedCount: 0, ratingSum: 0 },
  };
  let ownedCount = 0;
  let notOwnedCount = 0;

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
  const authorMap = new Map<
    string,
    { name: string; bookCount: number; ratedCount: number; ratingSum: number }
  >();

  const finishedBooks: YearlyBookHighlight[] = [];
  const finishedSourceItems: WrapUpSourceItem[] = [];

  for (const item of items) {
    const orderedCompletions = resolveChronologicalCompletions(item);
    const matchedInYear: Array<{
      parsed: ParsedCompletionDate;
      rating: number | null;
      format: BookFormat | null;
      audioMinutes: number | null;
      isReread: boolean;
    }> = [];

    for (let index = 0; index < orderedCompletions.length; index += 1) {
      const entry = orderedCompletions[index];
      if (!entry.parsed || entry.parsed.year !== year) continue;
      matchedInYear.push({
        parsed: entry.parsed,
        rating: entry.rating,
        format: entry.format,
        audioMinutes: entry.audioMinutes,
        isReread: index > 0,
      });
    }

    if (matchedInYear.length === 0) continue;

    uniqueBooksFinished += 1;
    finishedSourceItems.push(item);
    const validPages = parseValidPageCount(item.page_count);
    let bestBookRating: number | null = null;
    let bestBookAudioMinutes: number | null = null;

    for (const completion of matchedInYear) {
      totalCompletions += 1;
      if (completion.isReread) {
        rereadCompletions += 1;
      }

      if (completion.parsed.month !== null) {
        monthCounts[completion.parsed.month - 1] += 1;
      } else {
        yearOnlyCount += 1;
      }

      if (validPages !== null) {
        totalPages += validPages;
        completionsWithPageCount += 1;
      }

      if (completion.audioMinutes !== null) {
        totalListeningMinutes += completion.audioMinutes;
        completionsWithAudioMinutes += 1;
        if (
          bestBookAudioMinutes === null ||
          completion.audioMinutes > bestBookAudioMinutes
        ) {
          bestBookAudioMinutes = completion.audioMinutes;
        }
      }

      if (completion.rating !== null) {
        ratedCount += 1;
        ratingSum += completion.rating;
        if (bestBookRating === null || completion.rating > bestBookRating) {
          bestBookRating = completion.rating;
        }
      }

      const formatBucket = formatStats[completion.format ?? "unspecified"];
      formatBucket.count += 1;
      if (completion.rating !== null) {
        formatBucket.ratedCount += 1;
        formatBucket.ratingSum += completion.rating;
      }
    }

    if (item.owned === true) {
      ownedCount += 1;
    } else {
      notOwnedCount += 1;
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
        if (bestBookRating !== null) {
          bucket.ratedCount += 1;
          bucket.ratingSum += bestBookRating;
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
      if (bestBookRating !== null) {
        bucket.ratedCount += 1;
        bucket.ratingSum += bestBookRating;
      }
    }

    const normalizedPace = normalizePace(item.pace);
    if (normalizedPace !== null) {
      const paceBucket = paceStats[normalizedPace];
      paceBucket.count += 1;
      if (bestBookRating !== null) {
        paceBucket.ratedCount += 1;
        paceBucket.ratingSum += bestBookRating;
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
      if (bestBookRating !== null) {
        bucket.ratedCount += 1;
        bucket.ratingSum += bestBookRating;
      }
    }

    finishedBooks.push({
      id: item.id,
      title: item.title,
      author: item.author,
      rating: bestBookRating,
      pageCount: validPages,
      audioMinutes: bestBookAudioMinutes,
      ...(item.is_favorite === true ? { isFavorite: true } : {}),
    });
  }

  const maxMonthlyCount = Math.max(...monthCounts, 0);
  const months: MonthlyReadingBucket[] = MONTH_DEFINITIONS.map((def, index) => {
    const count = monthCounts[index];
    return {
      month: def.month,
      shortLabel: def.shortLabel,
      label: def.label,
      count,
      percentage: maxMonthlyCount > 0 ? (count / maxMonthlyCount) * 100 : 0,
    };
  });

  const busiestMonth: BusiestMonthHighlight | null =
    maxMonthlyCount > 0
      ? (() => {
          const peakMonths = months.filter((m) => m.count === maxMonthlyCount);
          return {
            count: maxMonthlyCount,
            months: peakMonths,
            label: peakMonths.map((m) => m.label).join(", "),
          };
        })()
      : null;

  const formatMix: FormatMixBucket[] = [
    ...BOOK_FORMAT_OPTIONS.map((opt) => {
      const bucket = formatStats[opt.value];
      return {
        key: opt.value as FormatMixKey,
        label: opt.label,
        count: bucket.count,
        ratedCount: bucket.ratedCount,
        meanRating:
          bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
        percentage:
          totalCompletions > 0
            ? (bucket.count / totalCompletions) * 100
            : 0,
      };
    }),
    {
      key: "unspecified" as FormatMixKey,
      label: "Unspecified",
      count: formatStats.unspecified.count,
      ratedCount: formatStats.unspecified.ratedCount,
      meanRating:
        formatStats.unspecified.ratedCount > 0
          ? formatStats.unspecified.ratingSum /
            formatStats.unspecified.ratedCount
          : null,
      percentage:
        totalCompletions > 0
          ? (formatStats.unspecified.count / totalCompletions) * 100
          : 0,
    },
  ];

  const ownership: OwnershipSplit = {
    ownedCount,
    notOwnedCount,
    ownedPercentage:
      uniqueBooksFinished > 0 ? (ownedCount / uniqueBooksFinished) * 100 : 0,
    notOwnedPercentage:
      uniqueBooksFinished > 0 ? (notOwnedCount / uniqueBooksFinished) * 100 : 0,
  };

  const favoriteBooks = finishedBooks
    .filter((book) => book.isFavorite === true)
    .sort((left, right) => {
      const ratingDiff = (right.rating ?? -1) - (left.rating ?? -1);
      if (ratingDiff !== 0) return ratingDiff;
      const pageDiff = (right.pageCount ?? 0) - (left.pageCount ?? 0);
      if (pageDiff !== 0) return pageDiff;
      return left.title.localeCompare(right.title);
    });

  const ratedBooks = finishedBooks
    .filter((book) => book.rating !== null)
    .sort((left, right) => {
      const ratingDiff = (right.rating ?? 0) - (left.rating ?? 0);
      if (ratingDiff !== 0) return ratingDiff;
      const pageDiff = (right.pageCount ?? 0) - (left.pageCount ?? 0);
      if (pageDiff !== 0) return pageDiff;
      return left.title.localeCompare(right.title);
    });
  const highestRatedBooks = ratedBooks.slice(0, 3);

  const booksWithPages = finishedBooks.filter((book) => book.pageCount !== null);
  const longestBook =
    booksWithPages.length > 0
      ? [...booksWithPages].sort((left, right) => {
          const diff = (right.pageCount ?? 0) - (left.pageCount ?? 0);
          return diff !== 0 ? diff : left.title.localeCompare(right.title);
        })[0]
      : null;
  const shortestBook =
    booksWithPages.length > 0
      ? [...booksWithPages].sort((left, right) => {
          const diff = (left.pageCount ?? 0) - (right.pageCount ?? 0);
          return diff !== 0 ? diff : left.title.localeCompare(right.title);
        })[0]
      : null;

  const booksWithAudio = finishedBooks.filter(
    (book) => book.audioMinutes !== null && book.audioMinutes !== undefined,
  );
  const longestAudiobook =
    booksWithAudio.length > 0
      ? [...booksWithAudio].sort((left, right) => {
          const diff = (right.audioMinutes ?? 0) - (left.audioMinutes ?? 0);
          return diff !== 0 ? diff : left.title.localeCompare(right.title);
        })[0]
      : null;
  const shortestAudiobook =
    booksWithAudio.length > 0
      ? [...booksWithAudio].sort((left, right) => {
          const diff = (left.audioMinutes ?? 0) - (right.audioMinutes ?? 0);
          return diff !== 0 ? diff : left.title.localeCompare(right.title);
        })[0]
      : null;

  const topGenres: TopGenreSummary[] = Array.from(genreMap.entries())
    .map(([key, bucket]) => ({
      key,
      name: bucket.name,
      count: bucket.count,
      ratedCount: bucket.ratedCount,
      meanRating:
        bucket.ratedCount > 0 ? bucket.ratingSum / bucket.ratedCount : null,
      percentage:
        uniqueBooksFinished > 0
          ? (bucket.count / uniqueBooksFinished) * 100
          : 0,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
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
      percentage:
        uniqueBooksFinished > 0
          ? (bucket.count / uniqueBooksFinished) * 100
          : 0,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      const leftMean = left.meanRating ?? -1;
      const rightMean = right.meanRating ?? -1;
      if (rightMean !== leftMean) return rightMean - leftMean;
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
      percentage:
        uniqueBooksFinished > 0
          ? (bucket.count / uniqueBooksFinished) * 100
          : 0,
    };
  });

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
      if (rightMean !== leftMean) return rightMean - leftMean;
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

  const unratedCount = totalCompletions - ratedCount;
  const meanRating = ratedCount > 0 ? ratingSum / ratedCount : null;
  const averagePages =
    completionsWithPageCount > 0 ? totalPages / completionsWithPageCount : null;
  const totalListeningHours = totalListeningMinutes / 60;
  const formattedListeningHours = formatListeningHours(totalListeningMinutes);
  const averageListeningMinutes =
    completionsWithAudioMinutes > 0
      ? totalListeningMinutes / completionsWithAudioMinutes
      : null;

  const goalProgress = computeYearlyReadingGoalProgress(
    items,
    year,
    options?.goal ?? null,
  );
  const dnf = summarizeDnfDecisions(
    options?.dnfDecisions ?? [],
    options?.decisionsHasMore ?? false,
  );
  const spending = computeYearScopedSpending(items, year, {
    finishedItemsInYear: finishedSourceItems,
  });
  const worldCoverage = computeWorldCoverageSummary(finishedSourceItems);
  const deweyBreakdown = computeDeweyBreakdown(finishedSourceItems);

  return {
    year,
    totalCompletions,
    uniqueBooksFinished,
    rereadCompletions,
    totalPages,
    completionsWithPageCount,
    averagePages,
    totalListeningMinutes,
    totalListeningHours,
    formattedListeningHours,
    completionsWithAudioMinutes,
    averageListeningMinutes,
    ratedCount,
    unratedCount,
    meanRating,
    goalProgress,
    months,
    yearOnlyCount,
    formatMix,
    ownership,
    dnf,
    favoriteBooks,
    highestRatedBooks,
    longestBook,
    shortestBook,
    longestAudiobook,
    shortestAudiobook,
    busiestMonth,
    topGenres,
    topAuthors,
    moods,
    paces,
    spending,
    worldCoverage,
    deweyBreakdown,
  };
}

function buildDimensionShifts(
  primaryBuckets: ReadonlyArray<{
    key: string;
    label: string;
    count: number;
    percentage: number;
    meanRating: number | null;
  }>,
  baselineBuckets: ReadonlyArray<{
    key: string;
    label: string;
    count: number;
    percentage: number;
    meanRating: number | null;
  }>,
  options?: { preserveOrder?: boolean },
): WrapUpDimensionShift[] {
  const primaryByKey = new Map(primaryBuckets.map((b) => [b.key, b]));
  const baselineByKey = new Map(baselineBuckets.map((b) => [b.key, b]));
  const orderedKeys: string[] = [];
  const seen = new Set<string>();

  for (const bucket of primaryBuckets) {
    if (!seen.has(bucket.key)) {
      seen.add(bucket.key);
      orderedKeys.push(bucket.key);
    }
  }
  for (const bucket of baselineBuckets) {
    if (!seen.has(bucket.key)) {
      seen.add(bucket.key);
      orderedKeys.push(bucket.key);
    }
  }

  const shifts: WrapUpDimensionShift[] = orderedKeys.map((key) => {
    const primary = primaryByKey.get(key);
    const baseline = baselineByKey.get(key);
    const primaryCount = primary?.count ?? 0;
    const baselineCount = baseline?.count ?? 0;
    const primaryPercentage = primary?.percentage ?? 0;
    const baselinePercentage = baseline?.percentage ?? 0;
    const primaryMeanRating = primary?.meanRating ?? null;
    const baselineMeanRating = baseline?.meanRating ?? null;
    return {
      key,
      label: primary?.label ?? baseline?.label ?? key,
      primaryCount,
      baselineCount,
      countDelta: primaryCount - baselineCount,
      primaryPercentage,
      baselinePercentage,
      percentageDelta: primaryPercentage - baselinePercentage,
      primaryMeanRating,
      baselineMeanRating,
      ratingDelta:
        primaryMeanRating !== null && baselineMeanRating !== null
          ? primaryMeanRating - baselineMeanRating
          : null,
    };
  });

  if (!options?.preserveOrder) {
    shifts.sort((left, right) => {
      const absDiff = Math.abs(right.countDelta) - Math.abs(left.countDelta);
      if (absDiff !== 0) return absDiff;
      const totalDiff =
        right.primaryCount +
        right.baselineCount -
        (left.primaryCount + left.baselineCount);
      if (totalDiff !== 0) return totalDiff;
      return left.label.localeCompare(right.label);
    });
  }

  return shifts;
}

export function compareReadingYearWrapUps(
  primary: ReadingYearWrapUp,
  baseline: ReadingYearWrapUp,
): ReadingYearWrapUpComparison {
  const listeningMinutesDelta =
    primary.totalListeningMinutes - baseline.totalListeningMinutes;
  return {
    primaryYear: primary.year,
    baselineYear: baseline.year,
    completionsDelta: primary.totalCompletions - baseline.totalCompletions,
    uniqueBooksDelta:
      primary.uniqueBooksFinished - baseline.uniqueBooksFinished,
    totalPagesDelta: primary.totalPages - baseline.totalPages,
    listeningMinutesDelta,
    listeningHoursDelta: listeningMinutesDelta / 60,
    meanRatingDelta:
      primary.meanRating !== null && baseline.meanRating !== null
        ? primary.meanRating - baseline.meanRating
        : null,
    formatShifts: buildDimensionShifts(primary.formatMix, baseline.formatMix, {
      preserveOrder: true,
    }),
    moodShifts: buildDimensionShifts(primary.moods, baseline.moods),
    paceShifts: buildDimensionShifts(primary.paces, baseline.paces, {
      preserveOrder: true,
    }),
  };
}

function formatNumber(value: number): string {
  return value.toLocaleString("en-US");
}

function formatPercent(value: number): string {
  return `${Math.round(value)}%`;
}

function formatRatingValue(value: number): string {
  return Number.isInteger(value) ? `${value}.0` : value.toFixed(2).replace(/0$/, "");
}

export function buildWrapUpMarkdownFilename(year: string): string {
  const safeYear = /^\d{4}$/.test(year.trim()) ? year.trim() : "summary";
  return `bookward-${safeYear}-reading-wrap-up.md`;
}

function formatSignedInteger(value: number): string {
  if (value > 0) return `+${formatNumber(value)}`;
  if (value < 0) return `-${formatNumber(Math.abs(value))}`;
  return "0";
}

function formatSignedRatingDelta(value: number): string {
  const fixed = Math.abs(value).toFixed(2);
  if (value > 0) return `+${fixed}★`;
  if (value < 0) return `-${fixed}★`;
  return "0.00★";
}

function formatSignedHoursDelta(minutesDelta: number): string {
  const absFormatted = formatListeningHours(Math.abs(minutesDelta));
  if (minutesDelta > 0) return `+${absFormatted} hrs`;
  if (minutesDelta < 0) return `-${absFormatted} hrs`;
  return "0 hrs";
}

export function formatReadingYearWrapUpMarkdown(
  wrapUp: ReadingYearWrapUp,
  comparison?: ReadingYearWrapUpComparison | null,
): string {
  const lines: string[] = [];
  lines.push(
    comparison
      ? `# ${wrapUp.year} Reading Wrap-Up (vs ${comparison.baselineYear})`
      : `# ${wrapUp.year} Reading Wrap-Up`,
  );
  lines.push("");

  lines.push("## Overview");
  lines.push("");
  lines.push(
    `- **Total completions:** ${formatNumber(wrapUp.totalCompletions)} (${formatNumber(wrapUp.uniqueBooksFinished)} unique ${wrapUp.uniqueBooksFinished === 1 ? "book" : "books"}${wrapUp.rereadCompletions > 0 ? `, ${formatNumber(wrapUp.rereadCompletions)} ${wrapUp.rereadCompletions === 1 ? "reread" : "rereads"}` : ""})`,
  );
  if (wrapUp.completionsWithPageCount > 0) {
    lines.push(
      `- **Total pages:** ${formatNumber(wrapUp.totalPages)} (avg ${formatNumber(Math.round(wrapUp.averagePages ?? 0))} pages across ${formatNumber(wrapUp.completionsWithPageCount)} ${wrapUp.completionsWithPageCount === 1 ? "completion" : "completions"} with page count)`,
    );
  } else {
    lines.push("- **Total pages:** Not recorded");
  }
  if (wrapUp.completionsWithAudioMinutes > 0) {
    lines.push(
      `- **Listening time:** ${wrapUp.formattedListeningHours} hours (${formatAudioDuration(wrapUp.totalListeningMinutes)} across ${formatNumber(wrapUp.completionsWithAudioMinutes)} ${wrapUp.completionsWithAudioMinutes === 1 ? "audiobook" : "audiobooks"} with duration)`,
    );
  }
  if (wrapUp.meanRating !== null) {
    lines.push(
      `- **Average rating:** ${wrapUp.meanRating.toFixed(2)} / 5 (${formatNumber(wrapUp.ratedCount)} rated, ${formatNumber(wrapUp.unratedCount)} unrated)`,
    );
  } else {
    lines.push(`- **Average rating:** Unrated (${formatNumber(wrapUp.unratedCount)} unrated)`);
  }

  if (wrapUp.goalProgress.hasGoal) {
    const goalParts: string[] = [];
    if (wrapUp.goalProgress.booksTarget !== null) {
      goalParts.push(
        `${formatNumber(wrapUp.goalProgress.booksRead)} / ${formatNumber(wrapUp.goalProgress.booksTarget)} books (${formatPercent(wrapUp.goalProgress.booksPercent ?? 0)})`,
      );
    }
    if (wrapUp.goalProgress.pagesTarget !== null) {
      goalParts.push(
        `${formatNumber(wrapUp.goalProgress.pagesRead)} / ${formatNumber(wrapUp.goalProgress.pagesTarget)} pages (${formatPercent(wrapUp.goalProgress.pagesPercent ?? 0)})`,
      );
    }
    if (wrapUp.goalProgress.hoursTarget !== null) {
      goalParts.push(
        `${formatListeningHours(wrapUp.goalProgress.listeningMinutes)} / ${formatNumber(wrapUp.goalProgress.hoursTarget)} listening hours (${formatPercent(wrapUp.goalProgress.hoursPercent ?? 0)})`,
      );
    }
    lines.push(`- **Yearly goal:** ${goalParts.join(" · ")}`);
  }
  lines.push("");

  lines.push("## Monthly Cadence");
  lines.push("");
  lines.push("| Month | Completions |");
  lines.push("| --- | ---: |");
  for (const bucket of wrapUp.months) {
    lines.push(`| ${bucket.label} | ${formatNumber(bucket.count)} |`);
  }
  if (wrapUp.yearOnlyCount > 0) {
    lines.push("");
    lines.push(
      `- **Year-only dates (${wrapUp.year}):** ${formatNumber(wrapUp.yearOnlyCount)} ${wrapUp.yearOnlyCount === 1 ? "completion" : "completions"} (included in yearly total, excluded from monthly bars)`,
    );
  }
  lines.push("");

  lines.push("## Format & Ownership");
  lines.push("");
  lines.push("### Format Mix");
  for (const bucket of wrapUp.formatMix) {
    const ratingNote =
      bucket.count > 0
        ? bucket.meanRating !== null
          ? ` · ${bucket.meanRating.toFixed(1)}★`
          : " · Unrated"
        : "";
    lines.push(
      `- ${bucket.label}: ${formatNumber(bucket.count)} (${formatPercent(bucket.percentage)})${ratingNote}`,
    );
  }
  lines.push("");
  lines.push("### Ownership Split");
  lines.push(
    `- Owned: ${formatNumber(wrapUp.ownership.ownedCount)} (${formatPercent(wrapUp.ownership.ownedPercentage)})`,
  );
  lines.push(
    `- Not owned: ${formatNumber(wrapUp.ownership.notOwnedCount)} (${formatPercent(wrapUp.ownership.notOwnedPercentage)})`,
  );
  lines.push("");

  const hasMoods = wrapUp.moods.length > 0;
  const hasPaces = wrapUp.paces.some((bucket) => bucket.count > 0);
  if (hasMoods || hasPaces) {
    lines.push("## Moods & Pace");
    lines.push("");
    if (hasMoods) {
      lines.push("### Moods");
      for (const mood of wrapUp.moods) {
        const ratingNote =
          mood.meanRating !== null
            ? ` · ${mood.meanRating.toFixed(1)}★`
            : " · Unrated";
        lines.push(
          `- ${mood.label}: ${formatNumber(mood.count)} (${formatPercent(mood.percentage)})${ratingNote}`,
        );
      }
      lines.push("");
    }
    if (hasPaces) {
      lines.push("### Pace");
      for (const pace of wrapUp.paces) {
        const ratingNote =
          pace.count > 0
            ? pace.meanRating !== null
              ? ` · ${pace.meanRating.toFixed(1)}★`
              : " · Unrated"
            : "";
        lines.push(
          `- ${pace.label}: ${formatNumber(pace.count)} (${formatPercent(pace.percentage)})${ratingNote}`,
        );
      }
      lines.push("");
    }
  }

  lines.push("## Highlights");
  lines.push("");
  if (wrapUp.busiestMonth) {
    lines.push(
      `- **Busiest month:** ${wrapUp.busiestMonth.label} (${formatNumber(wrapUp.busiestMonth.count)} ${wrapUp.busiestMonth.count === 1 ? "completion" : "completions"})`,
    );
  }
  if (wrapUp.longestBook && wrapUp.longestBook.pageCount !== null) {
    lines.push(
      `- **Longest book:** ${wrapUp.longestBook.title} by ${wrapUp.longestBook.author} (${formatNumber(wrapUp.longestBook.pageCount)} pages)`,
    );
  }
  if (
    wrapUp.shortestBook &&
    wrapUp.shortestBook.pageCount !== null &&
    (wrapUp.longestBook === null ||
      wrapUp.shortestBook.title !== wrapUp.longestBook.title ||
      wrapUp.shortestBook.author !== wrapUp.longestBook.author)
  ) {
    lines.push(
      `- **Shortest book:** ${wrapUp.shortestBook.title} by ${wrapUp.shortestBook.author} (${formatNumber(wrapUp.shortestBook.pageCount)} pages)`,
    );
  }
  if (wrapUp.longestAudiobook && wrapUp.longestAudiobook.audioMinutes != null) {
    lines.push(
      `- **Longest audiobook:** ${wrapUp.longestAudiobook.title} by ${wrapUp.longestAudiobook.author} (${formatAudioDuration(wrapUp.longestAudiobook.audioMinutes)})`,
    );
  }
  if (
    wrapUp.shortestAudiobook &&
    wrapUp.shortestAudiobook.audioMinutes != null &&
    (wrapUp.longestAudiobook === null ||
      wrapUp.shortestAudiobook.title !== wrapUp.longestAudiobook.title ||
      wrapUp.shortestAudiobook.author !== wrapUp.longestAudiobook.author)
  ) {
    lines.push(
      `- **Shortest audiobook:** ${wrapUp.shortestAudiobook.title} by ${wrapUp.shortestAudiobook.author} (${formatAudioDuration(wrapUp.shortestAudiobook.audioMinutes)})`,
    );
  }
  if (wrapUp.highestRatedBooks.length > 0) {
    lines.push("- **Highest-rated reads:**");
    for (const book of wrapUp.highestRatedBooks) {
      lines.push(
        `  - ${book.title} by ${book.author} (${formatRatingValue(book.rating ?? 0)}★)`,
      );
    }
  }
  if (wrapUp.topGenres.length > 0) {
    lines.push("- **Top genres:**");
    for (const genre of wrapUp.topGenres) {
      const ratingNote =
        genre.meanRating !== null
          ? ` · ${genre.meanRating.toFixed(1)}★`
          : " · Unrated";
      lines.push(
        `  - ${genre.name}: ${formatNumber(genre.count)} (${formatPercent(genre.percentage)})${ratingNote}`,
      );
    }
  }
  if (wrapUp.topAuthors.length > 0) {
    lines.push("- **Top authors:**");
    for (const author of wrapUp.topAuthors) {
      const ratingNote =
        author.meanRating !== null ? ` · ${author.meanRating.toFixed(1)}★` : "";
      lines.push(
        `  - ${author.name}: ${formatNumber(author.bookCount)} ${author.bookCount === 1 ? "book" : "books"}${ratingNote}`,
      );
    }
  }
  lines.push("");

  if (wrapUp.spending.hasData) {
    lines.push("## Spending & Acquisition");
    lines.push("");
    if (wrapUp.spending.totalsByCurrency.length > 0) {
      const currencyParts = wrapUp.spending.totalsByCurrency.map(
        (entry) =>
          `${entry.formatted} (${formatNumber(entry.pricedCount)} ${entry.pricedCount === 1 ? "book" : "books"})`,
      );
      lines.push(
        `- **Acquired in ${wrapUp.year}:** ${currencyParts.join(" · ")}`,
      );
    } else if (wrapUp.spending.freeCount > 0) {
      lines.push(
        `- **Acquired in ${wrapUp.year}:** ${formatNumber(wrapUp.spending.freeCount)} free / zero-cost ${wrapUp.spending.freeCount === 1 ? "book" : "books"}`,
      );
    }
    if (
      wrapUp.spending.totalsByCurrency.length > 0 &&
      wrapUp.spending.freeCount > 0
    ) {
      lines.push(
        `- **Free / zero-cost acquisitions:** ${formatNumber(wrapUp.spending.freeCount)} ${wrapUp.spending.freeCount === 1 ? "book" : "books"}`,
      );
    }
    if (wrapUp.spending.unparsedCount > 0) {
      lines.push(
        `- *Note: ${formatNumber(wrapUp.spending.unparsedCount)} purchase ${wrapUp.spending.unparsedCount === 1 ? "price" : "prices"} could not be parsed as a numeric amount and ${wrapUp.spending.unparsedCount === 1 ? "was" : "were"} excluded from totals.*`,
      );
    }
    if (wrapUp.spending.topSources.length > 0) {
      lines.push("- **Top acquisition sources:**");
      for (const source of wrapUp.spending.topSources) {
        lines.push(
          `  - ${source.name}: ${formatNumber(source.count)} (${formatPercent(source.percentage)})`,
        );
      }
    }
    lines.push("");
  }

  if (wrapUp.dnf.totalCount > 0 || wrapUp.dnf.hasMoreUnloaded) {
    lines.push("## Did Not Finish (Library Decisions)");
    lines.push("");
    lines.push(
      `- **Total DNF:** ${formatNumber(wrapUp.dnf.totalCount)} (${formatNumber(wrapUp.dnf.situationalCount)} situational / revisit later, ${formatNumber(wrapUp.dnf.tasteAffectingCount)} taste-affecting)`,
    );
    for (const reason of wrapUp.dnf.byReason) {
      lines.push(
        `  - ${reason.label} (${reason.situational ? "situational" : "taste-affecting"}): ${formatNumber(reason.count)}`,
      );
    }
    if (wrapUp.dnf.hasMoreUnloaded) {
      lines.push(
        "- *Note: Additional decisions have not been loaded yet; load more decisions to include all DNF entries.*",
      );
    }
    lines.push("");
  }

  if (comparison) {
    lines.push(
      `## Year Comparison (${comparison.primaryYear} vs ${comparison.baselineYear})`,
    );
    lines.push("");
    lines.push(
      `- **Completions:** ${formatSignedInteger(comparison.completionsDelta)} (${formatSignedInteger(comparison.uniqueBooksDelta)} unique books)`,
    );
    lines.push(
      `- **Pages read:** ${formatSignedInteger(comparison.totalPagesDelta)} pages`,
    );
    if (
      wrapUp.totalListeningMinutes > 0 ||
      comparison.listeningMinutesDelta !== 0
    ) {
      lines.push(
        `- **Listening time:** ${formatSignedHoursDelta(comparison.listeningMinutesDelta)}`,
      );
    }
    lines.push(
      `- **Average rating:** ${comparison.meanRatingDelta !== null ? formatSignedRatingDelta(comparison.meanRatingDelta) : "N/A"}`,
    );

    const activeFormatShifts = comparison.formatShifts.filter(
      (shift) => shift.primaryCount > 0 || shift.baselineCount > 0,
    );
    if (activeFormatShifts.length > 0) {
      lines.push("- **Format shifts:**");
      for (const shift of activeFormatShifts) {
        lines.push(
          `  - ${shift.label}: ${formatNumber(shift.primaryCount)} vs ${formatNumber(shift.baselineCount)} (${formatSignedInteger(shift.countDelta)})`,
        );
      }
    }

    const activeMoodShifts = comparison.moodShifts.slice(0, 6);
    if (activeMoodShifts.length > 0) {
      lines.push("- **Mood shifts:**");
      for (const shift of activeMoodShifts) {
        lines.push(
          `  - ${shift.label}: ${formatNumber(shift.primaryCount)} vs ${formatNumber(shift.baselineCount)} (${formatSignedInteger(shift.countDelta)})`,
        );
      }
    }

    const activePaceShifts = comparison.paceShifts.filter(
      (shift) => shift.primaryCount > 0 || shift.baselineCount > 0,
    );
    if (activePaceShifts.length > 0) {
      lines.push("- **Pace shifts:**");
      for (const shift of activePaceShifts) {
        lines.push(
          `  - ${shift.label}: ${formatNumber(shift.primaryCount)} vs ${formatNumber(shift.baselineCount)} (${formatSignedInteger(shift.countDelta)})`,
        );
      }
    }
    lines.push("");
  }

  return `${lines.join("\n").trimEnd()}\n`;
}
