export const MAX_SHELF_LOCATION_LENGTH = 120;
export const MAX_ACQUISITION_SOURCE_LENGTH = 120;
export const MAX_PURCHASE_PRICE_LENGTH = 40;
export const MAX_RECOMMENDED_BY_LENGTH = 120;

export const ACQUIRED_AT_VALIDATION_MESSAGE =
  "acquired_at must be a valid YYYY, YYYY-MM, or YYYY-MM-DD date, or null.";

export type ShelfAcquisitionMetadata = {
  shelf_location: string | null;
  acquisition_source: string | null;
  acquired_at: string | null;
  purchase_price: string | null;
};

type ParseResult =
  | { ok: true; value: string | null }
  | { ok: false; message: string };

const ACQUIRED_AT_YEAR_RE = /^(\d{4})$/;
const ACQUIRED_AT_MONTH_RE = /^(\d{4})-(\d{2})$/;
const ACQUIRED_AT_DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function normalizeOptionalText(value: unknown, maxLength: number): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim();
  if (!cleaned) return null;
  return cleaned.length <= maxLength ? cleaned : cleaned.slice(0, maxLength);
}

function parseOptionalTextPayload(
  value: unknown,
  fieldName: string,
  maxLength: number,
): ParseResult {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: `${fieldName} must be a string or null.` };
  }
  const cleaned = value.trim();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > maxLength) {
    return {
      ok: false,
      message: `${fieldName} must be ${maxLength} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

function isValidCalendarDate(year: number, month: number, day: number): boolean {
  if (year < 1 || year > 9999 || month < 1 || month > 12 || day < 1 || day > 31) {
    return false;
  }
  const dt = new Date(Date.UTC(year, month - 1, day));
  return (
    dt.getUTCFullYear() === year &&
    dt.getUTCMonth() === month - 1 &&
    dt.getUTCDate() === day
  );
}

export function normalizeShelfLocation(value: unknown): string | null {
  return normalizeOptionalText(value, MAX_SHELF_LOCATION_LENGTH);
}

export function normalizeAcquisitionSource(value: unknown): string | null {
  return normalizeOptionalText(value, MAX_ACQUISITION_SOURCE_LENGTH);
}

function cleanSingleLine(value: string): string {
  return value.replace(/[\r\n]+/g, " ").replace(/\s+/g, " ").trim();
}

export function normalizePurchasePrice(value: unknown): string | null {
  return normalizeOptionalText(value, MAX_PURCHASE_PRICE_LENGTH);
}

export function normalizeRecommendedBy(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return null;
  return cleaned.length <= MAX_RECOMMENDED_BY_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_RECOMMENDED_BY_LENGTH);
}

export function normalizeAcquiredAt(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim();
  if (!cleaned) return null;
  const parsed = parseAcquiredAtPayload(cleaned);
  return parsed.ok ? parsed.value : null;
}

export function parseShelfLocationPayload(value: unknown): ParseResult {
  return parseOptionalTextPayload(
    value,
    "shelf_location",
    MAX_SHELF_LOCATION_LENGTH,
  );
}

export function parseAcquisitionSourcePayload(value: unknown): ParseResult {
  return parseOptionalTextPayload(
    value,
    "acquisition_source",
    MAX_ACQUISITION_SOURCE_LENGTH,
  );
}

export function parsePurchasePricePayload(value: unknown): ParseResult {
  return parseOptionalTextPayload(
    value,
    "purchase_price",
    MAX_PURCHASE_PRICE_LENGTH,
  );
}

export function parseRecommendedByPayload(value: unknown): ParseResult {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "recommended_by must be a string or null." };
  }
  const cleaned = cleanSingleLine(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_RECOMMENDED_BY_LENGTH) {
    return {
      ok: false,
      message: `recommended_by must be ${MAX_RECOMMENDED_BY_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export function parseAcquiredAtPayload(value: unknown): ParseResult {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: ACQUIRED_AT_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim();
  if (!cleaned) {
    return { ok: true, value: null };
  }

  const yearMatch = ACQUIRED_AT_YEAR_RE.exec(cleaned);
  if (yearMatch) {
    const year = Number.parseInt(yearMatch[1], 10);
    if (year >= 1 && year <= 9999) {
      return { ok: true, value: cleaned };
    }
    return { ok: false, message: ACQUIRED_AT_VALIDATION_MESSAGE };
  }

  const monthMatch = ACQUIRED_AT_MONTH_RE.exec(cleaned);
  if (monthMatch) {
    const year = Number.parseInt(monthMatch[1], 10);
    const month = Number.parseInt(monthMatch[2], 10);
    if (year >= 1 && year <= 9999 && month >= 1 && month <= 12) {
      return { ok: true, value: cleaned };
    }
    return { ok: false, message: ACQUIRED_AT_VALIDATION_MESSAGE };
  }

  const dayMatch = ACQUIRED_AT_DAY_RE.exec(cleaned);
  if (dayMatch) {
    const year = Number.parseInt(dayMatch[1], 10);
    const month = Number.parseInt(dayMatch[2], 10);
    const day = Number.parseInt(dayMatch[3], 10);
    if (isValidCalendarDate(year, month, day)) {
      return { ok: true, value: cleaned };
    }
    return { ok: false, message: ACQUIRED_AT_VALIDATION_MESSAGE };
  }

  return { ok: false, message: ACQUIRED_AT_VALIDATION_MESSAGE };
}

export function collectDistinctMetadataValues(
  values: Iterable<string | null | undefined>,
): string[] {
  const seen = new Map<string, string>();
  for (const raw of values) {
    if (typeof raw !== "string") continue;
    const cleaned = raw.trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.set(key, cleaned);
    }
  }
  return Array.from(seen.values()).sort((a, b) =>
    a.localeCompare(b, undefined, { sensitivity: "base" }),
  );
}

export function matchesMetadataFilter(
  value: string | null | undefined,
  filterValue: string,
): boolean {
  const needle = filterValue.trim().toLowerCase();
  if (!needle) return true;
  if (typeof value !== "string") return false;
  return value.trim().toLowerCase().includes(needle);
}
