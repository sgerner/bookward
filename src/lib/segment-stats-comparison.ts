import {
  BOOK_FORMAT_OPTIONS,
  normalizeBookFormat,
  type BookFormat,
} from "./book-format.js";
import type { CustomListSummary } from "./custom-lists.js";
import {
  MOOD_OPTIONS,
  PACE_OPTIONS,
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPace,
} from "./mood-pace.js";
import {
  collectUniqueTags,
  hasPersonalTag,
  normalizePersonalTag,
  normalizePersonalTags,
} from "./personal-tags.js";
import {
  LENGTH_BUCKET_DEFINITIONS,
  classifyBookLength,
  extractCompletionYear,
  normalizeGenreKey,
  type ReadingHistoryLengthBucketKey,
} from "./reading-history-taste-summary.js";
import {
  collectWrapUpYears,
  type WrapUpDnfDecisionItem,
  type WrapUpSourceItem,
} from "./reading-year-wrap-up.js";

type FormatBucketKey = BookFormat | "unspecified";

const FORMAT_BUCKET_DEFINITIONS: readonly {
  key: FormatBucketKey;
  label: string;
}[] = [
  ...BOOK_FORMAT_OPTIONS.map(({ value, label }) => ({ key: value, label })),
  { key: "unspecified", label: "Unspecified" },
];

export type SegmentComparisonReadItem = WrapUpSourceItem & {
  tags?: readonly string[] | null;
};

export type SegmentComparisonShortlistItem = {
  id?: number;
  title?: string;
  author?: string;
  status?: string;
  owned?: boolean | null;
  book_format?: BookFormat | string | null;
  page_count?: number | null;
  audio_minutes?: number | null;
  genres?: readonly string[] | null;
  moods?: readonly (BookMood | string)[] | null;
  pace?: BookPace | string | null;
  tags?: readonly string[] | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
};

export type SegmentComparisonDnfItem = WrapUpDnfDecisionItem & {
  owned?: boolean | null;
  book_format?: BookFormat | string | null;
  page_count?: number | null;
  audio_minutes?: number | null;
  genres?: readonly string[] | null;
  moods?: readonly (BookMood | string)[] | null;
  pace?: BookPace | string | null;
  tags?: readonly string[] | null;
};

export type NormalizedSegmentBook = {
  key: string;
  source: "read" | "shortlist" | "dnf";
  id: number | null;
  title: string;
  rating: number | null;
  pageCount: number | null;
  format: FormatBucketKey;
  lengthBucket: ReadingHistoryLengthBucketKey;
  genres: { key: string; name: string }[];
  moods: BookMood[];
  pace: BookPace | null;
  owned: boolean;
  tags: string[];
  readYears: string[];
  ratingByYear: Record<string, number | null>;
};

export type SegmentKind =
  | "all_read"
  | "read_year"
  | "shortlist"
  | "owned_unread"
  | "dnf"
  | "list"
  | "tag";

export type SegmentOptionGroup = "library" | "read_years" | "lists" | "tags";

export type SegmentOption = {
  id: string;
  kind: SegmentKind;
  group: SegmentOptionGroup;
  label: string;
  value: string;
};

export type SegmentComparisonInput = {
  readItems: readonly SegmentComparisonReadItem[];
  shortlistBooks?: readonly SegmentComparisonShortlistItem[];
  shortlistCount?: number;
  shortlistLoaded?: boolean;
  dnfDecisions?: readonly SegmentComparisonDnfItem[];
  decisionsHasMore?: boolean;
  customLists?: readonly CustomListSummary[];
};

export type SegmentDimensionBucket = {
  key: string;
  label: string;
  count: number;
  percentage: number;
  ratedCount: number;
  meanRating: number | null;
};

export type SegmentStatsSummary = {
  id: string;
  kind: SegmentKind;
  label: string;
  bookCount: number;
  booksWithPageCount: number;
  totalPages: number;
  averagePages: number | null;
  ratedCount: number;
  unratedCount: number;
  meanRating: number | null;
  genres: SegmentDimensionBucket[];
  lengthBuckets: SegmentDimensionBucket[];
  formats: SegmentDimensionBucket[];
  moods: SegmentDimensionBucket[];
  paces: SegmentDimensionBucket[];
  coverageNotice: string | null;
  isPartial: boolean;
  unloadedCount: number;
};

export type SegmentDimensionShift = {
  key: string;
  label: string;
  segmentACount: number;
  segmentBCount: number;
  countDelta: number;
  segmentAPercentage: number;
  segmentBPercentage: number;
  percentageDelta: number;
  segmentAMeanRating: number | null;
  segmentBMeanRating: number | null;
  ratingDelta: number | null;
};

