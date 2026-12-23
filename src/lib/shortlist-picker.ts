import type { BookFormat } from "./book-format.js";
import {
  estimateBookFinishTime,
  type ReadingSpeedPreferences,
} from "./reading-time.js";

export type DiscoverSort = "score" | "release_asc";

export const VALID_DISCOVER_SORTS: readonly DiscoverSort[] = [
  "score",
  "release_asc",
] as const;

const VALID_DISCOVER_SORT_SET = new Set<string>(VALID_DISCOVER_SORTS);

export function normalizeDiscoverSort(value: unknown): DiscoverSort {
  if (typeof value !== "string") return "score";
  const normalized = value.trim().toLowerCase();
  return VALID_DISCOVER_SORT_SET.has(normalized)
    ? (normalized as DiscoverSort)
    : "score";
}

export type ShortlistSort =
  | "score"
  | "release_asc"
  | "custom"
  | "oldest_saved"
  | "newest_saved"
  | "published_newest"
  | "published_oldest"
  | "shortest"
  | "longest"
  | "quickest_finish"
  | "longest_finish"
  | "title"
  | "author";

export const VALID_SHORTLIST_SORTS: readonly ShortlistSort[] = [
  "score",
  "release_asc",
  "custom",
  "oldest_saved",
  "newest_saved",
  "published_newest",
  "published_oldest",
  "shortest",
  "longest",
  "quickest_finish",
  "longest_finish",
  "title",
  "author",
] as const;

const VALID_SHORTLIST_SORT_SET = new Set<string>(VALID_SHORTLIST_SORTS);

export function normalizeShortlistSort(value: unknown): ShortlistSort {
  if (typeof value !== "string") return "score";
  const normalized = value.trim().toLowerCase();
  return VALID_SHORTLIST_SORT_SET.has(normalized)
    ? (normalized as ShortlistSort)
    : "score";
}

export type ShortlistSortableBook = {
  title: string;
  author: string;
  score: number;
  saved_at?: string | null;
  published_on?: string | null;
  published_kind?: string | null;
  page_count?: number | null;
  audio_minutes?: number | null;
  book_format?: BookFormat | string | null;
  shortlist_position?: number | null;
};

export type SortShortlistBooksOptions = {
  speedPreferences?: Partial<ReadingSpeedPreferences> | null;
};

export function normalizeShortlistPosition(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 1
    ? value
    : null;
}

function normalizePageCount(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isInteger(value) && value > 0
    ? value
    : null;
}

const SQLITE_UTC_TIMESTAMP =
  /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2}(?:\.\d+)?)$/;

const ISO_PUBLICATION_DATE =
  /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?(?:$|[T\s])/;

export function parseSavedAtMs(value: string | null | undefined): number | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const sqliteMatch = SQLITE_UTC_TIMESTAMP.exec(trimmed);
  const normalized = sqliteMatch
    ? `${sqliteMatch[1]}T${sqliteMatch[2]}Z`
    : trimmed;
  const parsed = Date.parse(normalized);
  return Number.isFinite(parsed) ? parsed : null;
}

export function parsePublishedDateSortKey(
  value: string | null | undefined,
): number | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const match = ISO_PUBLICATION_DATE.exec(trimmed);
  if (match) {
    const year = Number(match[1]);
    if (!Number.isInteger(year) || year < 1000 || year > 2100) return null;
    const month = match[2] ? Number(match[2]) : 0;
    const day = match[3] ? Number(match[3]) : 0;
    if (month !== 0 && (month < 1 || month > 12)) return null;
    if (day !== 0) {
      if (month === 0 || day < 1 || day > 31) return null;
      const check = new Date(Date.UTC(year, month - 1, day));
      if (
        check.getUTCFullYear() !== year ||
        check.getUTCMonth() !== month - 1 ||
        check.getUTCDate() !== day
      ) {
        return null;
      }
    }
    return year * 10_000 + month * 100 + day;
  }
  const parsedMs = Date.parse(trimmed);
  if (!Number.isFinite(parsedMs)) return null;
  const parsedDate = new Date(parsedMs);
  const year = parsedDate.getUTCFullYear();
  if (year < 1000 || year > 2100) return null;
  return (
    year * 10_000 +
    (parsedDate.getUTCMonth() + 1) * 100 +
    parsedDate.getUTCDate()
  );
}

const RELEASE_DATE_DAY_RE = /^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])/;
const RELEASE_DATE_MONTH_RE = /^(\d{4})-(\d{2})$/;
const RELEASE_DATE_YEAR_RE = /^(\d{4})$/;
const RELEASE_MONTH_NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
] as const;

export type ReleaseDateSortParts = {
  year: number;
  month: number | null;
  day: number | null;
};

