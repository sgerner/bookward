import {
  effectiveBookRating,
  type FocusDocumentLike,
  type FocusableElementLike,
  type ParsedValue,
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
  loadedHistory: ReadonlyArray<{
    id: number;
    title: string;
    author: string;
    additional_authors?: string;
    isbn?: string | null;
    rating: number | null;
    read_at: string | null;
    source: string;
    created_at: string;
  }>,
  dateOverrides: Record<number, DateOverridePatch>,
  ratingOverrides: Record<number, number | null>,
  limit = 12,
): T[] {
  const hasDateOverrides = Object.keys(dateOverrides).length > 0;
  if (!hasDateOverrides && loadedHistory.length === 0) {
    return serverHistory.slice(0, limit).map((item) => {
      const rating = effectiveBookRating(item.id, item.rating, ratingOverrides);
      return rating === item.rating ? item : { ...item, rating };
    });
  }

  const loadedById = new Map(loadedHistory.map((entry) => [entry.id, entry]));
  const mergedById = new Map<number, T>();
  for (const item of serverHistory) {
    const loaded = loadedById.get(item.id);
    if (!loaded) {
      mergedById.set(item.id, item);
      continue;
    }
    mergedById.set(item.id, {
      ...item,
      ...(loaded.additional_authors !== undefined
        ? {
            additional_authors:
              loaded.additional_authors || item.additional_authors || "",
          }
        : {}),
      ...(loaded.isbn !== undefined
        ? { isbn: loaded.isbn ?? item.isbn ?? null }
        : {}),
      rating: loaded.rating,
      read_at: loaded.read_at,
      ...("source" in item || loaded.source !== undefined
        ? { source: loaded.source }
        : {}),
      created_at: loaded.created_at || item.created_at,
    } as T);
  }
  for (const entry of loadedHistory) {
    if (!mergedById.has(entry.id)) {
      mergedById.set(entry.id, {
        id: entry.id,
        title: entry.title,
        author: entry.author,
        ...(entry.additional_authors !== undefined
          ? { additional_authors: entry.additional_authors }
          : {}),
        ...(entry.isbn !== undefined ? { isbn: entry.isbn } : {}),
        rating: entry.rating,
        read_at: entry.read_at,
        source: entry.source,
        created_at: entry.created_at,
      } as T);
    }
  }

  const resolved = [...mergedById.values()].map((item) => {
    const rating = effectiveBookRating(item.id, item.rating, ratingOverrides);
    const datePatch = effectiveBookDatePatch(
      item.id,
      item.read_at,
      item.source,
      dateOverrides,
    );
    const sameRating = rating === item.rating;
    const sameReadAt = datePatch.read_at === (item.read_at ?? null);
    const sameSource =
      item.source === undefined || datePatch.source === item.source;
    if (sameRating && sameReadAt && sameSource) {
      return item;
    }
    return {
      ...item,
      rating,
      read_at: datePatch.read_at,
      ...(item.source !== undefined ? { source: datePatch.source } : {}),
    };
  });

  return resolved.sort(compareRecentReadsOrder).slice(0, limit);
}

export type DateSaveResult = {
  read_at: string | null;
  source?: string;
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
  }) => void;
  onRollbackError?: (result: {
    id: number;
    title: string;
    revertedPatch: DateOverridePatch;
    serverMutatedBeforeFailure: boolean;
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
      committed = {};
      overrides = {};
      emitState();
      return;
    }
    const nextCommitted: Record<number, DateOverridePatch> = {};
    const nextOverrides: Record<number, DateOverridePatch> = {};
    for (const id of pendingIds) {
      if (hasOwn(committed, id)) {
        nextCommitted[id] = committed[id];
      }
      if (hasOwn(overrides, id)) {
        nextOverrides[id] = overrides[id];
      }
    }
    committed = nextCommitted;
    overrides = nextOverrides;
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

      try {
        while (true) {
          try {
            const saved = await options.saveDate(item.id, targetReadAt);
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

  return {
    getState,
    reconcileServerHistory,
    update,
  };
}