export type SegmentStatsComparison = {
  segmentA: SegmentStatsSummary;
  segmentB: SegmentStatsSummary;
  bookCountDelta: number;
  averagePagesDelta: number | null;
  meanRatingDelta: number | null;
  genreShifts: SegmentDimensionShift[];
  lengthShifts: SegmentDimensionShift[];
  formatShifts: SegmentDimensionShift[];
  moodShifts: SegmentDimensionShift[];
  paceShifts: SegmentDimensionShift[];
};

export const SEGMENT_ALL_READ = "all_read";
export const SEGMENT_SHORTLIST = "shortlist";
export const SEGMENT_OWNED_UNREAD = "owned_unread";
export const SEGMENT_DNF = "dnf";
export const SEGMENT_READ_YEAR_PREFIX = "read_year:";
export const SEGMENT_LIST_PREFIX = "list:";
export const SEGMENT_TAG_PREFIX = "tag:";

export const DEFAULT_MAX_COMPARISON_GENRES = 8;
export const DEFAULT_MAX_COMPARISON_MOODS = 8;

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

function normalizeBookGenres(
  rawGenres: readonly string[] | null | undefined,
): { key: string; name: string }[] {
  if (!Array.isArray(rawGenres) || rawGenres.length === 0) return [];
  const seen = new Set<string>();
  const result: { key: string; name: string }[] = [];
  for (const raw of rawGenres) {
    if (typeof raw !== "string") continue;
    const cleaned = raw.trim().replace(/\s+/g, " ");
    if (!cleaned) continue;
    const key = normalizeGenreKey(cleaned);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    result.push({ key, name: cleaned });
  }
  return result;
}

function toPercentage(count: number, total: number): number {
  if (total <= 0 || count <= 0) return 0;
  return Math.round((count / total) * 1000) / 10;
}

function roundOneDecimal(value: number): number {
  return Math.round(value * 10) / 10;
}

function normalizeId(raw: number | undefined | null): number | null {
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1) {
    return null;
  }
  return raw;
}

export function normalizeReadSegmentBook(
  item: SegmentComparisonReadItem,
  index: number,
): NormalizedSegmentBook {
  const id = normalizeId(item.id);
  const baseRating = parseValidRating(item.rating);
  const pageCount = parseValidPageCount(item.page_count);
  const format: FormatBucketKey =
    normalizeBookFormat(item.book_format) ?? "unspecified";
  const lengthBucket = classifyBookLength(pageCount);
  const readYearsSet = new Set<string>();
  const ratingByYear: Record<string, number | null> = {};

  if (Array.isArray(item.completions) && item.completions.length > 0) {
    for (const completion of item.completions) {
      const year = extractCompletionYear(completion.read_at);
      if (!year) continue;
      readYearsSet.add(year);
      const completionRating = parseValidRating(completion.rating);
      ratingByYear[year] = completionRating ?? baseRating;
    }
  } else {
    const year = extractCompletionYear(item.read_at);
    if (year) {
      readYearsSet.add(year);
      ratingByYear[year] = baseRating;
    }
  }

  return {
    key: id !== null ? `read:${id}` : `read-idx:${index}`,
    source: "read",
    id,
    title: typeof item.title === "string" ? item.title : "",
    rating: baseRating,
    pageCount,
    format,
    lengthBucket,
    genres: normalizeBookGenres(item.genres),
    moods: normalizeMoods(item.moods),
    pace: normalizePace(item.pace),
    owned: Boolean(item.owned),
    tags: normalizePersonalTags(item.tags),
    readYears: [...readYearsSet],
    ratingByYear,
  };
}

export function normalizeShortlistSegmentBook(
  item: SegmentComparisonShortlistItem,
  index: number,
): NormalizedSegmentBook {
  const id = normalizeId(item.id);
  const pageCount = parseValidPageCount(item.page_count);
  const format: FormatBucketKey =
    normalizeBookFormat(item.book_format) ?? "unspecified";
  return {
    key: id !== null ? `candidate:${id}` : `shortlist-idx:${index}`,
    source: "shortlist",
    id,
    title: typeof item.title === "string" ? item.title : "",
    rating: null,
    pageCount,
    format,
    lengthBucket: classifyBookLength(pageCount),
    genres: normalizeBookGenres(item.genres),
    moods: normalizeMoods(item.moods),
    pace: normalizePace(item.pace),
    owned: Boolean(item.owned),
    tags: normalizePersonalTags(item.tags),
    readYears: [],
    ratingByYear: {},
  };
}