export function parseReleaseDateParts(
  publishedOn: string | null | undefined,
  publishedKind: string | null | undefined = null,
): ReleaseDateSortParts | null {
  const kind =
    typeof publishedKind === "string" ? publishedKind.trim().toLowerCase() : "";
  if (kind === "source" || typeof publishedOn !== "string") return null;
  const raw = publishedOn.trim();
  if (!raw) return null;

  const dayMatch = RELEASE_DATE_DAY_RE.exec(raw);
  if (dayMatch) {
    const year = Number(dayMatch[1]);
    const month = Number(dayMatch[2]);
    const day = Number(dayMatch[3]);
    if (year < 1000 || year > 2100 || month < 1 || month > 12 || day < 1 || day > 31) {
      return null;
    }
    const check = new Date(Date.UTC(year, month - 1, day));
    if (
      check.getUTCFullYear() !== year ||
      check.getUTCMonth() !== month - 1 ||
      check.getUTCDate() !== day
    ) {
      return null;
    }
    if (kind === "year") return { year, month: null, day: null };
    if (kind === "month") return { year, month, day: null };
    return { year, month, day };
  }

  const monthMatch = RELEASE_DATE_MONTH_RE.exec(raw);
  if (monthMatch) {
    const year = Number(monthMatch[1]);
    const month = Number(monthMatch[2]);
    if (year < 1000 || year > 2100 || month < 1 || month > 12) return null;
    if (kind === "year") return { year, month: null, day: null };
    return { year, month, day: null };
  }

  const yearMatch = RELEASE_DATE_YEAR_RE.exec(raw);
  if (yearMatch) {
    const year = Number(yearMatch[1]);
    if (year < 1000 || year > 2100) return null;
    return { year, month: null, day: null };
  }

  return null;
}

function releaseAscTuple(book: {
  published_on?: string | null;
  published_kind?: string | null;
}): readonly [number, number, number, number, number] {
  const parts = parseReleaseDateParts(book.published_on, book.published_kind);
  if (parts === null) {
    return [1, 9999, 99, 3, 99];
  }
  if (parts.month !== null && parts.day !== null) {
    return [0, parts.year, parts.month, 0, parts.day];
  }
  if (parts.month !== null) {
    return [0, parts.year, parts.month, 1, 0];
  }
  return [0, parts.year, 13, 2, 0];
}

export function compareBooksByReleaseAsc(
  left: Pick<ShortlistSortableBook, "published_on" | "published_kind" | "score" | "title">,
  right: Pick<ShortlistSortableBook, "published_on" | "published_kind" | "score" | "title">,
): number {
  const leftKey = releaseAscTuple(left);
  const rightKey = releaseAscTuple(right);
  for (let idx = 0; idx < leftKey.length; idx += 1) {
    if (leftKey[idx] !== rightKey[idx]) {
      return leftKey[idx] - rightKey[idx];
    }
  }
  return right.score - left.score || left.title.localeCompare(right.title);
}

export type ReleaseMonthGroup<T> = {
  key: string;
  label: string;
  kind: "month" | "year" | "undated";
  books: T[];
};

export function groupBooksByReleaseMonth<
  T extends {
    published_on?: string | null;
    published_kind?: string | null;
  },
>(books: readonly T[]): ReleaseMonthGroup<T>[] {
  const groups = new Map<string, ReleaseMonthGroup<T>>();
  for (const book of books) {
    const parts = parseReleaseDateParts(book.published_on, book.published_kind);
    let key: string;
    let label: string;
    let kind: "month" | "year" | "undated";
    if (parts === null) {
      key = "undated";
      label = "Date TBD";
      kind = "undated";
    } else if (parts.month !== null) {
      key = `${parts.year}-${String(parts.month).padStart(2, "0")}`;
      label = `${RELEASE_MONTH_NAMES[parts.month - 1]} ${parts.year}`;
      kind = "month";
    } else {
      key = `${parts.year}-year`;
      label = String(parts.year);
      kind = "year";
    }
    const existing = groups.get(key);
    if (existing) {
      existing.books.push(book);
    } else {
      groups.set(key, { key, label, kind, books: [book] });
    }
  }
  return [...groups.values()];
}

