import { isCopyDeaccessioned, type BookCopy } from "./book-copies.js";
import {
  formatBookFormatLabel,
  normalizeBookFormat,
  type BookFormat,
} from "./book-format.js";
import {
  formatCurrencyAmount,
  parsePurchasePrice,
  UNSPECIFIED_CURRENCY_KEY,
  type CurrencyTotal,
  type SpendingSourceItem,
} from "./book-spending.js";
import {
  normalizeCallNumber,
  normalizeDdc,
  normalizeLcc,
} from "./call-numbers.js";
import {
  COPY_CONDITION_LABELS,
  normalizeCopyCondition,
  normalizeLastVerifiedAt,
  normalizeReplacementValue,
  normalizeShelfLocation,
  type CopyCondition,
} from "./shelf-acquisition.js";

export const UNASSIGNED_SHELF_KEY = "__unassigned__";
export const UNASSIGNED_SHELF_LABEL = "Unassigned";

export const COPY_LABEL_STYLE_VALUES = ["spine", "ex-libris"] as const;
export type CopyLabelStyle = (typeof COPY_LABEL_STYLE_VALUES)[number];

export const COPY_LABEL_COLUMN_OPTIONS = [2, 3, 4] as const;
export type CopyLabelColumns = (typeof COPY_LABEL_COLUMN_OPTIONS)[number];
export const DEFAULT_COPY_LABEL_COLUMNS: CopyLabelColumns = 3;
export const DEFAULT_COPY_LABEL_START_POSITION = 1;
export const MAX_COPY_LABEL_START_POSITION = 100;

export type PrintableCopySourceItem = SpendingSourceItem & {
  author?: string | null;
  isbn?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  shelf_location?: string | null;
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  copy_condition?: CopyCondition | string | null;
  last_verified_at?: string | null;
};

export type CopyValueSource =
  | "explicit"
  | "purchase_fallback"
  | "free"
  | "unparsed"
  | "unvalued";

export type PrintableCopyRecord = {
  key: string;
  source: "read" | "shortlist";
  copyId: number | null;
  title: string;
  author: string;
  isbn: string;
  bookFormat: BookFormat | null;
  bookFormatLabel: string;
  condition: CopyCondition | null;
  conditionLabel: string;
  shelfLocation: string | null;
  callNumber: string | null;
  ddc: string | null;
  lcc: string | null;
  displayCallNumber: string;
  lastVerifiedAt: string | null;
  valueSource: CopyValueSource;
  valueAmount: number | null;
  valueCurrencyKey: string | null;
  formattedValue: string;
};

export type ValuationShelfGroup = {
  key: string;
  label: string;
  isUnassigned: boolean;
  copies: PrintableCopyRecord[];
  totalsByCurrency: CurrencyTotal[];
  valuedCount: number;
};

export type ValuationSchedule = {
  groups: ValuationShelfGroup[];
  totalsByCurrency: CurrencyTotal[];
  totalCopies: number;
  valuedCount: number;
  explicitCount: number;
  fallbackCount: number;
  freeCount: number;
  unparsedCount: number;
  unvaluedCount: number;
};

export type SpineLabelContent = {
  primaryCode: string;
  secondaryCode: string;
  title: string;
  author: string;
};

export type CopyLabelCell =
  | {
      kind: "blank";
      key: string;
      position: number;
    }
  | {
      kind: "label";
      key: string;
      position: number;
      copy: PrintableCopyRecord;
      spine: SpineLabelContent;
    };

type MutableCurrencyBucket = {
  amount: number;
  pricedCount: number;
};

const NATURAL_COLLATOR = new Intl.Collator("en-US", {
  numeric: true,
  sensitivity: "base",
});

function roundCurrencyAmount(value: number): number {
  return Math.round((value + Number.EPSILON) * 100) / 100;
}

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

function firstNonEmptyString(
  values: ReadonlyArray<string | null | undefined>,
): string {
  for (const value of values) {
    if (typeof value === "string") {
      const trimmed = value.trim();
      if (trimmed) return trimmed;
    }
  }
  return "";
}