export function normalizeDnfSegmentBook(
  item: SegmentComparisonDnfItem,
  index: number,
): NormalizedSegmentBook {
  const id = normalizeId(item.id);
  const pageCount = parseValidPageCount(item.page_count);
  const format: FormatBucketKey =
    normalizeBookFormat(item.book_format) ?? "unspecified";
  return {
    key: id !== null ? `candidate:${id}` : `dnf-idx:${index}`,
    source: "dnf",
    id,
    title: typeof item.title === "string" ? item.title : "",
    rating: null,
    pageCount,
    format,
    lengthBucket: classifyBookLength(pageCount),
    genres: normalizeBookGenres(item.genres),
    moods: normalizeMoods(item.moods),
    pace: normalizePace(item.pace),
    owned: Boolean(item.owned),
    tags: normalizePersonalTags(item.tags),
    readYears: [],
    ratingByYear: {},
  };
}

export function buildSegmentOptions(
  input: SegmentComparisonInput,
): SegmentOption[] {
  const options: SegmentOption[] = [
    {
      id: SEGMENT_ALL_READ,
      kind: "all_read",
      group: "library",
      label: "All Read",
      value: SEGMENT_ALL_READ,
    },
    {
      id: SEGMENT_SHORTLIST,
      kind: "shortlist",
      group: "library",
      label: "Shortlist",
      value: SEGMENT_SHORTLIST,
    },
    {
      id: SEGMENT_OWNED_UNREAD,
      kind: "owned_unread",
      group: "library",
      label: "Owned Unread",
      value: SEGMENT_OWNED_UNREAD,
    },
    {
      id: SEGMENT_DNF,
      kind: "dnf",
      group: "library",
      label: "Did Not Finish (DNF)",
      value: SEGMENT_DNF,
    },
  ];

  const years = collectWrapUpYears(input.readItems);
  for (const year of years) {
    options.push({
      id: `${SEGMENT_READ_YEAR_PREFIX}${year}`,
      kind: "read_year",
      group: "read_years",
      label: `Read in ${year}`,
      value: year,
    });
  }

  for (const list of input.customLists ?? []) {
    options.push({
      id: `${SEGMENT_LIST_PREFIX}${list.id}`,
      kind: "list",
      group: "lists",
      label: `List: ${list.name}`,
      value: String(list.id),
    });
  }

  const taggedItems: { tags?: readonly string[] | null }[] = [
    ...input.readItems,
    ...(input.shortlistBooks ?? []),
    ...(input.dnfDecisions ?? []).filter((d) => d.status === "dnf"),
  ];
  const uniqueTags = collectUniqueTags(taggedItems);
  for (const tag of uniqueTags) {
    const normalizedKey = normalizePersonalTag(tag).toLowerCase();
    if (!normalizedKey) continue;
    options.push({
      id: `${SEGMENT_TAG_PREFIX}${normalizedKey}`,
      kind: "tag",
      group: "tags",
      label: `Tag: ${tag}`,
      value: tag,
    });
  }

  return options;
}

export function getDefaultSegmentPair(
  options: readonly SegmentOption[],
): [string, string] {
  const ids = new Set(options.map((opt) => opt.id));
  const defaultA = ids.has(SEGMENT_SHORTLIST)
    ? SEGMENT_SHORTLIST
    : (options[0]?.id ?? SEGMENT_ALL_READ);
  const defaultB = ids.has(SEGMENT_ALL_READ)
    ? SEGMENT_ALL_READ
    : (options.find((opt) => opt.id !== defaultA)?.id ?? defaultA);
  return [defaultA, defaultB];
}

type ResolvedSegment = {
  id: string;
  kind: SegmentKind;
  label: string;
  books: NormalizedSegmentBook[];
  coverageNotice: string | null;
  isPartial: boolean;
  unloadedCount: number;
};

type NormalizedLibraryIndex = {
  readBooks: NormalizedSegmentBook[];
  shortlistBooks: NormalizedSegmentBook[];
  ownedUnreadBooks: NormalizedSegmentBook[];
  dnfBooks: NormalizedSegmentBook[];
  readById: Map<number, NormalizedSegmentBook>;
  candidateById: Map<number, NormalizedSegmentBook>;
  allUniqueBooks: NormalizedSegmentBook[];
  shortlistLoaded: boolean;
  shortlistCount: number;
  decisionsHasMore: boolean;
  customListsById: Map<number, CustomListSummary>;
};

