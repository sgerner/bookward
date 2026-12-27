import {
  normalizeAcquiredAt,
  normalizeAcquisitionSource,
  normalizeDispositionStatus,
  normalizeReplacementValue,
  type DispositionStatus,
} from "./shelf-acquisition.js";
import type { BookCopy } from "./book-copies.js";
import { normalizeBookFormat, type BookFormat } from "./book-format.js";
import {
  isValidIsoDate,
  todayIsoDate,
  type BookLoan,
} from "./book-loans.js";

export const UNSPECIFIED_CURRENCY_KEY = "UNSPECIFIED";
export const DEFAULT_LIBRARY_SAVINGS_CURRENCY = "USD";
export const LIBRARY_SAVINGS_DEFAULTS_STORAGE_KEY =
  "bookward:library-savings-defaults";
export const MIN_LIBRARY_SAVINGS_VALUE = 0;
export const MAX_LIBRARY_SAVINGS_VALUE = 1000;

export type LibrarySavingsFormatValues = Record<BookFormat, number>;

export const DEFAULT_LIBRARY_SAVINGS_VALUES: Readonly<LibrarySavingsFormatValues> =
  {
    print: 18,
    ebook: 15,
    audiobook: 25,
  };

export type ParsedPurchasePrice =
  | { status: "empty" }
  | { status: "free"; amount: 0; currencyKey: string | null; raw: string }
  | { status: "parsed"; amount: number; currencyKey: string; raw: string }
  | { status: "unparsed"; raw: string };

export type SpendingSourceItem = {
  id?: number;
  title?: string;
  owned?: boolean | null;
  book_format?: BookFormat | string | null;
  active_loan?: BookLoan | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  disposition_status?: DispositionStatus | string | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  copies?: readonly BookCopy[] | null;
};

export type CurrencyTotal = {
  currencyKey: string;
  amount: number;
  formatted: string;
  pricedCount: number;
};

export type AcquisitionSourceCount = {
  key: string;
  name: string;
  count: number;
  percentage: number;
};

export type YearlySpendingBucket = {
  year: string;
  acquiredCount: number;
  pricedCount: number;
  freeCount: number;
  unparsedCount: number;
  totalsByCurrency: CurrencyTotal[];
};

export type BacklogValueSummary = {
  ownedUnreadCount: number;
  pricedCount: number;
  freeCount: number;
  unparsedCount: number;
  totalsByCurrency: CurrencyTotal[];
  shortlistLoaded: boolean;
  shortlistTotalCount: number;
  unloadedShortlist: boolean;
};

export type YearScopedSpendingSummary = {
  year: string;
  acquiredCount: number;
  pricedCount: number;
  freeCount: number;
  unparsedCount: number;
  totalsByCurrency: CurrencyTotal[];
  topSources: AcquisitionSourceCount[];
  hasData: boolean;
};

export type ReplacementValueSummary = {
  activeCopyCount: number;
  valuedCount: number;
  explicitCount: number;
  fallbackCount: number;
  freeCount: number;
  unparsedCount: number;
  totalsByCurrency: CurrencyTotal[];
};

export type DisposalProceedsSummary = {
  deaccessionedCount: number;
  proceedsCount: number;
  freeCount: number;
  unparsedCount: number;
  totalsByCurrency: CurrencyTotal[];
};

export type LibrarySavingsSummary = {
  borrowedCount: number;
  activeLoanCount: number;
  librarySourceCount: number;
  explicitValueCount: number;
  estimatedValueCount: number;
  byFormat: Record<BookFormat, number>;
  totalsByCurrency: CurrencyTotal[];
  defaultValues: LibrarySavingsFormatValues;
  defaultCurrencyKey: string;
};

export type ShelfUtilizationSummary = {
  finishedOwnedCount: number;
  unreadOwnedCount: number;
  totalActiveOwnedCount: number;
  utilizationPercentage: number | null;
  shortlistLoaded: boolean;
  unloadedShortlist: boolean;
};

export type UnreadShelfAgeSummary = {
  referenceDate: string;
  datedUnreadCount: number;
  undatedUnreadCount: number;
  medianAgeDays: number | null;
  oldestAgeDays: number | null;
  oldestTitle: string | null;
  oldestAcquiredAt: string | null;
  shortlistLoaded: boolean;
  unloadedShortlist: boolean;
};

export type CurrencyAverage = {
  currencyKey: string;
  totalAmount: number;
  averageAmount: number;
  formattedTotal: string;
  formattedAverage: string;
  pricedCount: number;
};

export type CostPerFinishedOwnedSummary = {
  finishedOwnedCount: number;
  pricedCount: number;
  freeCount: number;
  unparsedCount: number;
  averagesByCurrency: CurrencyAverage[];
};

export type BookSpendingAnalytics = {
  totalBooksConsidered: number;
  pricedCount: number;
  freeCount: number;
  unparsedCount: number;
  unparsedSamples: string[];
  totalsByCurrency: CurrencyTotal[];
  yearlySpend: YearlySpendingBucket[];
  undatedSpend: {
    acquiredCount: number;
    pricedCount: number;
    freeCount: number;
    unparsedCount: number;
    totalsByCurrency: CurrencyTotal[];
  };
  topSources: AcquisitionSourceCount[];
  backlog: BacklogValueSummary;
  replacementValue: ReplacementValueSummary;
  disposalProceeds: DisposalProceedsSummary;
  librarySavings: LibrarySavingsSummary;
  shelfUtilization: ShelfUtilizationSummary;
  unreadShelfAge: UnreadShelfAgeSummary;
  costPerFinishedOwned: CostPerFinishedOwnedSummary;
  hasData: boolean;
};