function resolveCopyValuation(
  replacementRaw: string | null | undefined,
  purchaseRaw: string | null | undefined,
): {
  valueSource: CopyValueSource;
  valueAmount: number | null;
  valueCurrencyKey: string | null;
  formattedValue: string;
} {
  const parsedReplacement = parsePurchasePrice(replacementRaw);
  if (parsedReplacement.status === "parsed") {
    return {
      valueSource: "explicit",
      valueAmount: parsedReplacement.amount,
      valueCurrencyKey: parsedReplacement.currencyKey,
      formattedValue: formatCurrencyAmount(
        parsedReplacement.amount,
        parsedReplacement.currencyKey,
      ),
    };
  }
  if (parsedReplacement.status === "free") {
    return {
      valueSource: "free",
      valueAmount: 0,
      valueCurrencyKey: null,
      formattedValue: "Free",
    };
  }
  if (parsedReplacement.status === "unparsed") {
    return {
      valueSource: "unparsed",
      valueAmount: null,
      valueCurrencyKey: null,
      formattedValue: parsedReplacement.raw,
    };
  }

  const parsedFallback = parsePurchasePrice(purchaseRaw);
  if (parsedFallback.status === "parsed") {
    return {
      valueSource: "purchase_fallback",
      valueAmount: parsedFallback.amount,
      valueCurrencyKey: parsedFallback.currencyKey,
      formattedValue: formatCurrencyAmount(
        parsedFallback.amount,
        parsedFallback.currencyKey,
      ),
    };
  }
  if (parsedFallback.status === "free") {
    return {
      valueSource: "free",
      valueAmount: 0,
      valueCurrencyKey: null,
      formattedValue: "Free",
    };
  }
  if (parsedFallback.status === "unparsed") {
    return {
      valueSource: "unparsed",
      valueAmount: null,
      valueCurrencyKey: null,
      formattedValue: parsedFallback.raw,
    };
  }

  return {
    valueSource: "unvalued",
    valueAmount: null,
    valueCurrencyKey: null,
    formattedValue: "—",
  };
}

function buildCopyRecord(
  source: "read" | "shortlist",
  item: PrintableCopySourceItem,
  itemIndex: number,
  copy: BookCopy | null,
  copyIndex: number,
): PrintableCopyRecord {
  const title = firstNonEmptyString([item.title]) || "Untitled";
  const author = firstNonEmptyString([item.author]);
  const isbn = firstNonEmptyString([
    copy?.isbn,
    item.isbn13,
    item.isbn10,
    item.isbn,
  ]);
  const bookFormat = normalizeBookFormat(copy?.book_format ?? item.book_format);
  const bookFormatLabel = formatBookFormatLabel(bookFormat);
  const condition = normalizeCopyCondition(
    copy?.copy_condition ?? item.copy_condition,
  );
  const conditionLabel = condition ? COPY_CONDITION_LABELS[condition] : "";
  const shelfLocation = normalizeShelfLocation(
    copy ? copy.shelf_location : item.shelf_location,
  );
  const callNumber = normalizeCallNumber(
    copy ? copy.call_number : item.call_number,
  );
  const ddc = normalizeDdc(
    (copy ? copy.ddc : item.ddc) ?? item.work_ddc ?? null,
  );
  const lcc = normalizeLcc(
    (copy ? copy.lcc : item.lcc) ?? item.work_lcc ?? null,
  );
  const displayCallNumber = callNumber ?? ddc ?? lcc ?? "";
  const lastVerifiedAt = normalizeLastVerifiedAt(
    copy ? copy.last_verified_at : item.last_verified_at,
  );
  const valuation = resolveCopyValuation(
    copy ? copy.replacement_value : item.replacement_value,
    copy ? copy.purchase_price : item.purchase_price,
  );
  const itemKey = item.id ?? `idx-${itemIndex}`;
  const key = copy
    ? `${source}-${itemKey}-copy-${copy.id ?? copyIndex}`
    : `${source}-${itemKey}-item`;

  return {
    key,
    source,
    copyId: copy ? copy.id : null,
    title,
    author,
    isbn,
    bookFormat,
    bookFormatLabel,
    condition,
    conditionLabel,
    shelfLocation,
    callNumber,
    ddc,
    lcc,
    displayCallNumber,
    lastVerifiedAt,
    ...valuation,
  };
}