function buildLibraryIndex(
  input: SegmentComparisonInput,
): NormalizedLibraryIndex {
  const readBooks = input.readItems.map((item, idx) =>
    normalizeReadSegmentBook(item, idx),
  );
  const shortlistBooks = (input.shortlistBooks ?? []).map((item, idx) =>
    normalizeShortlistSegmentBook(item, idx),
  );
  const ownedUnreadBooks = shortlistBooks.filter((book) => book.owned);
  const dnfBooks = (input.dnfDecisions ?? [])
    .filter((item) => item.status === "dnf")
    .map((item, idx) => normalizeDnfSegmentBook(item, idx));

  const readById = new Map<number, NormalizedSegmentBook>();
  for (const book of readBooks) {
    if (book.id !== null && !readById.has(book.id)) {
      readById.set(book.id, book);
    }
  }

  const candidateById = new Map<number, NormalizedSegmentBook>();
  for (const book of shortlistBooks) {
    if (book.id !== null && !candidateById.has(book.id)) {
      candidateById.set(book.id, book);
    }
  }
  for (const book of dnfBooks) {
    if (book.id !== null && !candidateById.has(book.id)) {
      candidateById.set(book.id, book);
    }
  }

  const allUniqueByKey = new Map<string, NormalizedSegmentBook>();
  for (const book of [...readBooks, ...shortlistBooks, ...dnfBooks]) {
    if (!allUniqueByKey.has(book.key)) {
      allUniqueByKey.set(book.key, book);
    }
  }

  const customListsById = new Map<number, CustomListSummary>();
  for (const list of input.customLists ?? []) {
    customListsById.set(list.id, list);
  }

  const shortlistLoaded = input.shortlistLoaded ?? true;
  const shortlistCount =
    typeof input.shortlistCount === "number" &&
    Number.isFinite(input.shortlistCount) &&
    input.shortlistCount >= 0
      ? Math.trunc(input.shortlistCount)
      : shortlistBooks.length;

  return {
    readBooks,
    shortlistBooks,
    ownedUnreadBooks,
    dnfBooks,
    readById,
    candidateById,
    allUniqueBooks: [...allUniqueByKey.values()],
    shortlistLoaded,
    shortlistCount,
    decisionsHasMore: Boolean(input.decisionsHasMore),
    customListsById,
  };
}

function buildShortlistPartialNotice(
  segmentLabel: string,
  loadedCount: number,
  totalShortlistCount: number,
): string {
  if (totalShortlistCount > loadedCount && loadedCount > 0) {
    return `${segmentLabel} is partially loaded (${loadedCount.toLocaleString("en-US")} of ${totalShortlistCount.toLocaleString("en-US")} saved books). Open Saved to include your full shortlist.`;
  }
  if (totalShortlistCount > 0 && loadedCount === 0) {
    return `${segmentLabel} has not been loaded yet (${totalShortlistCount.toLocaleString("en-US")} saved ${totalShortlistCount === 1 ? "book" : "books"}). Open Saved to include shortlisted books.`;
  }
  return `${segmentLabel} has not been loaded yet. Open Saved to include shortlisted books.`;
}