const ISO_CURRENCY_CODES = new Set<string>([
  "AED",
  "AFN",
  "ALL",
  "AMD",
  "ANG",
  "AOA",
  "ARS",
  "AUD",
  "AWG",
  "AZN",
  "BAM",
  "BBD",
  "BDT",
  "BGN",
  "BHD",
  "BIF",
  "BMD",
  "BND",
  "BOB",
  "BRL",
  "BSD",
  "BTN",
  "BWP",
  "BYN",
  "BZD",
  "CAD",
  "CDF",
  "CHF",
  "CLP",
  "CNY",
  "COP",
  "CRC",
  "CUP",
  "CVE",
  "CZK",
  "DJF",
  "DKK",
  "DOP",
  "DZD",
  "EGP",
  "ERN",
  "ETB",
  "EUR",
  "FJD",
  "FKP",
  "GBP",
  "GEL",
  "GHS",
  "GIP",
  "GMD",
  "GNF",
  "GTQ",
  "GYD",
  "HKD",
  "HNL",
  "HRK",
  "HTG",
  "HUF",
  "IDR",
  "ILS",
  "INR",
  "IQD",
  "IRR",
  "ISK",
  "JMD",
  "JOD",
  "JPY",
  "KES",
  "KGS",
  "KHR",
  "KMF",
  "KPW",
  "KRW",
  "KWD",
  "KYD",
  "KZT",
  "LAK",
  "LBP",
  "LKR",
  "LRD",
  "LSL",
  "LYD",
  "MAD",
  "MDL",
  "MGA",
  "MKD",
  "MMK",
  "MNT",
  "MOP",
  "MRU",
  "MUR",
  "MVR",
  "MWK",
  "MXN",
  "MYR",
  "MZN",
  "NAD",
  "NGN",
  "NIO",
  "NOK",
  "NPR",
  "NZD",
  "OMR",
  "PAB",
  "PEN",
  "PGK",
  "PHP",
  "PKR",
  "PLN",
  "PYG",
  "QAR",
  "RON",
  "RSD",
  "RUB",
  "RWF",
  "SAR",
  "SBD",
  "SCR",
  "SDG",
  "SEK",
  "SGD",
  "SHP",
  "SLE",
  "SLL",
  "SOS",
  "SRD",
  "SSP",
  "STN",
  "SYP",
  "SZL",
  "THB",
  "TJS",
  "TMT",
  "TND",
  "TOP",
  "TRY",
  "TTD",
  "TWD",
  "TZS",
  "UAH",
  "UGX",
  "USD",
  "UYU",
  "UZS",
  "VES",
  "VND",
  "VUV",
  "WST",
  "XAF",
  "XCD",
  "XOF",
  "XPF",
  "YER",
  "ZAR",
  "ZMW",
  "ZWL",
]);

// Ordered longest-first so multi-character symbols match before "$", "¥", etc.
const PREFIX_CURRENCY_SYMBOLS: ReadonlyArray<readonly [string, string]> = [
  ["US$", "USD"],
  ["CA$", "CAD"],
  ["AU$", "AUD"],
  ["NZ$", "NZD"],
  ["HK$", "HKD"],
  ["SG$", "SGD"],
  ["JP¥", "JPY"],
  ["CN¥", "CNY"],
  ["C$", "CAD"],
  ["A$", "AUD"],
  ["S$", "SGD"],
  ["$", "USD"],
  ["€", "EUR"],
  ["£", "GBP"],
  ["¥", "JPY"],
  ["₹", "INR"],
  ["₩", "KRW"],
];

const SUFFIX_CURRENCY_SYMBOLS: ReadonlyArray<readonly [string, string]> = [
  ["US$", "USD"],
  ["CA$", "CAD"],
  ["AU$", "AUD"],
  ["NZ$", "NZD"],
  ["HK$", "HKD"],
  ["$", "USD"],
  ["€", "EUR"],
  ["£", "GBP"],
  ["¥", "JPY"],
  ["₹", "INR"],
  ["₩", "KRW"],
];

const INTEGER_RE = /^\d+$/;
const US_DECIMAL_RE = /^\d+\.\d{1,2}$/;
const US_THOUSANDS_DECIMAL_RE = /^\d{1,3}(?:,\d{3})+\.\d{1,2}$/;
const US_THOUSANDS_INT_RE = /^\d{1,3}(?:,\d{3})+$/;
const EU_DECIMAL_RE = /^\d+,\d{1,2}$/;
const EU_THOUSANDS_DECIMAL_RE = /^\d{1,3}(?:\.\d{3})+,\d{1,2}$/;
const EU_THOUSANDS_INT_RE = /^\d{1,3}(?:\.\d{3})+$/;

function roundCurrencyAmount(value: number): number {
  return Math.round(value * 100) / 100;
}

function parseNonNegativeNumericToken(token: string): number | null {
  if (!token || token.length > 20) return null;

  let normalized: string | null = null;
  if (INTEGER_RE.test(token) || US_DECIMAL_RE.test(token)) {
    normalized = token;
  } else if (
    US_THOUSANDS_DECIMAL_RE.test(token) ||
    US_THOUSANDS_INT_RE.test(token)
  ) {
    normalized = token.replaceAll(",", "");
  } else if (EU_DECIMAL_RE.test(token)) {
    normalized = token.replace(",", ".");
  } else if (EU_THOUSANDS_DECIMAL_RE.test(token)) {
    normalized = token.replaceAll(".", "").replace(",", ".");
  } else if (EU_THOUSANDS_INT_RE.test(token)) {
    normalized = token.replaceAll(".", "");
  }

  if (normalized === null) return null;
  const parsed = Number(normalized);
  if (!Number.isFinite(parsed) || parsed < 0) return null;
  return roundCurrencyAmount(parsed);
}

function isAsciiLetter(code: number): boolean {
  return (code >= 65 && code <= 90) || (code >= 97 && code <= 122);
}

function extractLeadingIsoCode(
  input: string,
): { code: string; rest: string } | null {
  if (input.length < 4) return null;
  const c0 = input.charCodeAt(0);
  const c1 = input.charCodeAt(1);
  const c2 = input.charCodeAt(2);
  if (!isAsciiLetter(c0) || !isAsciiLetter(c1) || !isAsciiLetter(c2)) {
    return null;
  }
  const fourth = input.charAt(3);
  if (fourth !== " " && (fourth < "0" || fourth > "9")) {
    return null;
  }
  const code = input.slice(0, 3).toUpperCase();
  if (!ISO_CURRENCY_CODES.has(code)) return null;
  return { code, rest: input.slice(3).trim() };
}