export function collectActiveOwnedCopies(
  readItems: readonly PrintableCopySourceItem[],
  shortlistBooks: readonly PrintableCopySourceItem[] = [],
): PrintableCopyRecord[] {
  const records: PrintableCopyRecord[] = [];
  const sources: ReadonlyArray<
    readonly ["read" | "shortlist", readonly PrintableCopySourceItem[]]
  > = [
    ["read", readItems],
    ["shortlist", shortlistBooks],
  ];

  for (const [source, items] of sources) {
    for (let itemIndex = 0; itemIndex < items.length; itemIndex += 1) {
      const item = items[itemIndex];
      if (Array.isArray(item.copies) && item.copies.length > 0) {
        for (let copyIndex = 0; copyIndex < item.copies.length; copyIndex += 1) {
          const copy = item.copies[copyIndex];
          if (isCopyDeaccessioned(copy)) continue;
          records.push(buildCopyRecord(source, item, itemIndex, copy, copyIndex));
        }
        continue;
      }
      if (isCopyDeaccessioned(item)) continue;
      if (
        item.owned === true ||
        normalizeReplacementValue(item.replacement_value) !== null
      ) {
        records.push(buildCopyRecord(source, item, itemIndex, null, 0));
      }
    }
  }

  return records;
}

function comparePrintableCopies(
  left: PrintableCopyRecord,
  right: PrintableCopyRecord,
): number {
  const titleCmp = NATURAL_COLLATOR.compare(left.title, right.title);
  if (titleCmp !== 0) return titleCmp;
  const authorCmp = NATURAL_COLLATOR.compare(left.author, right.author);
  if (authorCmp !== 0) return authorCmp;
  return left.key.localeCompare(right.key);
}

export function buildValuationSchedule(
  copies: readonly PrintableCopyRecord[],
): ValuationSchedule {
  const groupMap = new Map<
    string,
    {
      key: string;
      label: string;
      isUnassigned: boolean;
      copies: PrintableCopyRecord[];
      currencyMap: Map<string, MutableCurrencyBucket>;
      valuedCount: number;
    }
  >();

  const grandCurrencyMap = new Map<string, MutableCurrencyBucket>();
  let valuedCount = 0;
  let explicitCount = 0;
  let fallbackCount = 0;
  let freeCount = 0;
  let unparsedCount = 0;
  let unvaluedCount = 0;

  for (const copy of copies) {
    const isUnassigned = copy.shelfLocation === null;
    const groupKey = isUnassigned
      ? UNASSIGNED_SHELF_KEY
      : copy.shelfLocation!.toLowerCase();
    const groupLabel = isUnassigned
      ? UNASSIGNED_SHELF_LABEL
      : copy.shelfLocation!;

    let group = groupMap.get(groupKey);
    if (!group) {
      group = {
        key: groupKey,
        label: groupLabel,
        isUnassigned,
        copies: [],
        currencyMap: new Map(),
        valuedCount: 0,
      };
      groupMap.set(groupKey, group);
    }

    group.copies.push(copy);

    if (
      (copy.valueSource === "explicit" ||
        copy.valueSource === "purchase_fallback") &&
      copy.valueAmount !== null &&
      copy.valueCurrencyKey !== null
    ) {
      valuedCount += 1;
      group.valuedCount += 1;
      if (copy.valueSource === "explicit") {
        explicitCount += 1;
      } else {
        fallbackCount += 1;
      }
      addCurrencyAmount(
        group.currencyMap,
        copy.valueCurrencyKey,
        copy.valueAmount,
      );
      addCurrencyAmount(
        grandCurrencyMap,
        copy.valueCurrencyKey,
        copy.valueAmount,
      );
    } else if (copy.valueSource === "free") {
      freeCount += 1;
    } else if (copy.valueSource === "unparsed") {
      unparsedCount += 1;
    } else {
      unvaluedCount += 1;
    }
  }

  const groups: ValuationShelfGroup[] = Array.from(groupMap.values())
    .sort((left, right) => {
      if (left.isUnassigned !== right.isUnassigned) {
        return left.isUnassigned ? 1 : -1;
      }
      return NATURAL_COLLATOR.compare(left.label, right.label);
    })
    .map((group) => ({
      key: group.key,
      label: group.label,
      isUnassigned: group.isUnassigned,
      copies: [...group.copies].sort(comparePrintableCopies),
      totalsByCurrency: finalizeCurrencyTotals(group.currencyMap),
      valuedCount: group.valuedCount,
    }));

  return {
    groups,
    totalsByCurrency: finalizeCurrencyTotals(grandCurrencyMap),
    totalCopies: copies.length,
    valuedCount,
    explicitCount,
    fallbackCount,
    freeCount,
    unparsedCount,
    unvaluedCount,
  };
}

