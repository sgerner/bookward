import {
  effectiveBookRating,
  type FocusDocumentLike,
  type FocusableElementLike,
  type ParsedValue,
  type ReadingHistoryCommittedPatch,
} from "#lib/reading-history-ratings.js";

export const READ_DATE_INPUT_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).";
export const READ_DATE_UPDATE_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD), or null to clear.";
export const FUTURE_READ_DATE_MESSAGE =
  "Completion date cannot be in the future.";

const IANA_TIMEZONE_PATTERN = /^[A-Za-z0-9_+.-]+(?:\/[A-Za-z0-9_+.-]+)*$/;
const MAX_LOCAL_OFFSET_MS = 14 * 60 * 60 * 1000;

const hasOwn = (record: object, key: PropertyKey): boolean =>
  Object.prototype.hasOwnProperty.call(record, key);

function hasAnyOwnKeys(record: object): boolean {
  for (const key in record) {
    if (hasOwn(record, key)) return true;
  }
  return false;
}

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

export function formatDateConfirmation(
  title: string,
  readAt: string | null,
): string {
  if (readAt === null) {
    return `Cleared completion date for "${title}".`;
  }
  return `Updated completion date for "${title}" to ${readAt}.`;
}

export function formatDateRollbackError(title: string, error: unknown): string {
  const cleanTitle = title.trim();
  const rawMessage = error instanceof Error ? error.message.trim() : "";
  if (!cleanTitle) {
    return (
      rawMessage ||
      "Completion date could not be saved. Your change was reverted."
    );
  }
  if (rawMessage && rawMessage.includes(cleanTitle)) {
    return rawMessage;
  }
  if (
    !rawMessage ||
    rawMessage === "Completion date could not be saved." ||
    rawMessage ===
      "Completion date could not be saved. Your change was reverted."
  ) {
    return `Completion date for "${cleanTitle}" could not be saved. Your change was reverted.`;
  }
  return `Completion date for "${cleanTitle}" could not be saved: ${rawMessage}`;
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

export function effectiveBookDatePatch(
  id: number,
  serverReadAt: string | null | undefined,
  serverSource: string | undefined,
  overrides: Record<number, DateOverridePatch>,
): { read_at: string | null; source: string } {
  if (hasOwn(overrides, id)) {
    const patch = overrides[id];
    return {
      read_at: patch.read_at,
      source: patch.source ?? serverSource ?? "",
    };
  }
  return {
    read_at: serverReadAt ?? null,
    source: serverSource ?? "",
  };
}

export function applyDateOverrides<
  T extends { id: number; read_at: string | null; source?: string },
>(items: readonly T[], overrides: Record<number, DateOverridePatch>): T[] {
  return items.map((item) => {
    if (!hasOwn(overrides, item.id)) return item;
    const next = effectiveBookDatePatch(
      item.id,
      item.read_at,
      item.source,
      overrides,
    );
    const sameReadAt = next.read_at === item.read_at;
    const sameSource =
      item.source === undefined || next.source === item.source;
    if (sameReadAt && sameSource) return item;
    return {
      ...item,
      read_at: next.read_at,
      ...(item.source !== undefined ? { source: next.source } : {}),
    };
  });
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

type RecentReadSortKey = {
  id: number;
  undated: 0 | 1;
  timeMs: number;
  rawSource: string;
  normalizedRaw: string | null;
};

function buildRecentReadSortKey(item: {
  id: number;
  read_at?: string | null;
  created_at?: string | null;
}): RecentReadSortKey {
  const trimmedReadAt = (item.read_at ?? "").trim();
  if (trimmedReadAt === "") {
    const createdAt = item.created_at ?? "";
    return {
      id: item.id,
      undated: 1,
      timeMs: sqliteTimestampMs(createdAt),
      rawSource: createdAt,
      normalizedRaw: createdAt,
    };
  }
  return {
    id: item.id,
    undated: 0,
    timeMs: sqliteTimestampMs(trimmedReadAt),
    rawSource: trimmedReadAt,
    normalizedRaw: null,
  };
}

function resolveRecentReadRawTieKey(key: RecentReadSortKey): string {
  if (key.normalizedRaw === null) {
    key.normalizedRaw = normalizeRecentReadAtKey(key.rawSource);
  }
  return key.normalizedRaw;
}

function compareRecentReadSortKeys(
  left: RecentReadSortKey,
  right: RecentReadSortKey,
): number {
  if (left.undated !== right.undated) {
    return left.undated - right.undated;
  }
  if (right.timeMs !== left.timeMs) {
    return right.timeMs - left.timeMs;
  }
  const leftRaw = resolveRecentReadRawTieKey(left);
  const rightRaw = resolveRecentReadRawTieKey(right);
  if (rightRaw !== leftRaw) {
    return rightRaw < leftRaw ? -1 : 1;
  }
  return right.id - left.id;
}

export function compareRecentReadsOrder<
  T extends {
    id: number;
    read_at?: string | null;
    created_at?: string | null;
  },
>(left: T, right: T): number {
  return compareRecentReadSortKeys(
    buildRecentReadSortKey(left),
    buildRecentReadSortKey(right),
  );
}

const TOP_RECENT_BUFFER_THRESHOLD = 64;

type LoadedRecentReadEntry = {
  id: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
};

type SelectedRecentReadCandidate<T> = {
  key: RecentReadSortKey;
  serverItem?: T;
  loadedItem?: LoadedRecentReadEntry;
};

function insertTopRecentCandidate<T>(
  top: SelectedRecentReadCandidate<T>[],
  maxItems: number,
  key: RecentReadSortKey,
  serverItem: T | undefined,
  loadedItem: LoadedRecentReadEntry | undefined,
): void {
  if (
    top.length === maxItems &&
    compareRecentReadSortKeys(key, top[maxItems - 1].key) >= 0
  ) {
    return;
  }
  let low = 0;
  let high = top.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (compareRecentReadSortKeys(key, top[mid].key) < 0) {
      high = mid;
    } else {
      low = mid + 1;
    }
  }
  const candidate: SelectedRecentReadCandidate<T> = {
    key,
    serverItem,
    loadedItem,
  };
  if (top.length < maxItems) {
    top.splice(low, 0, candidate);
  } else {
    for (let i = maxItems - 1; i > low; i -= 1) {
      top[i] = top[i - 1];
    }
    top[low] = candidate;
  }
}

function materializeRecentRead<
  T extends {
    id: number;
    title: string;
    author: string;
    additional_authors?: string;
    isbn?: string | null;
    rating: number | null;
    read_at?: string | null;
    source?: string;
    created_at?: string;
  },
>(
  candidate: SelectedRecentReadCandidate<T>,
  dateOverrides: Record<number, DateOverridePatch>,
  ratingOverrides: Record<number, number | null>,
): T {
  const { serverItem, loadedItem } = candidate;
  let base: T;
  if (serverItem && loadedItem) {
    base = {
      ...serverItem,
      ...(loadedItem.additional_authors !== undefined
        ? {
            additional_authors:
              loadedItem.additional_authors ||
              serverItem.additional_authors ||
              "",
          }
        : {}),
      ...(loadedItem.isbn !== undefined
        ? { isbn: loadedItem.isbn ?? serverItem.isbn ?? null }
        : {}),
      rating: loadedItem.rating,
      read_at: loadedItem.read_at,
      ...("source" in serverItem || loadedItem.source !== undefined
        ? { source: loadedItem.source }
        : {}),
      created_at: loadedItem.created_at || serverItem.created_at,
    } as T;
  } else if (loadedItem) {
    base = {
      id: loadedItem.id,
      title: loadedItem.title,
      author: loadedItem.author,
      ...(loadedItem.additional_authors !== undefined
        ? { additional_authors: loadedItem.additional_authors }
        : {}),
      ...(loadedItem.isbn !== undefined ? { isbn: loadedItem.isbn } : {}),
      rating: loadedItem.rating,
      read_at: loadedItem.read_at,
      source: loadedItem.source,
      created_at: loadedItem.created_at,
    } as T;
  } else {
    base = serverItem as T;
  }

  const rating = effectiveBookRating(base.id, base.rating, ratingOverrides);
  const datePatch = effectiveBookDatePatch(
    base.id,
    base.read_at,
    base.source,
    dateOverrides,
  );
  const sameRating = rating === base.rating;
  const sameReadAt = datePatch.read_at === (base.read_at ?? null);
  const sameSource =
    base.source === undefined || datePatch.source === base.source;
  if (sameRating && sameReadAt && sameSource) {
    return base;
  }
  return {
    ...base,
    rating,
    read_at: datePatch.read_at,
    ...(base.source !== undefined ? { source: datePatch.source } : {}),
  };
}

export function deriveRecentReads<
  T extends {
    id: number;
    title: string;
    author: string;
    additional_authors?: string;
    isbn?: string | null;
    rating: number | null;
    read_at?: string | null;
    source?: string;
    created_at?: string;
  },
>(
  serverHistory: readonly T[],
  loadedHistory: ReadonlyArray<LoadedRecentReadEntry>,
  dateOverrides: Record<number, DateOverridePatch>,
  ratingOverrides: Record<number, number | null>,
  limit = 12,
): T[] {
  const maxItems =
    limit === Number.POSITIVE_INFINITY
      ? Number.POSITIVE_INFINITY
      : Math.floor(limit);
  if (!(maxItems > 0)) return [];

  const hasDateOverrides = hasAnyOwnKeys(dateOverrides);
  if (!hasDateOverrides && loadedHistory.length === 0) {
    return serverHistory.slice(0, maxItems).map((item) => {
      const rating = effectiveBookRating(item.id, item.rating, ratingOverrides);
      return rating === item.rating ? item : { ...item, rating };
    });
  }

  const serverById = new Map<number, T>();
  for (const item of serverHistory) {
    serverById.set(item.id, item);
  }
  const matchedServerIds = new Set<number>();
  const useBoundedBuffer = maxItems <= TOP_RECENT_BUFFER_THRESHOLD;
  const selected: SelectedRecentReadCandidate<T>[] = [];

  const consider = (
    key: RecentReadSortKey,
    serverItem: T | undefined,
    loadedItem: LoadedRecentReadEntry | undefined,
  ) => {
    if (useBoundedBuffer) {
      insertTopRecentCandidate(selected, maxItems, key, serverItem, loadedItem);
    } else {
      selected.push({ key, serverItem, loadedItem });
    }
  };

  for (const entry of loadedHistory) {
    const serverItem = serverById.get(entry.id);
    if (serverItem !== undefined) {
      matchedServerIds.add(entry.id);
    }
    const effectiveReadAt =
      hasDateOverrides && hasOwn(dateOverrides, entry.id)
        ? dateOverrides[entry.id].read_at
        : entry.read_at;
    const effectiveCreatedAt = entry.created_at || serverItem?.created_at;
    const key = buildRecentReadSortKey({
      id: entry.id,
      read_at: effectiveReadAt,
      created_at: effectiveCreatedAt,
    });
    consider(key, serverItem, entry);
  }

  for (const item of serverById.values()) {
    if (matchedServerIds.has(item.id)) continue;
    const effectiveReadAt =
      hasDateOverrides && hasOwn(dateOverrides, item.id)
        ? dateOverrides[item.id].read_at
        : item.read_at;
    const key = buildRecentReadSortKey({
      id: item.id,
      read_at: effectiveReadAt,
      created_at: item.created_at,
    });
    consider(key, item, undefined);
  }

  const top = useBoundedBuffer
    ? selected
    : selected
        .sort((left, right) => compareRecentReadSortKeys(left.key, right.key))
        .slice(0, maxItems);

  return top.map((candidate) =>
    materializeRecentRead(candidate, dateOverrides, ratingOverrides),
  );
}

export type DateSaveResult = {
  read_at: string | null;
  source?: string;
  committedPatch?: ReadingHistoryCommittedPatch;
};

export type DateSaveFn = (
  id: number,
  readAt: string | null,
) => Promise<DateSaveResult>;

export type DateControllerState = {
  overrides: Record<number, DateOverridePatch>;
  committed: Record<number, DateOverridePatch>;
  pendingIds: Set<number>;
};

export type ReadingHistoryDateControllerOptions = {
  saveDate: DateSaveFn;
  onStateChange?: (state: DateControllerState) => void;
  onItemDateChange?: (id: number, patch: DateOverridePatch) => void;
  onCommittedSuccess?: (result: {
    id: number;
    title: string;
    read_at: string | null;
    source?: string;
    committedPatch?: ReadingHistoryCommittedPatch;
  }) => void;
  onRollbackError?: (result: {
    id: number;
    title: string;
    revertedPatch: DateOverridePatch;
    serverMutatedBeforeFailure: boolean;
    committedPatch?: ReadingHistoryCommittedPatch;
    error: unknown;
  }) => void;
  afterDomUpdate?: () => Promise<void>;
  doc?: FocusDocumentLike | null;
};

export function createReadingHistoryDateController(
  options: ReadingHistoryDateControllerOptions,
) {
  let overrides: Record<number, DateOverridePatch> = {};
  let committed: Record<number, DateOverridePatch> = {};
  let pendingIds = new Set<number>();
  const inFlightIds = new Set<number>();
  const inFlightPromises = new Map<number, Promise<void>>();
  const queuedById = new Map<
    number,
    { title: string; readAt: string | null }
  >();

  const emitState = () => {
    options.onStateChange?.({
      overrides,
      committed,
      pendingIds,
    });
  };

  function getState(): DateControllerState {
    return { overrides, committed, pendingIds };
  }

  function reconcileServerHistory(): void {
    if (pendingIds.size === 0) {
      const hasCommitted = hasAnyOwnKeys(committed);
      const hasOverrides = hasAnyOwnKeys(overrides);
      if (!hasCommitted && !hasOverrides) {
        return;
      }
      if (hasCommitted) committed = {};
      if (hasOverrides) overrides = {};
      emitState();
      return;
    }
    let removedCommitted = false;
    for (const key in committed) {
      if (hasOwn(committed, key) && !pendingIds.has(Number(key))) {
        removedCommitted = true;
        break;
      }
    }
    let removedOverrides = false;
    for (const key in overrides) {
      if (hasOwn(overrides, key) && !pendingIds.has(Number(key))) {
        removedOverrides = true;
        break;
      }
    }
    if (!removedCommitted && !removedOverrides) {
      return;
    }
    if (removedCommitted) {
      const nextCommitted: Record<number, DateOverridePatch> = {};
      for (const id of pendingIds) {
        if (hasOwn(committed, id)) {
          nextCommitted[id] = committed[id];
        }
      }
      committed = nextCommitted;
    }
    if (removedOverrides) {
      const nextOverrides: Record<number, DateOverridePatch> = {};
      for (const id of pendingIds) {
        if (hasOwn(overrides, id)) {
          nextOverrides[id] = overrides[id];
        }
      }
      overrides = nextOverrides;
    }
    emitState();
  }

  function update(
    item: {
      id: number;
      title: string;
      read_at: string | null;
      source?: string;
    },
    nextReadAt: string | null,
    triggerElement: unknown = null,
    clearedViaButton = false,
  ): Promise<void> {
    const currentPatch = effectiveBookDatePatch(
      item.id,
      item.read_at,
      item.source,
      overrides,
    );
    if (!inFlightIds.has(item.id) && currentPatch.read_at === nextReadAt) {
      return Promise.resolve();
    }
    if (
      inFlightIds.has(item.id) &&
      currentPatch.read_at === nextReadAt &&
      (!queuedById.has(item.id) ||
        queuedById.get(item.id)?.readAt === nextReadAt)
    ) {
      return inFlightPromises.get(item.id) ?? Promise.resolve();
    }

    const resolvedDoc =
      options.doc !== undefined
        ? options.doc
        : typeof document !== "undefined"
          ? (document as unknown as FocusDocumentLike)
          : null;
    const hadFocus = Boolean(
      resolvedDoc &&
        triggerElement != null &&
        resolvedDoc.activeElement === triggerElement,
    );

    if (!hasOwn(committed, item.id)) {
      committed = {
        ...committed,
        [item.id]: {
          read_at: currentPatch.read_at,
          ...(item.source !== undefined ? { source: currentPatch.source } : {}),
        },
      };
    }

    const optimisticSource =
      nextReadAt === null && currentPatch.source === "manual"
        ? "manual_history"
        : currentPatch.source;
    const optimisticPatch: DateOverridePatch = {
      read_at: nextReadAt,
      ...(optimisticSource ? { source: optimisticSource } : {}),
    };

    overrides = { ...overrides, [item.id]: optimisticPatch };
    if (!pendingIds.has(item.id)) {
      pendingIds = new Set([...pendingIds, item.id]);
    }
    emitState();
    options.onItemDateChange?.(item.id, optimisticPatch);

    if (hadFocus && clearedViaButton && resolvedDoc) {
      const flush = options.afterDomUpdate ?? (() => Promise.resolve());
      void flush().then(() => {
        const active = resolvedDoc.activeElement as
          | FocusableElementLike
          | null
          | undefined;
        const lostFocus =
          !active ||
          (resolvedDoc.body !== undefined && active === resolvedDoc.body) ||
          active.isConnected === false;
        if (lostFocus) {
          resolvedDoc.querySelector(`#read-date-${item.id}`)?.focus();
        }
      });
    }

    if (inFlightIds.has(item.id)) {
      queuedById.set(item.id, { title: item.title, readAt: nextReadAt });
      return inFlightPromises.get(item.id) ?? Promise.resolve();
    }

    inFlightIds.add(item.id);
    const runPromise = (async () => {
      let targetTitle = item.title;
      let targetReadAt: string | null = nextReadAt;
      let mutatedOnServerInRun = false;
      let lastCommittedPatch: ReadingHistoryCommittedPatch | undefined = undefined;

      try {
        while (true) {
          try {
            const saved = await options.saveDate(item.id, targetReadAt);
            if (saved.committedPatch !== undefined) {
              lastCommittedPatch = saved.committedPatch;
            }
            const committedPatch: DateOverridePatch = {
              read_at: saved.read_at,
              ...(saved.source !== undefined
                ? { source: saved.source }
                : committed[item.id]?.source !== undefined
                  ? { source: committed[item.id].source }
                  : {}),
            };
            committed = { ...committed, [item.id]: committedPatch };
            mutatedOnServerInRun = true;

            const queued = queuedById.get(item.id);
            if (queued !== undefined) {
              queuedById.delete(item.id);
              if (queued.readAt === committedPatch.read_at) {
                overrides = { ...overrides, [item.id]: committedPatch };
                emitState();
                options.onItemDateChange?.(item.id, committedPatch);
                options.onCommittedSuccess?.({
                  id: item.id,
                  title: queued.title,
                  read_at: committedPatch.read_at,
                  source: committedPatch.source,
                  ...(lastCommittedPatch !== undefined
                    ? { committedPatch: lastCommittedPatch }
                    : {}),
                });
                break;
              }
              targetTitle = queued.title;
              targetReadAt = queued.readAt;
              continue;
            }

            overrides = { ...overrides, [item.id]: committedPatch };
            emitState();
            options.onItemDateChange?.(item.id, committedPatch);
            options.onCommittedSuccess?.({
              id: item.id,
              title: targetTitle,
              read_at: committedPatch.read_at,
              source: committedPatch.source,
              ...(lastCommittedPatch !== undefined
                ? { committedPatch: lastCommittedPatch }
                : {}),
            });
            break;
          } catch (error) {
            const queued = queuedById.get(item.id);
            if (queued !== undefined) {
              queuedById.delete(item.id);
              targetTitle = queued.title;
              targetReadAt = queued.readAt;
              continue;
            }

            const revertedPatch: DateOverridePatch = hasOwn(committed, item.id)
              ? committed[item.id]
              : {
                  read_at: item.read_at,
                  ...(item.source !== undefined ? { source: item.source } : {}),
                };
            overrides = { ...overrides, [item.id]: revertedPatch };
            emitState();
            options.onItemDateChange?.(item.id, revertedPatch);
            options.onRollbackError?.({
              id: item.id,
              title: targetTitle,
              revertedPatch,
              serverMutatedBeforeFailure: mutatedOnServerInRun,
              ...(lastCommittedPatch !== undefined
                ? { committedPatch: lastCommittedPatch }
                : {}),
              error,
            });
            break;
          }
        }
      } finally {
        inFlightIds.delete(item.id);
        inFlightPromises.delete(item.id);
        if (pendingIds.has(item.id)) {
          const nextPending = new Set(pendingIds);
          nextPending.delete(item.id);
          pendingIds = nextPending;
        }
        emitState();
      }
    })();

    inFlightPromises.set(item.id, runPromise);
    return runPromise;
  }

  function clearSettledOverride(id: number): void {
    if (pendingIds.has(id)) return;
    let changed = false;
    if (hasOwn(overrides, id)) {
      const nextOverrides = { ...overrides };
      delete nextOverrides[id];
      overrides = nextOverrides;
      changed = true;
    }
    if (hasOwn(committed, id)) {
      const nextCommitted = { ...committed };
      delete nextCommitted[id];
      committed = nextCommitted;
      changed = true;
    }
    if (changed) {
      emitState();
    }
  }

  return {
    getState,
    reconcileServerHistory,
    clearSettledOverride,
    update,
  };
}