function extractTrailingIsoCode(
  input: string,
): { code: string; rest: string } | null {
  if (input.length < 4) return null;
  const len = input.length;
  const c0 = input.charCodeAt(len - 3);
  const c1 = input.charCodeAt(len - 2);
  const c2 = input.charCodeAt(len - 1);
  if (!isAsciiLetter(c0) || !isAsciiLetter(c1) || !isAsciiLetter(c2)) {
    return null;
  }
  const before = input.charAt(len - 4);
  if (before !== " " && (before < "0" || before > "9")) {
    return null;
  }
  const code = input.slice(len - 3).toUpperCase();
  if (!ISO_CURRENCY_CODES.has(code)) return null;
  return { code, rest: input.slice(0, len - 3).trim() };
}

export function parsePurchasePrice(
  raw: string | null | undefined,
): ParsedPurchasePrice {
  if (typeof raw !== "string") return { status: "empty" };
  const cleaned = raw.trim();
  if (!cleaned) return { status: "empty" };
  if (cleaned.length > 64) return { status: "unparsed", raw: cleaned };

  if (cleaned.toLowerCase() === "free") {
    return { status: "free", amount: 0, currencyKey: null, raw: cleaned };
  }

  // Collapse internal whitespace linearly without regex backtracking.
  const compact = cleaned.split(/\s+/).join(" ");

  let currencyKey: string | null = null;
  let numericPart = compact;

  // 1. Check prefix currency symbols (case-insensitive for US$, CA$, etc.).
  const upperCompact = compact.toUpperCase();
  for (const [symbol, iso] of PREFIX_CURRENCY_SYMBOLS) {
    if (upperCompact.startsWith(symbol)) {
      currencyKey = iso;
      numericPart = compact.slice(symbol.length).trim();
      break;
    }
  }

  // 2. If no prefix symbol, check suffix currency symbols.
  if (currencyKey === null) {
    for (const [symbol, iso] of SUFFIX_CURRENCY_SYMBOLS) {
      if (upperCompact.endsWith(symbol)) {
        currencyKey = iso;
        numericPart = compact.slice(0, compact.length - symbol.length).trim();
        break;
      }
    }
  }

  // 3. If no symbol, check leading or trailing 3-letter ISO currency code.
  if (currencyKey === null) {
    const leading = extractLeadingIsoCode(compact);
    if (leading) {
      currencyKey = leading.code;
      numericPart = leading.rest;
    } else {
      const trailing = extractTrailingIsoCode(compact);
      if (trailing) {
        currencyKey = trailing.code;
        numericPart = trailing.rest;
      }
    }
  }

  const amount = parseNonNegativeNumericToken(numericPart);
  if (amount === null) {
    return { status: "unparsed", raw: cleaned };
  }

  if (amount === 0) {
    return { status: "free", amount: 0, currencyKey, raw: cleaned };
  }

  return {
    status: "parsed",
    amount,
    currencyKey: currencyKey ?? UNSPECIFIED_CURRENCY_KEY,
    raw: cleaned,
  };
}

export function formatCurrencyAmount(
  amount: number,
  currencyKey: string,
): string {
  const rounded = roundCurrencyAmount(amount);
  if (currencyKey === UNSPECIFIED_CURRENCY_KEY) {
    const formattedNumber = rounded.toLocaleString("en-US", {
      minimumFractionDigits: Number.isInteger(rounded) ? 0 : 2,
      maximumFractionDigits: 2,
    });
    return `${formattedNumber} (no currency)`;
  }

  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: currencyKey,
    }).format(rounded);
  } catch {
    const formattedNumber = rounded.toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    return `${currencyKey} ${formattedNumber}`;
  }
}

export function extractAcquiredYear(
  acquiredAt: string | null | undefined,
): string | null {
  const normalized = normalizeAcquiredAt(acquiredAt);
  if (!normalized) return null;
  return normalized.slice(0, 4);
}

const LIBRARY_SOURCE_PATTERNS: ReadonlyArray<RegExp> = [
  /\blibrary\b/i,
  /\blibby\b/i,
  /\bhoopla\b/i,
  /\boverdrive\b/i,
  /\bcloudlibrary\b/i,
  /\bborrowbox\b/i,
  /\bkanopy\b/i,
  /\bpalace\b/i,
  /\binterlibrary\b/i,
  /\bbibliotheca\b/i,
  /\baxis\s*360\b/i,
  /\bboundless\b/i,
];

export function isLibraryAcquisitionSource(
  source: string | null | undefined,
): boolean {
  const normalized = normalizeAcquisitionSource(source);
  if (!normalized) return false;
  return LIBRARY_SOURCE_PATTERNS.some((pattern) => pattern.test(normalized));
}

function normalizeSavingsFormatAmount(
  value: unknown,
  fallback: number,
): number {
  const numeric =
    typeof value === "number"
      ? value
      : typeof value === "string" && value.trim() !== ""
        ? Number(value.trim())
        : Number.NaN;
  if (!Number.isFinite(numeric) || numeric < MIN_LIBRARY_SAVINGS_VALUE) {
    return fallback;
  }
  const clamped = Math.min(
    MAX_LIBRARY_SAVINGS_VALUE,
    Math.max(MIN_LIBRARY_SAVINGS_VALUE, numeric),
  );
  return roundCurrencyAmount(clamped);
}

