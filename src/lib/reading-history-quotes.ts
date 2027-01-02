import type {
  BookQuoteLocationType,
  BookQuoteReviewAction,
  BookQuoteReviewState,
  BookQuoteReviewStateFilter,
} from "#lib/components/reader/types.js";

export const MAX_BOOK_QUOTE_TEXT_LENGTH = 5_000;
export const MAX_BOOK_QUOTE_NOTE_LENGTH = 2_000;
export const MAX_BOOK_QUOTE_LOCATION_LENGTH = 64;
export const MAX_BOOK_QUOTE_TAGS = 12;
export const MAX_BOOK_QUOTE_TAG_LENGTH = 40;
export const MAX_ENTITY_NOTE_LENGTH = 4_000;

export const BOOK_QUOTE_LOCATION_TYPES: readonly BookQuoteLocationType[] = [
  "page",
  "chapter",
  "percent",
];

export const BOOK_QUOTE_REVIEW_STATES: readonly BookQuoteReviewState[] = [
  "active",
  "mastered",
  "archived",
];

export const BOOK_QUOTE_REVIEW_ACTIONS: readonly BookQuoteReviewAction[] = [
  "soon",
  "later",
  "someday",
  "master",
  "archive",
];

export const BOOK_QUOTE_EXPORT_FORMATS = ["markdown", "csv"] as const;
export type BookQuoteExportFormat = (typeof BOOK_QUOTE_EXPORT_FORMATS)[number];
export const QUOTE_EXPORT_FORMAT_MESSAGE =
  "Unsupported export format. Use 'markdown' or 'csv'.";

export const QUOTE_REVIEW_STATE_MESSAGE =
  "Review state must be one of: active, mastered, or archived.";
export const QUOTE_REVIEW_STATE_FILTER_MESSAGE =
  "review_state must be one of: all, active, mastered, archived, or retired.";
export const QUOTE_REVIEW_ACTION_MESSAGE =
  "Review action must be one of: soon, later, someday, master, or archive.";

export const BOOK_QUOTE_LOCATION_OPTIONS: readonly {
  value: BookQuoteLocationType;
  label: string;
  placeholder: string;
}[] = [
  { value: "page", label: "Page", placeholder: "e.g. 42 or 42-45" },
  { value: "chapter", label: "Chapter", placeholder: "e.g. 3 or Prologue" },
  { value: "percent", label: "Percent", placeholder: "e.g. 45" },
];

export const QUOTE_TEXT_REQUIRED_MESSAGE = "Enter a quote before saving.";
export const QUOTE_TEXT_TYPE_MESSAGE = "Quote text must be a string.";
export const QUOTE_TEXT_LENGTH_MESSAGE =
  "Quote text must be 5,000 characters or fewer.";

export const QUOTE_NOTE_TYPE_MESSAGE = "Quote note must be a string or null.";
export const QUOTE_NOTE_LENGTH_MESSAGE =
  "Quote note must be 2,000 characters or fewer.";

export const QUOTE_LOCATION_TYPE_MESSAGE =
  "Location type must be one of: page, chapter, or percent.";
export const QUOTE_LOCATION_VALUE_TYPE_MESSAGE =
  "Location value must be a string or null.";
export const QUOTE_LOCATION_VALUE_REQUIRED_MESSAGE =
  "Enter a location value when a location type is selected.";
export const QUOTE_LOCATION_TYPE_REQUIRED_MESSAGE =
  "Choose a location type (page, chapter, or percent) when entering a location.";
export const QUOTE_LOCATION_LENGTH_MESSAGE =
  "Location value must be 64 characters or fewer.";
export const QUOTE_PAGE_INVALID_MESSAGE =
  "Page location must be a positive page number or range (for example, 42 or 42-45).";
export const QUOTE_PERCENT_INVALID_MESSAGE =
  "Percent location must be a number between 0 and 100.";
export const QUOTE_TAGS_TYPE_MESSAGE =
  "Quote theme tags must be a list of strings.";
export const QUOTE_TAGS_COUNT_MESSAGE = `Use ${MAX_BOOK_QUOTE_TAGS} theme tags or fewer per quote.`;
export const QUOTE_TAG_LENGTH_MESSAGE = `Each theme tag must be ${MAX_BOOK_QUOTE_TAG_LENGTH} characters or fewer.`;
export const ENTITY_NOTE_TYPE_MESSAGE =
  "Entity type must be 'author', 'series', 'narrator', or 'translator'.";
export const ENTITY_NOTE_TEXT_TYPE_MESSAGE =
  "Note must be a string or null.";
export const ENTITY_NOTE_LENGTH_MESSAGE =
  "Note must be 4,000 characters or fewer.";

const PAGE_RANGE_RE = /^([1-9]\d*)(?:\s*[-–]\s*([1-9]\d*))?$/;
const PERCENT_RE = /^(\d+(?:\.\d+)?)\s*%?$/;