function resolveSegment(
  segmentId: string,
  index: NormalizedLibraryIndex,
): ResolvedSegment {
  if (segmentId === SEGMENT_ALL_READ) {
    return {
      id: SEGMENT_ALL_READ,
      kind: "all_read",
      label: "All Read",
      books: index.readBooks,
      coverageNotice: null,
      isPartial: false,
      unloadedCount: 0,
    };
  }

  if (segmentId === SEGMENT_SHORTLIST) {
    const isPartial = !index.shortlistLoaded;
    const unloadedCount = isPartial
      ? Math.max(0, index.shortlistCount - index.shortlistBooks.length)
      : 0;
    return {
      id: SEGMENT_SHORTLIST,
      kind: "shortlist",
      label: "Shortlist",
      books: index.shortlistBooks,
      coverageNotice: isPartial
        ? buildShortlistPartialNotice(
            "Shortlist",
            index.shortlistBooks.length,
            index.shortlistCount,
          )
        : null,
      isPartial,
      unloadedCount,
    };
  }

  if (segmentId === SEGMENT_OWNED_UNREAD) {
    const isPartial = !index.shortlistLoaded;
    const unloadedCount = isPartial
      ? Math.max(0, index.shortlistCount - index.shortlistBooks.length)
      : 0;
    return {
      id: SEGMENT_OWNED_UNREAD,
      kind: "owned_unread",
      label: "Owned Unread",
      books: index.ownedUnreadBooks,
      coverageNotice: isPartial
        ? buildShortlistPartialNotice(
            "Owned Unread",
            index.shortlistBooks.length,
            index.shortlistCount,
          )
        : null,
      isPartial,
      unloadedCount,
    };
  }

  if (segmentId === SEGMENT_DNF) {
    const isPartial = index.decisionsHasMore;
    return {
      id: SEGMENT_DNF,
      kind: "dnf",
      label: "Did Not Finish (DNF)",
      books: index.dnfBooks,
      coverageNotice: isPartial
        ? "Additional decisions are not loaded yet; load more in Decisions to include all DNF entries."
        : null,
      isPartial,
      unloadedCount: 0,
    };
  }

  if (segmentId.startsWith(SEGMENT_READ_YEAR_PREFIX)) {
    const year = segmentId.slice(SEGMENT_READ_YEAR_PREFIX.length);
    const books = index.readBooks
      .filter((book) => book.readYears.includes(year))
      .map((book) => ({
        ...book,
        rating: book.ratingByYear[year] ?? book.rating,
      }));
    return {
      id: segmentId,
      kind: "read_year",
      label: `Read in ${year}`,
      books,
      coverageNotice: null,
      isPartial: false,
      unloadedCount: 0,
    };
  }

  if (segmentId.startsWith(SEGMENT_LIST_PREFIX)) {
    const rawId = Number.parseInt(
      segmentId.slice(SEGMENT_LIST_PREFIX.length),
      10,
    );
    const list = Number.isInteger(rawId)
      ? index.customListsById.get(rawId)
      : undefined;
    if (!list) {
      return {
        id: segmentId,
        kind: "list",
        label: "Personal List",
        books: [],
        coverageNotice: null,
        isPartial: false,
        unloadedCount: 0,
      };
    }

    const resolvedBooks: NormalizedSegmentBook[] = [];
    const seenKeys = new Set<string>();
    let missingCandidateMembers = 0;

    for (const member of list.members) {
      let matched: NormalizedSegmentBook | undefined;
      if (member.read_id !== null) {
        matched = index.readById.get(member.read_id);
      } else if (member.candidate_id !== null) {
        matched = index.candidateById.get(member.candidate_id);
        if (!matched) {
          missingCandidateMembers += 1;
        }
      }
      if (matched && !seenKeys.has(matched.key)) {
        seenKeys.add(matched.key);
        resolvedBooks.push(matched);
      }
    }

    const expectedTotal = Math.max(list.item_count, list.members.length);
    const unloadedCount = Math.max(0, expectedTotal - resolvedBooks.length);
    let coverageNotice: string | null = null;
    if (unloadedCount > 0) {
      const hints: string[] = [];
      if (!index.shortlistLoaded && missingCandidateMembers > 0) {
        hints.push("open Saved to load shortlisted books");
      }
      if (index.decisionsHasMore && missingCandidateMembers > 0) {
        hints.push("load more in Decisions for DNF entries");
      }
      const hintSuffix =
        hints.length > 0 ? ` (${hints.join(" or ")})` : "";
      coverageNotice = `${unloadedCount.toLocaleString("en-US")} of ${expectedTotal.toLocaleString("en-US")} list ${expectedTotal === 1 ? "member is" : "members are"} not currently loaded${hintSuffix}.`;
    }

    return {
      id: segmentId,
      kind: "list",
      label: `List: ${list.name}`,
      books: resolvedBooks,
      coverageNotice,
      isPartial: unloadedCount > 0,
      unloadedCount,
    };
  }

  if (segmentId.startsWith(SEGMENT_TAG_PREFIX)) {
    const rawKey = segmentId.slice(SEGMENT_TAG_PREFIX.length);
    let displayTag = rawKey;
    const books: NormalizedSegmentBook[] = [];

    for (const book of index.allUniqueBooks) {
      if (hasPersonalTag(book.tags, rawKey)) {
        books.push(book);
        if (displayTag === rawKey) {
          const matchingOriginal = book.tags.find(
            (tag) => normalizePersonalTag(tag).toLowerCase() === rawKey,
          );
          if (matchingOriginal) {
            displayTag = matchingOriginal;
          }
        }
      }
    }

    const partialSources: string[] = [];
    if (!index.shortlistLoaded) partialSources.push("Shortlist");
    if (index.decisionsHasMore) partialSources.push("additional Decisions");
    const isPartial = partialSources.length > 0;
    const coverageNotice = isPartial
      ? `Showing loaded books tagged "${displayTag}". Unloaded ${partialSources.join(" and ")} are not included yet.`
      : null;

    return {
      id: segmentId,
      kind: "tag",
      label: `Tag: ${displayTag}`,
      books,
      coverageNotice,
      isPartial,
      unloadedCount: 0,
    };
  }

  return {
    id: segmentId,
    kind: "all_read",
    label: "All Read",
    books: index.readBooks,
    coverageNotice: null,
    isPartial: false,
    unloadedCount: 0,
  };
}

type BucketAccumulator = {
  key: string;
  label: string;
  count: number;
  ratedCount: number;
  ratingSum: number;
};

function addBucketRating(
  acc: BucketAccumulator,
  rating: number | null,
): void {
  acc.count += 1;
  if (rating !== null) {
    acc.ratedCount += 1;
    acc.ratingSum += rating;
  }
}