export function normalizeLibrarySavingsFormatValues(
  raw?: Partial<LibrarySavingsFormatValues> | null,
): LibrarySavingsFormatValues {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
  }
  return {
    print: normalizeSavingsFormatAmount(
      raw.print,
      DEFAULT_LIBRARY_SAVINGS_VALUES.print,
    ),
    ebook: normalizeSavingsFormatAmount(
      raw.ebook,
      DEFAULT_LIBRARY_SAVINGS_VALUES.ebook,
    ),
    audiobook: normalizeSavingsFormatAmount(
      raw.audiobook,
      DEFAULT_LIBRARY_SAVINGS_VALUES.audiobook,
    ),
  };
}

function getDefaultStorage(): Storage | null {
  try {
    if (typeof globalThis === "undefined" || !("localStorage" in globalThis)) {
      return null;
    }
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

function librarySavingsStorageKey(profileId: string | undefined): string {
  return profileId
    ? `${LIBRARY_SAVINGS_DEFAULTS_STORAGE_KEY}:${profileId}`
    : LIBRARY_SAVINGS_DEFAULTS_STORAGE_KEY;
}

export function loadLibrarySavingsDefaultValues(
  profileId?: string,
  storage?: Pick<Storage, "getItem"> | null,
): LibrarySavingsFormatValues {
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (!target) return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
    const raw = target.getItem(librarySavingsStorageKey(profileId));
    if (!raw) return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
    }
    return normalizeLibrarySavingsFormatValues(
      parsed as Partial<LibrarySavingsFormatValues>,
    );
  } catch {
    return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
  }
}

export function saveLibrarySavingsDefaultValues(
  values: Partial<LibrarySavingsFormatValues>,
  profileId?: string,
  storage?: Pick<Storage, "setItem"> | null,
): LibrarySavingsFormatValues {
  const normalized = normalizeLibrarySavingsFormatValues(values);
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (target) {
      target.setItem(
        librarySavingsStorageKey(profileId),
        JSON.stringify(normalized),
      );
    }
  } catch {
    // Ignore storage quota / private-browsing / SSR errors.
  }
  return normalized;
}

export function resetLibrarySavingsDefaultValues(
  profileId?: string,
  storage?: Pick<Storage, "removeItem"> | null,
): LibrarySavingsFormatValues {
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (target) {
      target.removeItem(librarySavingsStorageKey(profileId));
    }
  } catch {
    // Ignore storage errors.
  }
  return { ...DEFAULT_LIBRARY_SAVINGS_VALUES };
}

function isoDatePartsToUtcDay(year: number, month: number, day: number): number {
  return Math.floor(Date.UTC(year, month - 1, day) / 86_400_000);
}

/**
 * Normalizes a valid YYYY, YYYY-MM, or YYYY-MM-DD acquired_at value to a
 * deterministic UTC day number (start of year/month for partial dates).
 */
export function normalizeAcquiredAtToUtcDay(
  acquiredAt: string | null | undefined,
): number | null {
  const normalized = normalizeAcquiredAt(acquiredAt);
  if (!normalized) return null;
  if (normalized.length === 4) {
    const year = Number(normalized);
    return isoDatePartsToUtcDay(year, 1, 1);
  }
  if (normalized.length === 7) {
    const [year, month] = normalized.split("-").map(Number);
    return isoDatePartsToUtcDay(year, month, 1);
  }
  const [year, month, day] = normalized.split("-").map(Number);
  return isoDatePartsToUtcDay(year, month, day);
}

export function formatShelfAgeDays(days: number): string {
  const safeDays = Math.max(0, Math.round(days));
  if (safeDays === 1) return "1 day";
  if (safeDays < 60) return `${safeDays.toLocaleString("en-US")} days`;
  if (safeDays < 365) {
    const months = Math.max(2, Math.floor(safeDays / 30));
    return `${months.toLocaleString("en-US")} mos`;
  }
  const years = Math.floor(safeDays / 365);
  const remainingMonths = Math.floor((safeDays % 365) / 30);
  const yearLabel = years === 1 ? "1 yr" : `${years.toLocaleString("en-US")} yrs`;
  if (remainingMonths <= 0) return yearLabel;
  return `${yearLabel} ${remainingMonths} ${remainingMonths === 1 ? "mo" : "mos"}`;
}

function getActiveOwnedState(item: SpendingSourceItem): {
  isActiveOwned: boolean;
  primaryActiveCopy: BookCopy | null;
} {
  const hasCopies = Array.isArray(item.copies) && item.copies.length > 0;
  if (hasCopies) {
    const activeCopies = (item.copies ?? []).filter(
      (copy) => normalizeDispositionStatus(copy.disposition_status) === null,
    );
    if (activeCopies.length === 0) {
      return { isActiveOwned: false, primaryActiveCopy: null };
    }
    const primaryActiveCopy =
      activeCopies.find((copy) => copy.is_primary) ?? activeCopies[0] ?? null;
    return { isActiveOwned: true, primaryActiveCopy };
  }
  if (normalizeDispositionStatus(item.disposition_status) !== null) {
    return { isActiveOwned: false, primaryActiveCopy: null };
  }
  return {
    isActiveOwned: item.owned === true,
    primaryActiveCopy: null,
  };
}

type MutableCurrencyBucket = {
  amount: number;
  pricedCount: number;
};

function addCurrencyAmount(
  map: Map<string, MutableCurrencyBucket>,
  currencyKey: string,
  amount: number,
): void {
  const existing = map.get(currencyKey);
  if (existing) {
    existing.amount = roundCurrencyAmount(existing.amount + amount);
    existing.pricedCount += 1;
  } else {
    map.set(currencyKey, {
      amount: roundCurrencyAmount(amount),
      pricedCount: 1,
    });
  }
}

function finalizeCurrencyTotals(
  map: Map<string, MutableCurrencyBucket>,
): CurrencyTotal[] {
  return Array.from(map.entries())
    .map(([currencyKey, bucket]) => ({
      currencyKey,
      amount: bucket.amount,
      formatted: formatCurrencyAmount(bucket.amount, currencyKey),
      pricedCount: bucket.pricedCount,
    }))
    .sort((left, right) => {
      if (right.pricedCount !== left.pricedCount) {
        return right.pricedCount - left.pricedCount;
      }
      if (left.currencyKey === UNSPECIFIED_CURRENCY_KEY) return 1;
      if (right.currencyKey === UNSPECIFIED_CURRENCY_KEY) return -1;
      return left.currencyKey.localeCompare(right.currencyKey);
    });
}