export function normalizeBookQuoteText(value: string): string {
  return value.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
}

export const normalizeBookQuoteNote = normalizeBookQuoteText;

export function parseBookQuoteText(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_TEXT_TYPE_MESSAGE };
  }
  const normalized = normalizeBookQuoteText(value);
  if (!normalized) {
    return { ok: false, message: QUOTE_TEXT_REQUIRED_MESSAGE };
  }
  if (normalized.length > MAX_BOOK_QUOTE_TEXT_LENGTH) {
    return { ok: false, message: QUOTE_TEXT_LENGTH_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseBookQuoteNote(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_NOTE_TYPE_MESSAGE };
  }
  const normalized = normalizeBookQuoteNote(value);
  if (normalized.length > MAX_BOOK_QUOTE_NOTE_LENGTH) {
    return { ok: false, message: QUOTE_NOTE_LENGTH_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseBookQuoteLocation(
  rawType: unknown,
  rawValue: unknown,
):
  | {
      ok: true;
      location_type: BookQuoteLocationType | null;
      location_value: string | null;
    }
  | { ok: false; message: string } {
  let locType: BookQuoteLocationType | null = null;
  if (rawType === null || rawType === undefined) {
    locType = null;
  } else if (typeof rawType === "string") {
    const cleaned = rawType.trim().toLowerCase();
    if (!cleaned) {
      locType = null;
    } else if (
      cleaned === "page" ||
      cleaned === "chapter" ||
      cleaned === "percent"
    ) {
      locType = cleaned;
    } else {
      return { ok: false, message: QUOTE_LOCATION_TYPE_MESSAGE };
    }
  } else {
    return { ok: false, message: QUOTE_LOCATION_TYPE_MESSAGE };
  }

  let locValue: string | null = null;
  if (rawValue === null || rawValue === undefined) {
    locValue = null;
  } else if (typeof rawValue === "string") {
    const cleaned = normalizeBookQuoteText(rawValue);
    locValue = cleaned || null;
  } else {
    return { ok: false, message: QUOTE_LOCATION_VALUE_TYPE_MESSAGE };
  }

  if (locType === null && locValue === null) {
    return { ok: true, location_type: null, location_value: null };
  }
  if (locType === null && locValue !== null) {
    return { ok: false, message: QUOTE_LOCATION_TYPE_REQUIRED_MESSAGE };
  }
  if (locType !== null && locValue === null) {
    return { ok: false, message: QUOTE_LOCATION_VALUE_REQUIRED_MESSAGE };
  }

  if (locValue!.length > MAX_BOOK_QUOTE_LOCATION_LENGTH) {
    return { ok: false, message: QUOTE_LOCATION_LENGTH_MESSAGE };
  }

  if (locType === "page") {
    const match = PAGE_RANGE_RE.exec(locValue!);
    if (!match) {
      return { ok: false, message: QUOTE_PAGE_INVALID_MESSAGE };
    }
    const startPage = Number(match[1]);
    if (match[2] !== undefined) {
      const endPage = Number(match[2]);
      if (endPage < startPage) {
        return { ok: false, message: QUOTE_PAGE_INVALID_MESSAGE };
      }
      locValue = `${startPage}-${endPage}`;
    } else {
      locValue = String(startPage);
    }
  } else if (locType === "percent") {
    const match = PERCENT_RE.exec(locValue!);
    if (!match) {
      return { ok: false, message: QUOTE_PERCENT_INVALID_MESSAGE };
    }
    const pct = Number(match[1]);
    if (!Number.isFinite(pct) || pct < 0 || pct > 100) {
      return { ok: false, message: QUOTE_PERCENT_INVALID_MESSAGE };
    }
    locValue = Number.isInteger(pct) ? String(pct) : String(pct);
  }

  return { ok: true, location_type: locType, location_value: locValue };
}

export function formatQuoteLocationBadge(
  locationType: BookQuoteLocationType | null | undefined,
  locationValue: string | null | undefined,
): string {
  if (!locationType || !locationValue) return "";
  if (locationType === "page") {
    return `${locationValue.includes("-") ? "pp." : "p."} ${locationValue}`;
  }
  if (locationType === "chapter") {
    return `Ch. ${locationValue}`;
  }
  if (locationType === "percent") {
    return `${locationValue}%`;
  }
  return locationValue;
}

export function formatQuoteTimestamp(value: string | null | undefined): string {
  const raw = (value ?? "").trim();
  if (!raw) return "";
  const isoMatch = /^(\d{4}-\d{2}-\d{2})/.exec(raw);
  if (isoMatch) return isoMatch[1];
  return raw;
}

/** Local calendar date for a review timestamp, which the engine stores in UTC. */
export function formatQuoteReviewDate(value: string | null | undefined): string {
  const raw = (value ?? "").trim();
  if (!raw) return "";
  const date = new Date(`${raw.replace(" ", "T").replace(/(\.\d{3})\d+$/, "$1")}Z`);
  if (Number.isNaN(date.getTime())) return formatQuoteTimestamp(raw);
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function normalizeBookQuoteTag(value: string): string {
  return value.replace(/\s+/g, " ").trim().toLowerCase();
}

export function parseBookQuoteTags(
  value: unknown,
): { ok: true; value: string[] } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: [] };
  }
  if (!Array.isArray(value)) {
    return { ok: false, message: QUOTE_TAGS_TYPE_MESSAGE };
  }
  const normalized: string[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") {
      return { ok: false, message: QUOTE_TAGS_TYPE_MESSAGE };
    }
    const cleaned = normalizeBookQuoteTag(item);
    if (!cleaned) continue;
    if (cleaned.length > MAX_BOOK_QUOTE_TAG_LENGTH) {
      return { ok: false, message: QUOTE_TAG_LENGTH_MESSAGE };
    }
    if (seen.has(cleaned)) continue;
    seen.add(cleaned);
    normalized.push(cleaned);
    if (normalized.length > MAX_BOOK_QUOTE_TAGS) {
      return { ok: false, message: QUOTE_TAGS_COUNT_MESSAGE };
    }
  }
  return { ok: true, value: normalized };
}