function finalizeBucket(
  acc: BucketAccumulator,
  totalBooks: number,
): SegmentDimensionBucket {
  return {
    key: acc.key,
    label: acc.label,
    count: acc.count,
    percentage: toPercentage(acc.count, totalBooks),
    ratedCount: acc.ratedCount,
    meanRating: acc.ratedCount > 0 ? acc.ratingSum / acc.ratedCount : null,
  };
}

export function computeSegmentStats(
  resolved: ResolvedSegment,
): SegmentStatsSummary {
  const { books } = resolved;
  const bookCount = books.length;

  let booksWithPageCount = 0;
  let totalPages = 0;
  let ratedCount = 0;
  let ratingSum = 0;

  const genreAcc = new Map<string, BucketAccumulator>();
  const lengthAcc = new Map<ReadingHistoryLengthBucketKey, BucketAccumulator>(
    LENGTH_BUCKET_DEFINITIONS.map((def) => [
      def.key,
      { key: def.key, label: def.label, count: 0, ratedCount: 0, ratingSum: 0 },
    ]),
  );
  const formatAcc = new Map<FormatBucketKey, BucketAccumulator>(
    FORMAT_BUCKET_DEFINITIONS.map((def) => [
      def.key,
      { key: def.key, label: def.label, count: 0, ratedCount: 0, ratingSum: 0 },
    ]),
  );
  const moodAcc = new Map<BookMood, BucketAccumulator>();
  const paceAcc = new Map<BookPace, BucketAccumulator>(
    PACE_OPTIONS.map((opt) => [
      opt.value,
      {
        key: opt.value,
        label: opt.label,
        count: 0,
        ratedCount: 0,
        ratingSum: 0,
      },
    ]),
  );

  for (const book of books) {
    if (book.pageCount !== null) {
      booksWithPageCount += 1;
      totalPages += book.pageCount;
    }
    if (book.rating !== null) {
      ratedCount += 1;
      ratingSum += book.rating;
    }

    const lenBucket = lengthAcc.get(book.lengthBucket);
    if (lenBucket) addBucketRating(lenBucket, book.rating);

    const fmtBucket = formatAcc.get(book.format);
    if (fmtBucket) addBucketRating(fmtBucket, book.rating);

    if (book.pace) {
      const pBucket = paceAcc.get(book.pace);
      if (pBucket) addBucketRating(pBucket, book.rating);
    }

    for (const mood of book.moods) {
      let acc = moodAcc.get(mood);
      if (!acc) {
        acc = {
          key: mood,
          label: MOOD_LABEL_BY_KEY.get(mood) ?? mood,
          count: 0,
          ratedCount: 0,
          ratingSum: 0,
        };
        moodAcc.set(mood, acc);
      }
      addBucketRating(acc, book.rating);
    }

    for (const genre of book.genres) {
      let acc = genreAcc.get(genre.key);
      if (!acc) {
        acc = {
          key: genre.key,
          label: genre.name,
          count: 0,
          ratedCount: 0,
          ratingSum: 0,
        };
        genreAcc.set(genre.key, acc);
      }
      addBucketRating(acc, book.rating);
    }
  }

  const genres = [...genreAcc.values()]
    .map((acc) => finalizeBucket(acc, bookCount))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.label.localeCompare(right.label, "en");
    });

  const lengthBuckets = LENGTH_BUCKET_DEFINITIONS.map((def) =>
    finalizeBucket(lengthAcc.get(def.key)!, bookCount),
  );

  const formats = FORMAT_BUCKET_DEFINITIONS.map((def) =>
    finalizeBucket(formatAcc.get(def.key)!, bookCount),
  );

  const moods = [...moodAcc.values()]
    .map((acc) => finalizeBucket(acc, bookCount))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.label.localeCompare(right.label, "en");
    });

  const paces = PACE_OPTIONS.map((opt) =>
    finalizeBucket(paceAcc.get(opt.value)!, bookCount),
  );

  return {
    id: resolved.id,
    kind: resolved.kind,
    label: resolved.label,
    bookCount,
    booksWithPageCount,
    totalPages,
    averagePages:
      booksWithPageCount > 0 ? totalPages / booksWithPageCount : null,
    ratedCount,
    unratedCount: bookCount - ratedCount,
    meanRating: ratedCount > 0 ? ratingSum / ratedCount : null,
    genres,
    lengthBuckets,
    formats,
    moods,
    paces,
    coverageNotice: resolved.coverageNotice,
    isPartial: resolved.isPartial,
    unloadedCount: resolved.unloadedCount,
  };
}

