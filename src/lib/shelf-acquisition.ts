export const MAX_SHELF_LOCATION_LENGTH = 120;
export const SHELF_PATH_DELIMITER = ">";
export const SHELF_PATH_JOINER = " > ";
export const MAX_SHELF_PATH_DEPTH = 3;
export const MAX_ACQUISITION_SOURCE_LENGTH = 120;
export const MAX_PURCHASE_PRICE_LENGTH = 40;
export const MAX_REPLACEMENT_VALUE_LENGTH = 40;
export const MAX_DISPOSAL_PROCEEDS_LENGTH = 40;
export const MAX_RECOMMENDED_BY_LENGTH = 120;

export const ACQUIRED_AT_VALIDATION_MESSAGE =
  "acquired_at must be a valid YYYY, YYYY-MM, or YYYY-MM-DD date, or null.";
export const COPY_CONDITION_VALIDATION_MESSAGE =
  "copy_condition must be one of: fine, good, fair, worn, damaged, or null.";
export const INVENTORY_STATUS_VALIDATION_MESSAGE =
  "inventory_status must be one of: present, missing, or null.";
export const LAST_VERIFIED_AT_VALIDATION_MESSAGE =
  "last_verified_at must be a valid YYYY-MM-DD date, or null.";
export const DISPOSITION_STATUS_VALIDATION_MESSAGE =
  "disposition_status must be one of: sold, donated, gifted, lost, discarded, or null.";
export const DEACCESSIONED_AT_VALIDATION_MESSAGE =
  "deaccessioned_at must be a valid YYYY, YYYY-MM, or YYYY-MM-DD date, or null.";

export const COPY_CONDITION_VALUES = [
  "fine",
  "good",
  "fair",
  "worn",
  "damaged",
] as const;
export type CopyCondition = (typeof COPY_CONDITION_VALUES)[number];

export const COPY_CONDITION_LABELS: Record<CopyCondition, string> = {
  fine: "Fine",
  good: "Good",
  fair: "Fair",
  worn: "Worn",
  damaged: "Damaged",
};

export const INVENTORY_STATUS_VALUES = ["present", "missing"] as const;
export type InventoryStatus = (typeof INVENTORY_STATUS_VALUES)[number];
export type InventoryStatusFilter = "all" | "unverified" | InventoryStatus;

export const INVENTORY_STATUS_LABELS: Record<InventoryStatus, string> = {
  present: "Present",
  missing: "Missing",
};

export const DISPOSITION_STATUS_VALUES = [
  "sold",
  "donated",
  "gifted",
  "lost",
  "discarded",
] as const;
export type DispositionStatus = (typeof DISPOSITION_STATUS_VALUES)[number];

export const DISPOSITION_STATUS_LABELS: Record<DispositionStatus, string> = {
  sold: "Sold",
  donated: "Donated",
  gifted: "Gifted",
  lost: "Lost",
  discarded: "Discarded",
};

const VALID_COPY_CONDITIONS = new Set<string>(COPY_CONDITION_VALUES);
const VALID_INVENTORY_STATUSES = new Set<string>(INVENTORY_STATUS_VALUES);
const VALID_DISPOSITION_STATUSES = new Set<string>(DISPOSITION_STATUS_VALUES);

export type ShelfAcquisitionMetadata = {
  shelf_location?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
};

export type ShelfAuditSummary = {
  total: number;
  present: number;
  unverified: number;
  missing: number;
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

export function normalizeReplacementValue(value: unknown): string | null {
  return normalizeOptionalText(value, MAX_REPLACEMENT_VALUE_LENGTH);
}

export function normalizeDisposalProceeds(value: unknown): string | null {
  return normalizeOptionalText(value, MAX_DISPOSAL_PROCEEDS_LENGTH);
}

export function normalizeDispositionStatus(
  value: unknown,
): DispositionStatus | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || !VALID_DISPOSITION_STATUSES.has(cleaned)) return null;
  return cleaned as DispositionStatus;
}