export function parseBookQuoteTagInput(
  raw: string,
): { ok: true; value: string[] } | { ok: false; message: string } {
  const parts = raw
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
  return parseBookQuoteTags(parts);
}

export type EntityNoteType = "author" | "series" | "narrator" | "translator";

export function parseEntityNoteType(
  value: unknown,
): { ok: true; value: EntityNoteType } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: ENTITY_NOTE_TYPE_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (
    cleaned === "author" ||
    cleaned === "series" ||
    cleaned === "narrator" ||
    cleaned === "translator"
  ) {
    return { ok: true, value: cleaned };
  }
  return { ok: false, message: ENTITY_NOTE_TYPE_MESSAGE };
}

export function parseEntityNote(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: ENTITY_NOTE_TEXT_TYPE_MESSAGE };
  }
  const normalized = normalizeBookQuoteText(value);
  if (normalized.length > MAX_ENTITY_NOTE_LENGTH) {
    return { ok: false, message: ENTITY_NOTE_LENGTH_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseBookQuoteReviewState(
  value: unknown,
): { ok: true; value: BookQuoteReviewState } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_REVIEW_STATE_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (cleaned === "active" || cleaned === "mastered" || cleaned === "archived") {
    return { ok: true, value: cleaned };
  }
  return { ok: false, message: QUOTE_REVIEW_STATE_MESSAGE };
}

export function parseBookQuoteReviewStateFilter(
  value: unknown,
):
  | { ok: true; value: Exclude<BookQuoteReviewStateFilter, "all"> }
  | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_REVIEW_STATE_FILTER_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || cleaned === "all") {
    return { ok: true, value: "" };
  }
  if (
    cleaned === "active" ||
    cleaned === "mastered" ||
    cleaned === "archived" ||
    cleaned === "retired"
  ) {
    return { ok: true, value: cleaned };
  }
  return { ok: false, message: QUOTE_REVIEW_STATE_FILTER_MESSAGE };
}

export function parseBookQuoteReviewAction(
  value: unknown,
): { ok: true; value: BookQuoteReviewAction } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_REVIEW_ACTION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (
    cleaned === "soon" ||
    cleaned === "later" ||
    cleaned === "someday" ||
    cleaned === "master" ||
    cleaned === "archive"
  ) {
    return { ok: true, value: cleaned };
  }
  return { ok: false, message: QUOTE_REVIEW_ACTION_MESSAGE };
}

export function parseBookQuoteExportFormat(
  value: unknown,
): { ok: true; value: BookQuoteExportFormat } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: QUOTE_EXPORT_FORMAT_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (cleaned === "markdown" || cleaned === "csv") {
    return { ok: true, value: cleaned };
  }
  return { ok: false, message: QUOTE_EXPORT_FORMAT_MESSAGE };
}

export function buildQuotesExportUrl(options: {
  format: BookQuoteExportFormat;
  q?: string;
  readId?: number | null;
  tag?: string;
  reviewState?: Exclude<BookQuoteReviewStateFilter, "all">;
}): string {
  const params = new URLSearchParams();
  params.set("format", options.format);
  const trimmedQ = (options.q ?? "").trim();
  if (trimmedQ) {
    params.set("q", trimmedQ);
  }
  if (
    typeof options.readId === "number" &&
    Number.isSafeInteger(options.readId) &&
    options.readId > 0
  ) {
    params.set("read_id", String(options.readId));
  }
  const normalizedTag = normalizeBookQuoteTag(options.tag ?? "");
  if (normalizedTag) {
    params.set("tag", normalizedTag);
  }
  if (options.reviewState) {
    params.set("review_state", options.reviewState);
  }
  return `/api/export/quotes?${params.toString()}`;
}