function buildSegmentDimensionShifts(
  bucketsA: readonly SegmentDimensionBucket[],
  bucketsB: readonly SegmentDimensionBucket[],
  maxItems?: number,
): SegmentDimensionShift[] {
  const mapA = new Map(bucketsA.map((b) => [b.key, b]));
  const mapB = new Map(bucketsB.map((b) => [b.key, b]));
  const keys = new Set<string>([...mapA.keys(), ...mapB.keys()]);

  const shifts: SegmentDimensionShift[] = [];
  for (const key of keys) {
    const a = mapA.get(key);
    const b = mapB.get(key);
    const segmentACount = a?.count ?? 0;
    const segmentBCount = b?.count ?? 0;
    if (segmentACount === 0 && segmentBCount === 0) continue;

    const segmentAPercentage = a?.percentage ?? 0;
    const segmentBPercentage = b?.percentage ?? 0;
    const segmentAMeanRating = a?.meanRating ?? null;
    const segmentBMeanRating = b?.meanRating ?? null;

    shifts.push({
      key,
      label: a?.label ?? b?.label ?? key,
      segmentACount,
      segmentBCount,
      countDelta: segmentACount - segmentBCount,
      segmentAPercentage,
      segmentBPercentage,
      percentageDelta: roundOneDecimal(segmentAPercentage - segmentBPercentage),
      segmentAMeanRating,
      segmentBMeanRating,
      ratingDelta:
        segmentAMeanRating !== null && segmentBMeanRating !== null
          ? segmentAMeanRating - segmentBMeanRating
          : null,
    });
  }

  shifts.sort((left, right) => {
    const absShareDiff =
      Math.abs(right.percentageDelta) - Math.abs(left.percentageDelta);
    if (absShareDiff !== 0) return absShareDiff;
    const absCountDiff =
      Math.abs(right.countDelta) - Math.abs(left.countDelta);
    if (absCountDiff !== 0) return absCountDiff;
    const totalDiff =
      right.segmentACount +
      right.segmentBCount -
      (left.segmentACount + left.segmentBCount);
    if (totalDiff !== 0) return totalDiff;
    return left.label.localeCompare(right.label, "en");
  });

  if (typeof maxItems === "number" && maxItems >= 0) {
    return shifts.slice(0, maxItems);
  }
  return shifts;
}

export function compareLibrarySegments(
  input: SegmentComparisonInput,
  segmentAId: string,
  segmentBId: string,
  options?: {
    maxGenres?: number;
    maxMoods?: number;
  },
): SegmentStatsComparison {
  const index = buildLibraryIndex(input);
  const segmentA = computeSegmentStats(resolveSegment(segmentAId, index));
  const segmentB = computeSegmentStats(resolveSegment(segmentBId, index));

  const maxGenres = options?.maxGenres ?? DEFAULT_MAX_COMPARISON_GENRES;
  const maxMoods = options?.maxMoods ?? DEFAULT_MAX_COMPARISON_MOODS;

  return {
    segmentA,
    segmentB,
    bookCountDelta: segmentA.bookCount - segmentB.bookCount,
    averagePagesDelta:
      segmentA.averagePages !== null && segmentB.averagePages !== null
        ? segmentA.averagePages - segmentB.averagePages
        : null,
    meanRatingDelta:
      segmentA.meanRating !== null && segmentB.meanRating !== null
        ? segmentA.meanRating - segmentB.meanRating
        : null,
    genreShifts: buildSegmentDimensionShifts(
      segmentA.genres,
      segmentB.genres,
      maxGenres,
    ),
    lengthShifts: buildSegmentDimensionShifts(
      segmentA.lengthBuckets,
      segmentB.lengthBuckets,
    ),
    formatShifts: buildSegmentDimensionShifts(
      segmentA.formats,
      segmentB.formats,
    ),
    moodShifts: buildSegmentDimensionShifts(
      segmentA.moods,
      segmentB.moods,
      maxMoods,
    ),
    paceShifts: buildSegmentDimensionShifts(segmentA.paces, segmentB.paces),
  };
}

function slugifySegmentPart(label: string): string {
  const slug = label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 32);
  return slug || "segment";
}

export function buildSegmentComparisonMarkdownFilename(
  segmentALabel: string,
  segmentBLabel: string,
): string {
  return `bookward-segment-comparison-${slugifySegmentPart(segmentALabel)}-vs-${slugifySegmentPart(segmentBLabel)}.md`;
}

function formatSignedInt(value: number): string {
  if (value > 0) return `+${value.toLocaleString("en-US")}`;
  if (value < 0) return `-${Math.abs(value).toLocaleString("en-US")}`;
  return "0";
}

function formatSignedPp(value: number): string {
  const fixed = Math.abs(value).toFixed(1);
  if (value > 0) return `+${fixed} pp`;
  if (value < 0) return `-${fixed} pp`;
  return "0.0 pp";
}