function collectTopSources(
  items: Iterable<SpendingSourceItem>,
  limit = 6,
): AcquisitionSourceCount[] {
  const sourceMap = new Map<string, { name: string; count: number }>();
  let totalWithSource = 0;

  for (const item of items) {
    const normalized = normalizeAcquisitionSource(item.acquisition_source);
    if (!normalized) continue;
    totalWithSource += 1;
    const key = normalized.toLowerCase();
    const existing = sourceMap.get(key);
    if (existing) {
      existing.count += 1;
    } else {
      sourceMap.set(key, { name: normalized, count: 1 });
    }
  }

  return Array.from(sourceMap.entries())
    .map(([key, bucket]) => ({
      key,
      name: bucket.name,
      count: bucket.count,
      percentage:
        totalWithSource > 0 ? (bucket.count / totalWithSource) * 100 : 0,
    }))
    .sort((left, right) => {
      if (right.count !== left.count) return right.count - left.count;
      return left.name.localeCompare(right.name);
    })
    .slice(0, limit);
}

export function computeYearScopedSpending(
  items: readonly SpendingSourceItem[],
  year: string,
  options?: {
    finishedItemsInYear?: readonly SpendingSourceItem[];
    topSourceLimit?: number;
  },
): YearScopedSpendingSummary {
  const currencyMap = new Map<string, MutableCurrencyBucket>();
  let acquiredCount = 0;
  let pricedCount = 0;
  let freeCount = 0;
  let unparsedCount = 0;

  const sourcePool = new Set<SpendingSourceItem>();

  for (const item of items) {
    if (extractAcquiredYear(item.acquired_at) !== year) continue;
    acquiredCount += 1;
    sourcePool.add(item);

    const parsed = parsePurchasePrice(item.purchase_price);
    if (parsed.status === "parsed") {
      pricedCount += 1;
      addCurrencyAmount(currencyMap, parsed.currencyKey, parsed.amount);
    } else if (parsed.status === "free") {
      freeCount += 1;
    } else if (parsed.status === "unparsed") {
      unparsedCount += 1;
    }
  }

  if (options?.finishedItemsInYear) {
    for (const item of options.finishedItemsInYear) {
      sourcePool.add(item);
    }
  }

  const totalsByCurrency = finalizeCurrencyTotals(currencyMap);
  const topSources = collectTopSources(
    sourcePool,
    options?.topSourceLimit ?? 5,
  );
  const hasData =
    pricedCount > 0 ||
    freeCount > 0 ||
    unparsedCount > 0 ||
    topSources.length > 0;

  return {
    year,
    acquiredCount,
    pricedCount,
    freeCount,
    unparsedCount,
    totalsByCurrency,
    topSources,
    hasData,
  };
}