export function deriveAuthorCutter(
  author: string | null | undefined,
  fallbackTitle?: string | null,
): string {
  const cleanedAuthor = typeof author === "string" ? author.trim() : "";
  if (cleanedAuthor) {
    const baseToken = cleanedAuthor.includes(",")
      ? cleanedAuthor.split(",")[0].trim()
      : cleanedAuthor.split(/\s+/).filter(Boolean).at(-1) ?? "";
    const letters = baseToken.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (letters) {
      return letters.slice(0, 3);
    }
  }

  const cleanedTitle =
    typeof fallbackTitle === "string" ? fallbackTitle.trim() : "";
  if (cleanedTitle) {
    const letters = cleanedTitle.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (letters) {
      return letters.slice(0, 3);
    }
  }

  return "FIC";
}

export function resolveSpineLabel(copy: PrintableCopyRecord): SpineLabelContent {
  const cutter = deriveAuthorCutter(copy.author, copy.title);
  if (copy.callNumber) {
    return {
      primaryCode: copy.callNumber,
      secondaryCode: "",
      title: copy.title,
      author: copy.author,
    };
  }
  if (copy.ddc) {
    return {
      primaryCode: copy.ddc,
      secondaryCode: cutter,
      title: copy.title,
      author: copy.author,
    };
  }
  if (copy.lcc) {
    return {
      primaryCode: copy.lcc,
      secondaryCode: cutter,
      title: copy.title,
      author: copy.author,
    };
  }
  return {
    primaryCode: cutter,
    secondaryCode: "",
    title: copy.title,
    author: copy.author,
  };
}

export function normalizeCopyLabelColumns(value: unknown): CopyLabelColumns {
  const numeric = typeof value === "number" ? value : Number(value);
  if (numeric === 2 || numeric === 3 || numeric === 4) {
    return numeric;
  }
  return DEFAULT_COPY_LABEL_COLUMNS;
}

export function normalizeCopyLabelStartPosition(value: unknown): number {
  const numeric = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(numeric)) {
    return DEFAULT_COPY_LABEL_START_POSITION;
  }
  const integer = Math.floor(numeric);
  if (integer < 1) return DEFAULT_COPY_LABEL_START_POSITION;
  if (integer > MAX_COPY_LABEL_START_POSITION) {
    return MAX_COPY_LABEL_START_POSITION;
  }
  return integer;
}

export function buildCopyLabelCells(
  copies: readonly PrintableCopyRecord[],
  startPosition: number = DEFAULT_COPY_LABEL_START_POSITION,
): CopyLabelCell[] {
  const normalizedStart = normalizeCopyLabelStartPosition(startPosition);
  const leadingBlanks = normalizedStart - 1;
  const cells: CopyLabelCell[] = [];

  for (let index = 0; index < leadingBlanks; index += 1) {
    cells.push({
      kind: "blank",
      key: `blank-${index + 1}`,
      position: index + 1,
    });
  }

  for (let index = 0; index < copies.length; index += 1) {
    const copy = copies[index];
    cells.push({
      kind: "label",
      key: copy.key,
      position: leadingBlanks + index + 1,
      copy,
      spine: resolveSpineLabel(copy),
    });
  }

  return cells;
}