function formatSignedRating(value: number): string {
  const fixed = Math.abs(value).toFixed(2);
  if (value > 0) return `+${fixed}★`;
  if (value < 0) return `-${fixed}★`;
  return "0.00★";
}

function formatDimensionShiftMarkdown(
  heading: string,
  shifts: readonly SegmentDimensionShift[],
  labelA: string,
  labelB: string,
): string[] {
  const lines: string[] = [];
  lines.push(`## ${heading}`);
  lines.push("");
  if (shifts.length === 0) {
    lines.push("No data recorded in either segment.");
    lines.push("");
    return lines;
  }
  lines.push(`| ${heading} | ${labelA} | ${labelB} | Share delta | Count delta |`);
  lines.push("| --- | ---: | ---: | ---: | ---: |");
  for (const shift of shifts) {
    const ratingSuffix =
      shift.ratingDelta !== null
        ? ` (${formatSignedRating(shift.ratingDelta)})`
        : "";
    lines.push(
      `| ${shift.label} | ${shift.segmentACount.toLocaleString("en-US")} (${shift.segmentAPercentage.toFixed(1)}%) | ${shift.segmentBCount.toLocaleString("en-US")} (${shift.segmentBPercentage.toFixed(1)}%) | ${formatSignedPp(shift.percentageDelta)}${ratingSuffix} | ${formatSignedInt(shift.countDelta)} |`,
    );
  }
  lines.push("");
  return lines;
}

export function formatSegmentComparisonMarkdown(
  comparison: SegmentStatsComparison,
): string {
  const { segmentA, segmentB } = comparison;
  const lines: string[] = [];
  lines.push(`# Segment Comparison: ${segmentA.label} vs ${segmentB.label}`);
  lines.push("");

  if (segmentA.coverageNotice || segmentB.coverageNotice) {
    lines.push("## Coverage Notes");
    lines.push("");
    if (segmentA.coverageNotice) {
      lines.push(`- **${segmentA.label}:** ${segmentA.coverageNotice}`);
    }
    if (segmentB.coverageNotice) {
      lines.push(`- **${segmentB.label}:** ${segmentB.coverageNotice}`);
    }
    lines.push("");
  }

  lines.push("## Overview");
  lines.push("");
  lines.push(
    `- **Books:** ${segmentA.bookCount.toLocaleString("en-US")} vs ${segmentB.bookCount.toLocaleString("en-US")} (${formatSignedInt(comparison.bookCountDelta)})`,
  );
  if (segmentA.averagePages !== null || segmentB.averagePages !== null) {
    const avgA =
      segmentA.averagePages !== null
        ? `${Math.round(segmentA.averagePages).toLocaleString("en-US")} pages`
        : "No page counts";
    const avgB =
      segmentB.averagePages !== null
        ? `${Math.round(segmentB.averagePages).toLocaleString("en-US")} pages`
        : "No page counts";
    const pagesDeltaNote =
      comparison.averagePagesDelta !== null
        ? ` (${formatSignedInt(Math.round(comparison.averagePagesDelta))} pages)`
        : "";
    lines.push(`- **Average pages:** ${avgA} vs ${avgB}${pagesDeltaNote}`);
  }
  if (segmentA.meanRating !== null || segmentB.meanRating !== null) {
    const ratingA =
      segmentA.meanRating !== null
        ? `${segmentA.meanRating.toFixed(2)}★`
        : "Unrated";
    const ratingB =
      segmentB.meanRating !== null
        ? `${segmentB.meanRating.toFixed(2)}★`
        : "Unrated";
    const ratingDeltaNote =
      comparison.meanRatingDelta !== null
        ? ` (${formatSignedRating(comparison.meanRatingDelta)})`
        : "";
    lines.push(
      `- **Average rating:** ${ratingA} vs ${ratingB}${ratingDeltaNote}`,
    );
  }
  lines.push("");

  lines.push(
    ...formatDimensionShiftMarkdown(
      "Genre",
      comparison.genreShifts,
      segmentA.label,
      segmentB.label,
    ),
  );
  lines.push(
    ...formatDimensionShiftMarkdown(
      "Length bucket",
      comparison.lengthShifts,
      segmentA.label,
      segmentB.label,
    ),
  );
  lines.push(
    ...formatDimensionShiftMarkdown(
      "Format",
      comparison.formatShifts,
      segmentA.label,
      segmentB.label,
    ),
  );
  lines.push(
    ...formatDimensionShiftMarkdown(
      "Mood",
      comparison.moodShifts,
      segmentA.label,
      segmentB.label,
    ),
  );
  lines.push(
    ...formatDimensionShiftMarkdown(
      "Pace",
      comparison.paceShifts,
      segmentA.label,
      segmentB.label,
    ),
  );

  return lines.join("\n").trimEnd() + "\n";
}
