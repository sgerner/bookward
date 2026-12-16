export type ShortlistSort =
  | "score"
  | "custom"
  | "oldest_saved"
  | "newest_saved"
  | "published_newest"
  | "published_oldest"
  | "shortest"
  | "longest"
  | "title"
  | "author";

export const VALID_SHORTLIST_SORTS: readonly ShortlistSort[] = [
  "score",
  "custom",
  "oldest_saved",
  "newest_saved",
  "published_newest",
  "published_oldest",
  "shortest",
  "longest",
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
  page_count?: number | null;
  shortlist_position?: number | null;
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

export function sortShortlistBooks<T extends ShortlistSortableBook>(
  books: readonly T[],
  sort: ShortlistSort,
): T[] {
  return [...books].sort((left, right) => {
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
