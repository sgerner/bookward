import type { BookFormat } from "#lib/book-format.js";
import type { LibraryStatus } from "#lib/components/reader/types.js";
import { normalizePersonalTags } from "#lib/personal-tags.js";
import { canonicalIsbn } from "#lib/reading-history-metadata.js";

export const BATCH_ISBN_RESOLVE_CONCURRENCY = 3;
export const MAX_BATCH_ISBN_QUEUE_SIZE = 100;

export type BatchIsbnDestination = "shortlist" | "read";

export type BatchIsbnDefaults = {
  destination: BatchIsbnDestination;
  owned: boolean;
  book_format: BookFormat | "";
  shelf_location: string;
  acquisition_source: string;
  tagsInput: string;
};

export type BatchIsbnRowStatus =
  | "queued"
  | "resolving"
  | "resolved"
  | "unresolved"
  | "committing"
  | "added"
  | "skipped"
  | "failed";

export type BatchIsbnResolvedPayload = {
  isbn: string;
  candidate_id: number;
  title: string;
  author: string;
  cover_url: string;
  isbn13: string;
  isbn10: string;
  release_date: string | null;
  date_kind: string;
  library_status: LibraryStatus | null;
  library_rating: number | null;
  score: number | null;
  verdict: string;
};

export type BatchIsbnQueueItem = {
  isbn: string;
  rawInput: string;
  status: BatchIsbnRowStatus;
  skipIfInLibrary: boolean;
  candidate_id: number | null;
  title: string;
  author: string;
  cover_url: string;
  isbn13: string;
  isbn10: string;
  release_date: string | null;
  date_kind: string;
  library_status: LibraryStatus | null;
  library_rating: number | null;
  score: number | null;
  verdict: string;
  error: string | null;
  commitMessage: string | null;
};

export type BatchIsbnParseResult = {
  accepted: Array<{ isbn: string; raw: string }>;
  duplicates: string[];
  invalid: Array<{ raw: string; reason: string }>;
  truncated: number;
};

export type BatchIsbnCommitItemResult = {
  isbn: string;
  candidate_id: number;
  status: "added" | "skipped" | "failed";
  message: string;
  library_status?: LibraryStatus | null;
};

export type BatchIsbnCommitResponse = {
  destination: BatchIsbnDestination;
  addedCount: number;
  skippedCount: number;
  failedCount: number;
  results: BatchIsbnCommitItemResult[];
};

const BOOK_ISBN13_RE = /^97[89][0-9]{10}$/;
const LEADING_ISBN_LABEL_RE = /^isbn(?:[-\s]?(?:10|13))?[\s:-]*/i;

export function normalizeBookBatchIsbn(raw: string): string {
  const cleaned = raw.trim().replace(LEADING_ISBN_LABEL_RE, "").trim();
  if (!cleaned) return "";
  const canonical = canonicalIsbn(cleaned);
  if (!canonical || !BOOK_ISBN13_RE.test(canonical)) return "";
  return canonical;
}

export function parseBatchIsbnInput(
  rawText: string,
  existingIsbns: ReadonlySet<string> = new Set(),
  maxQueueSize: number = MAX_BATCH_ISBN_QUEUE_SIZE,
): BatchIsbnParseResult {
  const tokens = rawText
    .split(/[\r\n,;]+/)
    .map((part) => part.trim())
    .filter(Boolean);

  const accepted: Array<{ isbn: string; raw: string }> = [];
  const duplicates: string[] = [];
  const invalid: Array<{ raw: string; reason: string }> = [];
  const seen = new Set<string>(existingIsbns);
  let truncated = 0;

  for (const raw of tokens) {
    const isbn = normalizeBookBatchIsbn(raw);
    if (!isbn) {
      invalid.push({
        raw,
        reason: "Not a valid 10-digit or 13-digit book ISBN checksum.",
      });
      continue;
    }
    if (seen.has(isbn)) {
      duplicates.push(isbn);
      continue;
    }
    if (seen.size >= maxQueueSize) {
      truncated += 1;
      continue;
    }
    seen.add(isbn);
    accepted.push({ isbn, raw });
  }

  return { accepted, duplicates, invalid, truncated };
}

export function parseBatchTagsInput(rawText: string): string[] {
  if (!rawText.trim()) return [];
  const parts = rawText
    .split(/[,;\r\n]+/)
    .map((part) => part.trim())
    .filter(Boolean);
  return normalizePersonalTags(parts);
}

export function createQueuedBatchIsbnItem(
  isbn: string,
  rawInput: string = isbn,
): BatchIsbnQueueItem {
  return {
    isbn,
    rawInput,
    status: "queued",
    skipIfInLibrary: false,
    candidate_id: null,
    title: "",
    author: "",
    cover_url: "",
    isbn13: isbn,
    isbn10: "",
    release_date: null,
    date_kind: "unknown",
    library_status: null,
    library_rating: null,
    score: null,
    verdict: "",
    error: null,
    commitMessage: null,
  };
}

export function isLibraryStatusExisting(
  status: LibraryStatus | null | undefined,
): boolean {
  return Boolean(status);
}

export type BoundedConcurrencyQueue = {
  enqueue: <T>(task: () => Promise<T>) => Promise<T>;
  clearPending: () => void;
  readonly activeCount: number;
  readonly pendingCount: number;
};

export function createBoundedConcurrencyQueue(
  maxConcurrent: number = BATCH_ISBN_RESOLVE_CONCURRENCY,
): BoundedConcurrencyQueue {
  const limit = Math.max(1, Math.min(Math.floor(maxConcurrent) || 1, BATCH_ISBN_RESOLVE_CONCURRENCY));
  let active = 0;
  const pending: Array<{
    task: () => Promise<unknown>;
    resolve: (value: unknown) => void;
    reject: (reason?: unknown) => void;
  }> = [];

  function drain() {
    while (active < limit && pending.length > 0) {
      const next = pending.shift();
      if (!next) break;
      active += 1;
      Promise.resolve()
        .then(() => next.task())
        .then(
          (result) => {
            active -= 1;
            next.resolve(result);
            drain();
          },
          (error) => {
            active -= 1;
            next.reject(error);
            drain();
          },
        );
    }
  }

  return {
    enqueue<T>(task: () => Promise<T>): Promise<T> {
      return new Promise<T>((resolve, reject) => {
        pending.push({
          task,
          resolve: resolve as (value: unknown) => void,
          reject,
        });
        drain();
      });
    },
    clearPending() {
      pending.length = 0;
    },
    get activeCount() {
      return active;
    },
    get pendingCount() {
      return pending.length;
    },
  };
}
