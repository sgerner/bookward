import type { ParsedValue } from "#lib/reading-history-ratings.js";

export const READ_DATE_INPUT_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).";
export const READ_DATE_UPDATE_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD), or null to clear.";
export const FUTURE_READ_DATE_MESSAGE =
  "Completion date cannot be in the future.";

const IANA_TIMEZONE_PATTERN = /^[A-Za-z0-9_+.-]+(?:\/[A-Za-z0-9_+.-]+)*$/;
const MAX_LOCAL_OFFSET_MS = 14 * 60 * 60 * 1000;

export function formatLocalIsoDate(now: Date = new Date()): string {
  const year = String(now.getFullYear()).padStart(4, "0");
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function normalizeIanaTimeZone(raw: unknown): string | undefined {
  if (typeof raw !== "string") return undefined;
  const cleaned = raw.trim();
  if (
    !cleaned ||
    cleaned.length > 64 ||
    cleaned.includes("..") ||
    !IANA_TIMEZONE_PATTERN.test(cleaned)
  ) {
    return undefined;
  }
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: cleaned });
    return cleaned;
  } catch {
    return undefined;
  }
}

export function formatIsoDateInTimeZone(now: Date, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const year = parts.find((part) => part.type === "year")?.value ?? "";
  const month = parts.find((part) => part.type === "month")?.value ?? "";
  const day = parts.find((part) => part.type === "day")?.value ?? "";
  return `${year.padStart(4, "0")}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
}

export function resolveMaxIsoDate(
  timeZone?: unknown,
  now: Date = new Date(),
): string {
  const validTz = normalizeIanaTimeZone(timeZone);
  if (validTz) {
    return formatIsoDateInTimeZone(now, validTz);
  }
  const utcPlus14 = new Date(now.getTime() + MAX_LOCAL_OFFSET_MS);
  const year = String(utcPlus14.getUTCFullYear()).padStart(4, "0");
  const month = String(utcPlus14.getUTCMonth() + 1).padStart(2, "0");
  const day = String(utcPlus14.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function resolveBrowserTimeZone(): string {
  try {
    return (
      normalizeIanaTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone) ??
      ""
    );
  } catch {
    return "";
  }
}

export function parseCalendarDateParts(
  raw: string,
): { year: number; month: number; day: number; iso: string } | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
  const [year, month, day] = raw.split("-").map(Number);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (
    Number.isNaN(parsed.valueOf()) ||
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() + 1 !== month ||
    parsed.getUTCDate() !== day
  ) {
    return null;
  }
  return { year, month, day, iso: raw };
}

export function parseOptionalReadAtInput(
  raw: string,
  timeZone?: unknown,
  now: Date = new Date(),
): ParsedValue<string | undefined> {
  const cleaned = raw.trim();
  if (!cleaned) return { ok: true, value: undefined };
  const precision = parsePartialCalendarDate(cleaned);
  const partialValue = precision?.normalized;
  const normalized = cleaned.replace(/\//g, "-");
  const parts = parseCalendarDateParts(normalized);
  if (precision) {
    const maxDate = resolveMaxIsoDate(timeZone, now);
    const currentYearMonth = maxDate.slice(0, 7);
    if (
      precision.year > Number(maxDate.slice(0, 4)) ||
      (precision.kind === "month" && partialValue! > currentYearMonth)
    ) {
      return { ok: false, message: FUTURE_READ_DATE_MESSAGE };
    }
    return { ok: true, value: partialValue };
  }
  if (!parts) {
    return { ok: false, message: READ_DATE_INPUT_VALIDATION_MESSAGE };
  }
  if (parts.iso > resolveMaxIsoDate(timeZone, now)) {
    return { ok: false, message: FUTURE_READ_DATE_MESSAGE };
  }
  return { ok: true, value: parts.iso };
}

export function parseReadAtUpdatePayload(
  raw: unknown,
  timeZone?: unknown,
  now: Date = new Date(),
): ParsedValue<string | null> {
  if (raw === null) {
    return { ok: true, value: null };
  }
  if (typeof raw !== "string") {
    return { ok: false, message: READ_DATE_UPDATE_VALIDATION_MESSAGE };
  }
  const cleaned = raw.trim();
  if (!cleaned) {
    return { ok: false, message: READ_DATE_UPDATE_VALIDATION_MESSAGE };
  }
  const precision = parsePartialCalendarDate(cleaned);
  const partialValue = precision?.normalized;
  const normalized = cleaned.replace(/\//g, "-");
  const parts = parseCalendarDateParts(normalized);
  if (precision) {
    const maxDate = resolveMaxIsoDate(timeZone, now);
    const currentYearMonth = maxDate.slice(0, 7);
    if (
      precision.year > Number(maxDate.slice(0, 4)) ||
      (precision.kind === "month" && partialValue! > currentYearMonth)
    ) {
      return { ok: false, message: FUTURE_READ_DATE_MESSAGE };
    }
    return { ok: true, value: partialValue! };
  }
  if (!parts) {
    return { ok: false, message: READ_DATE_UPDATE_VALIDATION_MESSAGE };
  }
  if (parts.iso > resolveMaxIsoDate(timeZone, now)) {
    return { ok: false, message: FUTURE_READ_DATE_MESSAGE };
  }
  return { ok: true, value: parts.iso };
}

export type PartialCalendarDateParts =
  | { kind: "year"; year: number; normalized: string; sortIso: string }
  | {
      kind: "month";
      year: number;
      month: number;
      normalized: string;
      sortIso: string;
    };

export function parsePartialCalendarDate(
  raw: string,
): PartialCalendarDateParts | null {
  const trimmed = raw.trim();
  if (/^\d{4}$/.test(trimmed)) {
    const year = Number(trimmed);
    if (year < 1000 || year > 9999) return null;
    return {
      kind: "year",
      year,
      normalized: trimmed,
      sortIso: `${trimmed}-01-01`,
    };
  }
  const monthMatch = trimmed.match(/^(\d{4})[-/](\d{2})$/);
  if (monthMatch) {
    const year = Number(monthMatch[1]);
    const month = Number(monthMatch[2]);
    if (year < 1000 || year > 9999 || month < 1 || month > 12) return null;
    const normalized = `${monthMatch[1]}-${monthMatch[2]}`;
    return {
      kind: "month",
      year,
      month,
      normalized,
      sortIso: `${normalized}-01`,
    };
  }
  return null;
}

const BARE_PARTIAL_OR_CALENDAR_RE = /^\d{4}(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?$/;

export function toDateInputValue(
  value: string | null | undefined,
  options?: { timeZone?: string },
): string {
  if (!value) return "";
  const trimmed = value.trim();
  if (!trimmed) return "";
  if (/^\d{4}[-/]\d{2}[-/]\d{2}$/.test(trimmed)) {
    const normalized = trimmed.replace(/\//g, "-");
    const parts = parseCalendarDateParts(normalized);
    return parts ? parts.iso : "";
  }
  if (BARE_PARTIAL_OR_CALENDAR_RE.test(trimmed)) {
    return "";
  }
  const parsed = new Date(trimmed);
  if (!Number.isNaN(parsed.valueOf())) {
    const validTz = normalizeIanaTimeZone(options?.timeZone);
    return validTz
      ? formatIsoDateInTimeZone(parsed, validTz)
      : formatLocalIsoDate(parsed);
  }
  const match = trimmed.replace(/\//g, "-").match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : "";
}

export function toReadAtInputValue(
  value: string | null | undefined,
  options?: { timeZone?: string },
): string {
  if (!value) return "";
  const partial = parsePartialCalendarDate(value);
  return partial?.normalized ?? toDateInputValue(value, options);
}

export function formatHistoryDate(
  value: string | null | undefined,
  options?: { locale?: Intl.LocalesArgument; timeZone?: string },
): string {
  if (!value) return "Not provided";
  const trimmed = value.trim();
  if (!trimmed) return "Not provided";
  const partial = parsePartialCalendarDate(trimmed);
  if (partial) {
    if (partial.kind === "year") {
      return partial.normalized;
    }
    const monthDate = new Date(Date.UTC(partial.year, partial.month - 1, 1));
    return monthDate.toLocaleDateString(options?.locale, {
      year: "numeric",
      month: "short",
      timeZone: "UTC",
    });
  }
  if (/^\d{4}[-/]\d{2}[-/]\d{2}$/.test(trimmed)) {
    const parts = parseCalendarDateParts(trimmed.replace(/\//g, "-"));
    if (!parts) return value;
    const utcDate = new Date(Date.UTC(parts.year, parts.month - 1, parts.day));
    return utcDate.toLocaleDateString(options?.locale, {
      year: "numeric",
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    });
  }
  if (BARE_PARTIAL_OR_CALENDAR_RE.test(trimmed)) {
    return value;
  }
  const date = new Date(trimmed);
  if (Number.isNaN(date.valueOf())) return value;
  const validTz = normalizeIanaTimeZone(options?.timeZone);
  return date.toLocaleDateString(options?.locale, {
    year: "numeric",
    month: "short",
    day: "numeric",
    ...(validTz ? { timeZone: validTz } : {}),
  });
}

export function isReadDateSaveDisabled(params: {
  savedReadAt: string | null | undefined;
  draftValue?: string;
  badInput?: boolean;
  pending?: boolean;
  timeZone?: string;
}): boolean {
  if (params.pending) return true;
  if (params.badInput) return false;
  const saved = toReadAtInputValue(
    params.savedReadAt,
    params.timeZone ? { timeZone: params.timeZone } : undefined,
  );
  const current = (
    params.draftValue !== undefined ? params.draftValue : saved
  ).trim();
  return current === saved;
}

export type DateOverridePatch = {
  read_at: string | null;
  source?: string;
};

export function applyReadingHistoryDatePatch<
  T extends { id: number; read_at: string | null; source?: string },
>(items: readonly T[], id: number, patch: DateOverridePatch): T[] {
  return items.map((item) =>
    item.id === id
      ? {
          ...item,
          read_at: patch.read_at,
          ...(patch.source !== undefined ? { source: patch.source } : {}),
        }
      : item,
  );
}

function normalizeRecentReadAtKey(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  const partial = parsePartialCalendarDate(trimmed);
  if (partial) return partial.sortIso;
  return trimmed.replace(/\//g, "-");
}

function sqliteTimestampMs(raw: string | null | undefined): number {
  const trimmed = (raw ?? "").trim();
  if (!trimmed) return 0;
  const partial = parsePartialCalendarDate(trimmed);
  if (partial) {
    return partial.kind === "year"
      ? Date.UTC(partial.year, 0, 1)
      : Date.UTC(partial.year, partial.month - 1, 1);
  }
  const normalizedSlashes = trimmed.replace(/\//g, "-");
  if (/^\d{4}-\d{2}-\d{2}$/.test(normalizedSlashes)) {
    const parts = parseCalendarDateParts(normalizedSlashes);
    if (!parts) return 0;
    return Date.UTC(parts.year, parts.month - 1, parts.day);
  }
  const normalizedNaive =
    /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(trimmed)
      ? `${trimmed.replace(" ", "T")}Z`
      : trimmed;
  const parsed = Date.parse(normalizedNaive);
  return Number.isFinite(parsed) ? parsed : 0;
}

export function compareRecentReadsOrder<
  T extends {
    id: number;
    read_at?: string | null;
    created_at?: string | null;
  },
>(left: T, right: T): number {
  const leftReadAt = (left.read_at ?? "").trim();
  const rightReadAt = (right.read_at ?? "").trim();
  const leftUndated = leftReadAt === "" ? 1 : 0;
  const rightUndated = rightReadAt === "" ? 1 : 0;
  if (leftUndated !== rightUndated) {
    return leftUndated - rightUndated;
  }

  const leftTime = leftUndated
    ? sqliteTimestampMs(left.created_at)
    : sqliteTimestampMs(leftReadAt);
  const rightTime = rightUndated
    ? sqliteTimestampMs(right.created_at)
    : sqliteTimestampMs(rightReadAt);
  if (rightTime !== leftTime) {
    return rightTime - leftTime;
  }

  const leftRaw = leftUndated
    ? (left.created_at ?? "")
    : normalizeRecentReadAtKey(leftReadAt);
  const rightRaw = rightUndated
    ? (right.created_at ?? "")
    : normalizeRecentReadAtKey(rightReadAt);
  if (rightRaw !== leftRaw) {
    return rightRaw < leftRaw ? -1 : 1;
  }

  return right.id - left.id;
}