export function normalizeDeaccessionedAt(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim();
  if (!cleaned) return null;
  const parsed = parseDeaccessionedAtPayload(cleaned);
  return parsed.ok ? parsed.value : null;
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

export function normalizeCopyCondition(value: unknown): CopyCondition | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || !VALID_COPY_CONDITIONS.has(cleaned)) return null;
  return cleaned as CopyCondition;
}

export function normalizeInventoryStatus(
  value: unknown,
): InventoryStatus | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || !VALID_INVENTORY_STATUSES.has(cleaned)) return null;
  return cleaned as InventoryStatus;
}

export function normalizeLastVerifiedAt(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim();
  if (!cleaned) return null;
  const parsed = parseLastVerifiedAtPayload(cleaned);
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

export function parseReplacementValuePayload(value: unknown): ParseResult {
  return parseOptionalTextPayload(
    value,
    "replacement_value",
    MAX_REPLACEMENT_VALUE_LENGTH,
  );
}

export function parseDisposalProceedsPayload(value: unknown): ParseResult {
  return parseOptionalTextPayload(
    value,
    "disposal_proceeds",
    MAX_DISPOSAL_PROCEEDS_LENGTH,
  );
}

export function parseDispositionStatusPayload(
  value: unknown,
):
  | { ok: true; value: DispositionStatus | null }
  | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: DISPOSITION_STATUS_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (!VALID_DISPOSITION_STATUSES.has(cleaned)) {
    return { ok: false, message: DISPOSITION_STATUS_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned as DispositionStatus };
}

export function parseDeaccessionedAtPayload(value: unknown): ParseResult {
  const parsed = parseAcquiredAtPayload(value);
  if (!parsed.ok) {
    return { ok: false, message: DEACCESSIONED_AT_VALIDATION_MESSAGE };
  }
  return parsed;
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

export function parseCopyConditionPayload(
  value: unknown,
): { ok: true; value: CopyCondition | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: COPY_CONDITION_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (!VALID_COPY_CONDITIONS.has(cleaned)) {
    return { ok: false, message: COPY_CONDITION_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned as CopyCondition };
}

export function parseInventoryStatusPayload(
  value: unknown,
):
  | { ok: true; value: InventoryStatus | null }
  | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: INVENTORY_STATUS_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (!VALID_INVENTORY_STATUSES.has(cleaned)) {
    return { ok: false, message: INVENTORY_STATUS_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned as InventoryStatus };
}

export function parseLastVerifiedAtPayload(value: unknown): ParseResult {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: LAST_VERIFIED_AT_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  const dayMatch = ACQUIRED_AT_DAY_RE.exec(cleaned);
  if (dayMatch) {
    const year = Number.parseInt(dayMatch[1], 10);
    const month = Number.parseInt(dayMatch[2], 10);
    const day = Number.parseInt(dayMatch[3], 10);
    if (isValidCalendarDate(year, month, day)) {
      return { ok: true, value: cleaned };
    }
  }
  return { ok: false, message: LAST_VERIFIED_AT_VALIDATION_MESSAGE };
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

export function matchesInventoryStatusFilter(
  status: InventoryStatus | string | null | undefined,
  filterValue: InventoryStatusFilter,
): boolean {
  if (filterValue === "all") return true;
  const normalized = normalizeInventoryStatus(status);
  if (filterValue === "unverified") return normalized === null;
  return normalized === filterValue;
}

export function matchesCopyConditionFilter(
  condition: CopyCondition | string | null | undefined,
  filterValue: string,
): boolean {
  const normalizedFilter = normalizeCopyCondition(filterValue);
  if (!normalizedFilter) return true;
  return normalizeCopyCondition(condition) === normalizedFilter;
}

export type ShelfLocationParts = {
  room: string;
  bookcase: string;
  shelf: string;
  segments: string[];
  path: string | null;
};

export type ShelfTreeNode = {
  label: string;
  path: string;
  level: 0 | 1 | 2;
  count: number;
  directCount: number;
  children: ShelfTreeNode[];
};

export type ShelfLocationTree = {
  rooms: ShelfTreeNode[];
  unassignedCount: number;
  totalAssignedCount: number;
};

export function parseShelfLocationPath(
  value: string | null | undefined,
): string[] {
  if (typeof value !== "string") return [];
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return [];
  const normalized =
    cleaned.length <= MAX_SHELF_LOCATION_LENGTH
      ? cleaned
      : cleaned.slice(0, MAX_SHELF_LOCATION_LENGTH).trim();
  const parts = normalized
    .split(SHELF_PATH_DELIMITER)
    .map((part) => cleanSingleLine(part))
    .filter(Boolean);
  if (parts.length <= MAX_SHELF_PATH_DEPTH) {
    return parts;
  }
  return [parts[0], parts[1], parts.slice(2).join(SHELF_PATH_JOINER)];
}

export function parseShelfLocationParts(
  value: string | null | undefined,
): ShelfLocationParts {
  const segments = parseShelfLocationPath(value);
  return {
    room: segments[0] ?? "",
    bookcase: segments[1] ?? "",
    shelf: segments[2] ?? "",
    segments,
    path: segments.length > 0 ? segments.join(SHELF_PATH_JOINER) : null,
  };
}

export function formatShelfLocationPath(
  parts:
    | readonly (string | null | undefined)[]
    | {
        room?: string | null;
        bookcase?: string | null;
        shelf?: string | null;
      },
): string | null {
  const rawSegments: readonly (string | null | undefined)[] = Array.isArray(
    parts,
  )
    ? parts
    : [
        (parts as Partial<ShelfLocationParts>).room,
        (parts as Partial<ShelfLocationParts>).bookcase,
        (parts as Partial<ShelfLocationParts>).shelf,
      ];
  const cleaned: string[] = [];
  for (const segment of rawSegments) {
    if (typeof segment !== "string") continue;
    const single = cleanSingleLine(segment);
    if (!single) continue;
    for (const sub of single.split(SHELF_PATH_DELIMITER)) {
      const trimmed = cleanSingleLine(sub);
      if (trimmed) cleaned.push(trimmed);
    }
  }
  if (cleaned.length === 0) return null;
  const bounded =
    cleaned.length <= MAX_SHELF_PATH_DEPTH
      ? cleaned
      : [cleaned[0], cleaned[1], cleaned.slice(2).join(SHELF_PATH_JOINER)];
  const composed = bounded.join(SHELF_PATH_JOINER);
  return composed.length <= MAX_SHELF_LOCATION_LENGTH
    ? composed
    : composed.slice(0, MAX_SHELF_LOCATION_LENGTH).trim();
}

export function matchesShelfPathPrefix(
  value: string | null | undefined,
  prefix: string,
): boolean {
  const prefixParts = parseShelfLocationPath(prefix);
  if (prefixParts.length === 0) return true;
  const valueParts = parseShelfLocationPath(value);
  if (valueParts.length < prefixParts.length) return false;
  return prefixParts.every(
    (part, idx) => valueParts[idx].toLowerCase() === part.toLowerCase(),
  );
}

export const SHELF_FILTER_UNASSIGNED = "__unassigned__";

export function matchesShelfLocationFilter(
  value: string | null | undefined,
  filterValue: string,
  mode: "substring" | "branch" = "substring",
): boolean {
  const trimmed = filterValue.trim();
  if (!trimmed) return true;
  if (trimmed === SHELF_FILTER_UNASSIGNED) {
    return parseShelfLocationPath(value).length === 0;
  }
  if (mode === "branch") {
    return matchesShelfPathPrefix(value, trimmed);
  }
  return matchesMetadataFilter(value, trimmed);
}

export function rewriteShelfLocationPrefix(
  value: string | null | undefined,
  fromPath: string,
  toPath: string,
  includeDescendants = true,
): { ok: true; value: string | null; matched: boolean } | { ok: false; message: string } {
  const fromParts = parseShelfLocationPath(fromPath);
  const toParts = parseShelfLocationPath(toPath);
  if (fromParts.length === 0 || toParts.length === 0) {
    return {
      ok: false,
      message: "Both current and new shelf paths must be non-empty.",
    };
  }
  const valueParts = parseShelfLocationPath(value);
  if (valueParts.length < fromParts.length) {
    return { ok: true, value: normalizeShelfLocation(value), matched: false };
  }
  if (!includeDescendants && valueParts.length !== fromParts.length) {
    return { ok: true, value: normalizeShelfLocation(value), matched: false };
  }
  const matches = fromParts.every(
    (part, idx) => valueParts[idx].toLowerCase() === part.toLowerCase(),
  );
  if (!matches) {
    return { ok: true, value: normalizeShelfLocation(value), matched: false };
  }
  const suffix = valueParts.slice(fromParts.length);
  const rewritten = [...toParts, ...suffix].join(SHELF_PATH_JOINER);
  if (rewritten.length > MAX_SHELF_LOCATION_LENGTH) {
    return {
      ok: false,
      message: `shelf_location must be ${MAX_SHELF_LOCATION_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: rewritten, matched: true };
}

type MutableShelfNode = {
  label: string;
  path: string;
  level: 0 | 1 | 2;
  count: number;
  directCount: number;
  childMap: Map<string, MutableShelfNode>;
};

function sortShelfNodes(nodes: Iterable<MutableShelfNode>): ShelfTreeNode[] {
  return Array.from(nodes)
    .sort((a, b) =>
      a.label.localeCompare(b.label, undefined, {
        sensitivity: "base",
        numeric: true,
      }),
    )
    .map((node) => ({
      label: node.label,
      path: node.path,
      level: node.level,
      count: node.count,
      directCount: node.directCount,
      children: sortShelfNodes(node.childMap.values()),
    }));
}

export function buildShelfLocationTree(
  values: Iterable<string | null | undefined>,
): ShelfLocationTree {
  const roomMap = new Map<string, MutableShelfNode>();
  let unassignedCount = 0;
  let totalAssignedCount = 0;

  for (const raw of values) {
    const segments = parseShelfLocationPath(raw);
    if (segments.length === 0) {
      unassignedCount += 1;
      continue;
    }
    totalAssignedCount += 1;
    let currentMap = roomMap;
    const pathParts: string[] = [];
    for (let idx = 0; idx < segments.length; idx += 1) {
      const segment = segments[idx];
      const key = segment.toLowerCase();
      let node = currentMap.get(key);
      if (!node) {
        const nextPathParts = [...pathParts, segment];
        node = {
          label: segment,
          path: nextPathParts.join(SHELF_PATH_JOINER),
          level: idx as 0 | 1 | 2,
          count: 0,
          directCount: 0,
          childMap: new Map(),
        };
        currentMap.set(key, node);
      }
      pathParts.push(node.label);
      node.count += 1;
      if (idx === segments.length - 1) {
        node.directCount += 1;
      }
      currentMap = node.childMap;
    }
  }

  return {
    rooms: sortShelfNodes(roomMap.values()),
    unassignedCount,
    totalAssignedCount,
  };
}

export function computeShelfAuditSummary(
  items: Iterable<{
    inventory_status?: InventoryStatus | string | null | undefined;
    disposition_status?: DispositionStatus | string | null | undefined;
  }>,
): ShelfAuditSummary {
  let total = 0;
  let present = 0;
  let unverified = 0;
  let missing = 0;
  for (const item of items) {
    if (normalizeDispositionStatus(item.disposition_status) !== null) {
      continue;
    }
    total += 1;
    const status = normalizeInventoryStatus(item.inventory_status);
    if (status === "present") {
      present += 1;
    } else if (status === "missing") {
      missing += 1;
    } else {
      unverified += 1;
    }
  }
  return { total, present, unverified, missing };
}