export function sortShortlistBooks<T extends ShortlistSortableBook>(
  books: readonly T[],
  sort: ShortlistSort,
  options: SortShortlistBooksOptions = {},
): T[] {
  return [...books].sort((left, right) => {
    if (sort === "release_asc") {
      return compareBooksByReleaseAsc(left, right);
    }
    if (sort === "custom") {
      const leftPos = normalizeShortlistPosition(left.shortlist_position);
      const rightPos = normalizeShortlistPosition(right.shortlist_position);
      if (leftPos !== null && rightPos !== null && leftPos !== rightPos) {
        return leftPos - rightPos;
      }
      if (leftPos !== null && rightPos === null) return -1;
      if (leftPos === null && rightPos !== null) return 1;
      return right.score - left.score || left.title.localeCompare(right.title);
    }
    if (sort === "title") {
      return left.title.localeCompare(right.title);
    }
    if (sort === "author") {
      return (
        left.author.localeCompare(right.author) ||
        left.title.localeCompare(right.title)
      );
    }
    if (sort === "oldest_saved" || sort === "newest_saved") {
      const leftMs = parseSavedAtMs(left.saved_at);
      const rightMs = parseSavedAtMs(right.saved_at);
      if (leftMs !== null && rightMs !== null && leftMs !== rightMs) {
        return sort === "oldest_saved" ? leftMs - rightMs : rightMs - leftMs;
      }
      if (leftMs !== null && rightMs === null) return -1;
      if (leftMs === null && rightMs !== null) return 1;
      return right.score - left.score || left.title.localeCompare(right.title);
    }
    if (sort === "published_newest" || sort === "published_oldest") {
      const leftKey = parsePublishedDateSortKey(left.published_on);
      const rightKey = parsePublishedDateSortKey(right.published_on);
      if (leftKey !== null && rightKey !== null && leftKey !== rightKey) {
        return sort === "published_newest"
          ? rightKey - leftKey
          : leftKey - rightKey;
      }
      if (leftKey !== null && rightKey === null) return -1;
      if (leftKey === null && rightKey !== null) return 1;
      return right.score - left.score || left.title.localeCompare(right.title);
    }
    if (sort === "shortest" || sort === "longest") {
      const leftPages = normalizePageCount(left.page_count);
      const rightPages = normalizePageCount(right.page_count);
      if (leftPages !== null && rightPages !== null && leftPages !== rightPages) {
        return sort === "shortest"
          ? leftPages - rightPages
          : rightPages - leftPages;
      }
      if (leftPages !== null && rightPages === null) return -1;
      if (leftPages === null && rightPages !== null) return 1;
      return right.score - left.score || left.title.localeCompare(right.title);
    }
    if (sort === "quickest_finish" || sort === "longest_finish") {
      const leftMinutes = estimateBookFinishTime(
        left,
        options.speedPreferences,
      ).effectiveMinutes;
      const rightMinutes = estimateBookFinishTime(
        right,
        options.speedPreferences,
      ).effectiveMinutes;
      if (
        leftMinutes !== null &&
        rightMinutes !== null &&
        leftMinutes !== rightMinutes
      ) {
        return sort === "quickest_finish"
          ? leftMinutes - rightMinutes
          : rightMinutes - leftMinutes;
      }
      if (leftMinutes !== null && rightMinutes === null) return -1;
      if (leftMinutes === null && rightMinutes !== null) return 1;
      return right.score - left.score || left.title.localeCompare(right.title);
    }
    return right.score - left.score || left.title.localeCompare(right.title);
  });
}

const DAY_MS = 86_400_000;

export function formatSavedWaitTime(
  value: string | null | undefined,
  nowMs = Date.now(),
): string | null {
  const savedMs = parseSavedAtMs(value);
  if (savedMs === null) return null;
  const elapsedMs = Math.max(0, nowMs - savedMs);
  const days = Math.floor(elapsedMs / DAY_MS);
  if (days < 1) return "Saved today";
  if (days === 1) return "Saved yesterday";
  if (days < 14) return `Saved ${days} days ago`;
  if (days < 60) {
    const weeks = Math.floor(days / 7);
    return `Saved ${weeks} ${weeks === 1 ? "week" : "weeks"} ago`;
  }
  if (days < 365) {
    const months = Math.max(2, Math.floor(days / 30));
    return `Saved ${months} months ago`;
  }
  const years = Math.floor(days / 365);
  return `Saved ${years} ${years === 1 ? "year" : "years"} ago`;
}

function defaultRandomUint32(): number {
  const buffer = new Uint32Array(1);
  globalThis.crypto.getRandomValues(buffer);
  return buffer[0];
}

function randomIndex(length: number, getRandomUint32: () => number): number {
  if (length <= 1) return 0;
  const range = 0x1_0000_0000;
  const limit = Math.floor(range / length) * length;
  for (let attempt = 0; attempt < 32; attempt += 1) {
    const sample = getRandomUint32() >>> 0;
    if (sample < limit) {
      return sample % length;
    }
  }
  return (getRandomUint32() >>> 0) % length;
}

export function pickRandomShortlistBook<T extends { id: number }>(
  books: readonly T[],
  seenIds: ReadonlySet<number>,
  previousId: number | null = null,
  getRandomUint32: () => number = defaultRandomUint32,
): { book: T | null; nextSeenIds: Set<number> } {
  if (books.length === 0) {
    return { book: null, nextSeenIds: new Set<number>() };
  }
  if (books.length === 1) {
    return { book: books[0], nextSeenIds: new Set<number>([books[0].id]) };
  }

  const unseen = books.filter((book) => !seenIds.has(book.id));
  if (unseen.length > 0) {
    const pool =
      previousId !== null && unseen.length > 1
        ? unseen.filter((book) => book.id !== previousId)
        : unseen;
    const chosen = pool[randomIndex(pool.length, getRandomUint32)];
    const nextSeenIds = new Set<number>(seenIds);
    nextSeenIds.add(chosen.id);
    return { book: chosen, nextSeenIds };
  }

  const resetPool =
    previousId !== null
      ? books.filter((book) => book.id !== previousId)
      : books;
  const pool = resetPool.length > 0 ? resetPool : books;
  const chosen = pool[randomIndex(pool.length, getRandomUint32)];
  return { book: chosen, nextSeenIds: new Set<number>([chosen.id]) };
}