export function computeBookSpendingAnalytics(
  readItems: readonly SpendingSourceItem[],
  options?: {
    shortlistItems?: readonly SpendingSourceItem[];
    shortlistCount?: number;
    shortlistLoaded?: boolean;
    topSourceLimit?: number;
    borrowedLoans?: readonly BookLoan[];
    referenceDate?: string;
    defaultRetailValues?: Partial<LibrarySavingsFormatValues>;
  },
): BookSpendingAnalytics {
  const shortlistLoaded = options?.shortlistLoaded ?? true;
  const shortlistItems = shortlistLoaded ? (options?.shortlistItems ?? []) : [];
  const shortlistTotalCount =
    typeof options?.shortlistCount === "number"
      ? options.shortlistCount
      : shortlistItems.length;
  const unloadedShortlist = !shortlistLoaded && shortlistTotalCount > 0;
  const resolvedReferenceDate =
    options?.referenceDate && isValidIsoDate(options.referenceDate.trim())
      ? options.referenceDate.trim()
      : todayIsoDate();
  const referenceUtcDay =
    normalizeAcquiredAtToUtcDay(resolvedReferenceDate) ??
    normalizeAcquiredAtToUtcDay(todayIsoDate()) ??
    0;
  const defaultValues = normalizeLibrarySavingsFormatValues(
    options?.defaultRetailValues,
  );

  const allItems: SpendingSourceItem[] = [...readItems, ...shortlistItems];

  const overallCurrencyMap = new Map<string, MutableCurrencyBucket>();
  const yearlyBuckets = new Map<
    string,
    {
      acquiredCount: number;
      pricedCount: number;
      freeCount: number;
      unparsedCount: number;
      currencyMap: Map<string, MutableCurrencyBucket>;
    }
  >();
  const undatedCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let undatedAcquiredCount = 0;
  let undatedPricedCount = 0;
  let undatedFreeCount = 0;
  let undatedUnparsedCount = 0;

  let pricedCount = 0;
  let freeCount = 0;
  let unparsedCount = 0;
  const unparsedSamples: string[] = [];
  const seenUnparsed = new Set<string>();

  for (const item of allItems) {
    const acquiredYear = extractAcquiredYear(item.acquired_at);
    const parsed = parsePurchasePrice(item.purchase_price);

    if (parsed.status === "parsed") {
      pricedCount += 1;
      addCurrencyAmount(overallCurrencyMap, parsed.currencyKey, parsed.amount);
    } else if (parsed.status === "free") {
      freeCount += 1;
    } else if (parsed.status === "unparsed") {
      unparsedCount += 1;
      const sampleKey = parsed.raw.toLowerCase();
      if (!seenUnparsed.has(sampleKey) && unparsedSamples.length < 3) {
        seenUnparsed.add(sampleKey);
        unparsedSamples.push(parsed.raw);
      }
    }

    if (acquiredYear) {
      let bucket = yearlyBuckets.get(acquiredYear);
      if (!bucket) {
        bucket = {
          acquiredCount: 0,
          pricedCount: 0,
          freeCount: 0,
          unparsedCount: 0,
          currencyMap: new Map(),
        };
        yearlyBuckets.set(acquiredYear, bucket);
      }
      bucket.acquiredCount += 1;
      if (parsed.status === "parsed") {
        bucket.pricedCount += 1;
        addCurrencyAmount(bucket.currencyMap, parsed.currencyKey, parsed.amount);
      } else if (parsed.status === "free") {
        bucket.freeCount += 1;
      } else if (parsed.status === "unparsed") {
        bucket.unparsedCount += 1;
      }
    } else if (parsed.status !== "empty") {
      undatedAcquiredCount += 1;
      if (parsed.status === "parsed") {
        undatedPricedCount += 1;
        addCurrencyAmount(undatedCurrencyMap, parsed.currencyKey, parsed.amount);
      } else if (parsed.status === "free") {
        undatedFreeCount += 1;
      } else if (parsed.status === "unparsed") {
        undatedUnparsedCount += 1;
      }
    }
  }

  const yearlySpend: YearlySpendingBucket[] = Array.from(yearlyBuckets.entries())
    .map(([year, bucket]) => ({
      year,
      acquiredCount: bucket.acquiredCount,
      pricedCount: bucket.pricedCount,
      freeCount: bucket.freeCount,
      unparsedCount: bucket.unparsedCount,
      totalsByCurrency: finalizeCurrencyTotals(bucket.currencyMap),
    }))
    .sort((left, right) => right.year.localeCompare(left.year));

  const backlogCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let ownedUnreadCount = 0;
  let backlogPricedCount = 0;
  let backlogFreeCount = 0;
  let backlogUnparsedCount = 0;

  const unreadAgeEntries: Array<{
    ageDays: number;
    title: string;
    acquiredAt: string;
  }> = [];
  let undatedUnreadCount = 0;

  for (const item of shortlistItems) {
    const { isActiveOwned, primaryActiveCopy } = getActiveOwnedState(item);
    if (!isActiveOwned) continue;
    ownedUnreadCount += 1;
    const backlogPriceSource = primaryActiveCopy
      ? primaryActiveCopy.purchase_price
      : item.purchase_price;
    const parsed = parsePurchasePrice(backlogPriceSource);
    if (parsed.status === "parsed") {
      backlogPricedCount += 1;
      addCurrencyAmount(backlogCurrencyMap, parsed.currencyKey, parsed.amount);
    } else if (parsed.status === "free") {
      backlogFreeCount += 1;
    } else if (parsed.status === "unparsed") {
      backlogUnparsedCount += 1;
    }

    const acquiredRaw = primaryActiveCopy?.acquired_at ?? item.acquired_at;
    const normalizedAcquired = normalizeAcquiredAt(acquiredRaw);
    const acquiredUtcDay = normalizeAcquiredAtToUtcDay(normalizedAcquired);
    if (normalizedAcquired && acquiredUtcDay !== null) {
      const ageDays = Math.max(0, referenceUtcDay - acquiredUtcDay);
      unreadAgeEntries.push({
        ageDays,
        title: item.title?.trim() || "Untitled book",
        acquiredAt: normalizedAcquired,
      });
    } else {
      undatedUnreadCount += 1;
    }
  }

  let finishedOwnedCount = 0;
  const costPerFinishedCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let costPerFinishedPricedCount = 0;
  let costPerFinishedFreeCount = 0;
  let costPerFinishedUnparsedCount = 0;

  for (const item of readItems) {
    const { isActiveOwned, primaryActiveCopy } = getActiveOwnedState(item);
    if (!isActiveOwned) continue;
    finishedOwnedCount += 1;
    const priceSource = primaryActiveCopy?.purchase_price ?? item.purchase_price;
    const parsed = parsePurchasePrice(priceSource);
    if (parsed.status === "parsed") {
      costPerFinishedPricedCount += 1;
      addCurrencyAmount(
        costPerFinishedCurrencyMap,
        parsed.currencyKey,
        parsed.amount,
      );
    } else if (parsed.status === "free") {
      costPerFinishedFreeCount += 1;
    } else if (parsed.status === "unparsed") {
      costPerFinishedUnparsedCount += 1;
    }
  }

  const totalActiveOwnedCount = finishedOwnedCount + ownedUnreadCount;
  const utilizationPercentage =
    totalActiveOwnedCount > 0
      ? Math.round((finishedOwnedCount / totalActiveOwnedCount) * 1000) / 10
      : null;

  let medianAgeDays: number | null = null;
  let oldestAgeDays: number | null = null;
  let oldestTitle: string | null = null;
  let oldestAcquiredAt: string | null = null;
  if (unreadAgeEntries.length > 0) {
    const sortedAges = unreadAgeEntries
      .map((entry) => entry.ageDays)
      .sort((a, b) => a - b);
    const mid = Math.floor(sortedAges.length / 2);
    medianAgeDays =
      sortedAges.length % 2 === 1
        ? sortedAges[mid]
        : Math.round((sortedAges[mid - 1] + sortedAges[mid]) / 2);

    const sortedByOldest = [...unreadAgeEntries].sort((left, right) => {
      if (right.ageDays !== left.ageDays) return right.ageDays - left.ageDays;
      const dateCmp = left.acquiredAt.localeCompare(right.acquiredAt);
      if (dateCmp !== 0) return dateCmp;
      return left.title.localeCompare(right.title);
    });
    oldestAgeDays = sortedByOldest[0].ageDays;
    oldestTitle = sortedByOldest[0].title;
    oldestAcquiredAt = sortedByOldest[0].acquiredAt;
  }

  const costPerFinishedTotals = finalizeCurrencyTotals(
    costPerFinishedCurrencyMap,
  );
  const averagesByCurrency: CurrencyAverage[] = costPerFinishedTotals.map(
    (entry) => {
      const averageAmount = roundCurrencyAmount(
        entry.amount / entry.pricedCount,
      );
      return {
        currencyKey: entry.currencyKey,
        totalAmount: entry.amount,
        averageAmount,
        formattedTotal: entry.formatted,
        formattedAverage: formatCurrencyAmount(
          averageAmount,
          entry.currencyKey,
        ),
        pricedCount: entry.pricedCount,
      };
    },
  );

  // Library borrowing savings (active borrowed loans + library-sourced non-owned items)
  const librarySavingsCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let libraryBorrowedCount = 0;
  let libraryActiveLoanCount = 0;
  let librarySourceOnlyCount = 0;
  let libraryExplicitValueCount = 0;
  let libraryEstimatedValueCount = 0;
  const libraryByFormat: Record<BookFormat, number> = {
    print: 0,
    ebook: 0,
    audiobook: 0,
  };

  const countedLoanIds = new Set<number>();
  const countedReadIds = new Set<number>();
  const countedCandidateIds = new Set<number>();
  const readById = new Map<number, SpendingSourceItem>();
  const shortlistById = new Map<number, SpendingSourceItem>();

  for (const item of readItems) {
    if (typeof item.id === "number" && Number.isFinite(item.id)) {
      readById.set(item.id, item);
    }
  }
  for (const item of shortlistItems) {
    if (typeof item.id === "number" && Number.isFinite(item.id)) {
      shortlistById.set(item.id, item);
    }
  }

  const recordLibraryBorrow = (
    item: SpendingSourceItem | null,
    viaLoan: boolean,
  ): void => {
    libraryBorrowedCount += 1;
    if (viaLoan) {
      libraryActiveLoanCount += 1;
    } else {
      librarySourceOnlyCount += 1;
    }
    const format: BookFormat = normalizeBookFormat(item?.book_format) ?? "print";
    libraryByFormat[format] += 1;

    const parsedReplacement = parsePurchasePrice(item?.replacement_value);
    if (parsedReplacement.status === "parsed") {
      libraryExplicitValueCount += 1;
      addCurrencyAmount(
        librarySavingsCurrencyMap,
        parsedReplacement.currencyKey,
        parsedReplacement.amount,
      );
      return;
    }

    libraryEstimatedValueCount += 1;
    const fallbackAmount = defaultValues[format];
    if (fallbackAmount > 0) {
      addCurrencyAmount(
        librarySavingsCurrencyMap,
        DEFAULT_LIBRARY_SAVINGS_CURRENCY,
        fallbackAmount,
      );
    }
  };

  const evaluateLibraryItem = (
    item: SpendingSourceItem,
    isReadItem: boolean,
  ): void => {
    const loan = item.active_loan;
    const hasBorrowedLoan = Boolean(loan && loan.direction === "borrowed");
    const hasCopies = Array.isArray(item.copies) && item.copies.length > 0;
    const isNonOwned = item.owned !== true && !hasCopies;
    const hasLibrarySource =
      isNonOwned && isLibraryAcquisitionSource(item.acquisition_source);

    if (!hasBorrowedLoan && !hasLibrarySource) return;

    if (hasBorrowedLoan && loan) {
      if (typeof loan.id === "number" && loan.id > 0) {
        if (countedLoanIds.has(loan.id)) return;
        countedLoanIds.add(loan.id);
      }
      if (typeof loan.read_id === "number") {
        countedReadIds.add(loan.read_id);
      }
      if (typeof loan.candidate_id === "number") {
        countedCandidateIds.add(loan.candidate_id);
      }
    }
    if (typeof item.id === "number" && Number.isFinite(item.id)) {
      if (isReadItem) {
        countedReadIds.add(item.id);
      } else {
        countedCandidateIds.add(item.id);
      }
    }

    recordLibraryBorrow(item, hasBorrowedLoan);
  };

  for (const item of readItems) {
    evaluateLibraryItem(item, true);
  }
  for (const item of shortlistItems) {
    evaluateLibraryItem(item, false);
  }

  for (const loan of options?.borrowedLoans ?? []) {
    if (!loan || loan.direction !== "borrowed") continue;
    if (typeof loan.id === "number" && loan.id > 0 && countedLoanIds.has(loan.id)) {
      continue;
    }
    if (typeof loan.read_id === "number" && countedReadIds.has(loan.read_id)) {
      continue;
    }
    if (
      typeof loan.candidate_id === "number" &&
      countedCandidateIds.has(loan.candidate_id)
    ) {
      continue;
    }
    if (typeof loan.id === "number" && loan.id > 0) {
      countedLoanIds.add(loan.id);
    }
    if (typeof loan.read_id === "number") {
      countedReadIds.add(loan.read_id);
    }
    if (typeof loan.candidate_id === "number") {
      countedCandidateIds.add(loan.candidate_id);
    }
    const matchedItem =
      (typeof loan.read_id === "number" ? readById.get(loan.read_id) : undefined) ??
      (typeof loan.candidate_id === "number"
        ? shortlistById.get(loan.candidate_id)
        : undefined) ??
      null;
    recordLibraryBorrow(matchedItem, true);
  }

  const librarySavingsTotalsByCurrency = finalizeCurrencyTotals(
    librarySavingsCurrencyMap,
  );

  const replacementCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let activeCopyCount = 0;
  let replacementValuedCount = 0;
  let replacementExplicitCount = 0;
  let replacementFallbackCount = 0;
  let replacementFreeCount = 0;
  let replacementUnparsedCount = 0;

  const disposalCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let disposalDeaccessionedCount = 0;
  let disposalProceedsCount = 0;
  let disposalFreeCount = 0;
  let disposalUnparsedCount = 0;

  const recordActiveCopyValuation = (
    replacementRaw: string | null | undefined,
    purchaseRaw: string | null | undefined,
  ): void => {
    activeCopyCount += 1;
    const parsedReplacement = parsePurchasePrice(replacementRaw);
    if (parsedReplacement.status === "parsed") {
      replacementValuedCount += 1;
      replacementExplicitCount += 1;
      addCurrencyAmount(
        replacementCurrencyMap,
        parsedReplacement.currencyKey,
        parsedReplacement.amount,
      );
      return;
    }
    if (parsedReplacement.status === "free") {
      replacementFreeCount += 1;
      return;
    }
    if (parsedReplacement.status === "unparsed") {
      replacementUnparsedCount += 1;
      return;
    }
    const parsedFallback = parsePurchasePrice(purchaseRaw);
    if (parsedFallback.status === "parsed") {
      replacementValuedCount += 1;
      replacementFallbackCount += 1;
      addCurrencyAmount(
        replacementCurrencyMap,
        parsedFallback.currencyKey,
        parsedFallback.amount,
      );
    } else if (parsedFallback.status === "free") {
      replacementFreeCount += 1;
    } else if (parsedFallback.status === "unparsed") {
      replacementUnparsedCount += 1;
    }
  };

  const recordDeaccessionedCopy = (
    proceedsRaw: string | null | undefined,
  ): void => {
    disposalDeaccessionedCount += 1;
    const parsedProceeds = parsePurchasePrice(proceedsRaw);
    if (parsedProceeds.status === "parsed") {
      disposalProceedsCount += 1;
      addCurrencyAmount(
        disposalCurrencyMap,
        parsedProceeds.currencyKey,
        parsedProceeds.amount,
      );
    } else if (parsedProceeds.status === "free") {
      disposalFreeCount += 1;
    } else if (parsedProceeds.status === "unparsed") {
      disposalUnparsedCount += 1;
    }
  };

  for (const item of allItems) {
    if (Array.isArray(item.copies) && item.copies.length > 0) {
      for (const copy of item.copies) {
        if (normalizeDispositionStatus(copy.disposition_status) !== null) {
          recordDeaccessionedCopy(copy.disposal_proceeds);
        } else {
          recordActiveCopyValuation(copy.replacement_value, copy.purchase_price);
        }
      }
      continue;
    }
    if (normalizeDispositionStatus(item.disposition_status) !== null) {
      recordDeaccessionedCopy(item.disposal_proceeds);
      continue;
    }
    if (
      item.owned === true ||
      normalizeReplacementValue(item.replacement_value) !== null
    ) {
      recordActiveCopyValuation(item.replacement_value, item.purchase_price);
    }
  }

  const topSources = collectTopSources(allItems, options?.topSourceLimit ?? 6);
  const totalsByCurrency = finalizeCurrencyTotals(overallCurrencyMap);
  const backlogTotalsByCurrency = finalizeCurrencyTotals(backlogCurrencyMap);
  const replacementTotalsByCurrency = finalizeCurrencyTotals(
    replacementCurrencyMap,
  );
  const disposalTotalsByCurrency = finalizeCurrencyTotals(disposalCurrencyMap);

  const hasData =
    pricedCount > 0 ||
    freeCount > 0 ||
    unparsedCount > 0 ||
    yearlySpend.length > 0 ||
    topSources.length > 0 ||
    ownedUnreadCount > 0 ||
    replacementValuedCount > 0 ||
    disposalDeaccessionedCount > 0 ||
    libraryBorrowedCount > 0 ||
    totalActiveOwnedCount > 0;

  return {
    totalBooksConsidered: allItems.length,
    pricedCount,
    freeCount,
    unparsedCount,
    unparsedSamples,
    totalsByCurrency,
    yearlySpend,
    undatedSpend: {
      acquiredCount: undatedAcquiredCount,
      pricedCount: undatedPricedCount,
      freeCount: undatedFreeCount,
      unparsedCount: undatedUnparsedCount,
      totalsByCurrency: finalizeCurrencyTotals(undatedCurrencyMap),
    },
    topSources,
    backlog: {
      ownedUnreadCount,
      pricedCount: backlogPricedCount,
      freeCount: backlogFreeCount,
      unparsedCount: backlogUnparsedCount,
      totalsByCurrency: backlogTotalsByCurrency,
      shortlistLoaded,
      shortlistTotalCount,
      unloadedShortlist,
    },
    replacementValue: {
      activeCopyCount,
      valuedCount: replacementValuedCount,
      explicitCount: replacementExplicitCount,
      fallbackCount: replacementFallbackCount,
      freeCount: replacementFreeCount,
      unparsedCount: replacementUnparsedCount,
      totalsByCurrency: replacementTotalsByCurrency,
    },
    disposalProceeds: {
      deaccessionedCount: disposalDeaccessionedCount,
      proceedsCount: disposalProceedsCount,
      freeCount: disposalFreeCount,
      unparsedCount: disposalUnparsedCount,
      totalsByCurrency: disposalTotalsByCurrency,
    },
    librarySavings: {
      borrowedCount: libraryBorrowedCount,
      activeLoanCount: libraryActiveLoanCount,
      librarySourceCount: librarySourceOnlyCount,
      explicitValueCount: libraryExplicitValueCount,
      estimatedValueCount: libraryEstimatedValueCount,
      byFormat: libraryByFormat,
      totalsByCurrency: librarySavingsTotalsByCurrency,
      defaultValues,
      defaultCurrencyKey: DEFAULT_LIBRARY_SAVINGS_CURRENCY,
    },
    shelfUtilization: {
      finishedOwnedCount,
      unreadOwnedCount: ownedUnreadCount,
      totalActiveOwnedCount,
      utilizationPercentage,
      shortlistLoaded,
      unloadedShortlist,
    },
    unreadShelfAge: {
      referenceDate: resolvedReferenceDate,
      datedUnreadCount: unreadAgeEntries.length,
      undatedUnreadCount,
      medianAgeDays,
      oldestAgeDays,
      oldestTitle,
      oldestAcquiredAt,
      shortlistLoaded,
      unloadedShortlist,
    },
    costPerFinishedOwned: {
      finishedOwnedCount,
      pricedCount: costPerFinishedPricedCount,
      freeCount: costPerFinishedFreeCount,
      unparsedCount: costPerFinishedUnparsedCount,
      averagesByCurrency,
    },
    hasData,
  };
}
