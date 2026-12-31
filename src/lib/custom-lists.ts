import {
  formatBookFormatLabel,
  normalizeBookFormat,
  type BookFormat,
} from "#lib/book-format.js";
import {
  normalizeImprint,
  normalizePublisher,
} from "#lib/publisher-metadata.js";

export const MAX_CUSTOM_LIST_NAME_LENGTH = 80;
export const MAX_CUSTOM_LIST_DESCRIPTION_LENGTH = 500;
export const MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH = 500;

export type CustomListKind = "manual" | "smart";
export type SmartListScope = "all" | "shortlist" | "history";
export type SmartListSort =
  | "title"
  | "author"
  | "recent"
  | "rating_high"
  | "score_high";

export type SmartListRules = {
  scope: SmartListScope;
  book_format: BookFormat | null;
  owned: boolean | null;
  include_tags: string[];
  exclude_tags: string[];
  min_rating: number | null;
  year_min: number | null;
  year_max: number | null;
  sort: SmartListSort;
};

export const DEFAULT_SMART_LIST_RULES: SmartListRules = {
  scope: "all",
  book_format: null,
  owned: null,
  include_tags: [],
  exclude_tags: [],
  min_rating: null,
  year_min: null,
  year_max: null,
  sort: "recent",
};

export const SMART_LIST_SCOPE_OPTIONS: ReadonlyArray<{
  value: SmartListScope;
  label: string;
}> = [
  { value: "all", label: "All books" },
  { value: "shortlist", label: "Shortlist" },
  { value: "history", label: "Reading history" },
];

export const SMART_LIST_SORT_OPTIONS: ReadonlyArray<{
  value: SmartListSort;
  label: string;
}> = [
  { value: "recent", label: "Recently updated" },
  { value: "score_high", label: "Highest score" },
  { value: "rating_high", label: "Highest rated" },
  { value: "title", label: "Title A–Z" },
  { value: "author", label: "Author A–Z" },
];

export type CustomListBookTarget =
  | { kind: "candidate"; id: number; title: string }
  | { kind: "read"; id: number; title: string };

export type CustomListMemberSummary = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  position: number;
  note: string;
};

export type CustomListSummary = {
  id: number;
  name: string;
  description: string;
  list_kind?: CustomListKind;
  rules?: SmartListRules | null;
  item_count: number;
  members: CustomListMemberSummary[];
  created_at: string;
  updated_at: string;
};

export type CustomListItem = {
  id: number;
  list_id: number;
  book_type: "read" | "candidate";
  candidate_id: number | null;
  read_id: number | null;
  position: number;
  note: string;
  title: string;
  author: string;
  status: string;
  rating: number | null;
  read_at: string | null;
  publisher?: string | null;
  imprint?: string | null;
  cover_url: string;
  isbn13?: string | null;
  isbn10?: string | null;
  isbn?: string | null;
  book_format?: BookFormat | null;
  created_at: string;
  updated_at: string;
};

export type CustomListDetail = {
  id: number;
  name: string;
  description: string;
  list_kind?: CustomListKind;
  rules?: SmartListRules | null;
  item_count: number;
  items: CustomListItem[];
  created_at: string;
  updated_at: string;
};

export function isSmartList(
  list: { list_kind?: CustomListKind | null } | null | undefined,
): boolean {
  return list?.list_kind === "smart";
}

export function normalizeCustomListKind(raw: unknown): CustomListKind {
  return raw === "smart" ? "smart" : "manual";
}

export function parseTagInput(raw: string): string[] {
  const seen = new Set<string>();
  const tags: string[] = [];
  for (const part of raw.split(",")) {
    const cleaned = part.trim().replace(/\s+/g, " ");
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    tags.push(cleaned);
  }
  return tags;
}

function normalizeTagList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const result: string[] = [];
  for (const entry of raw) {
    if (typeof entry !== "string") continue;
    const cleaned = entry.trim().replace(/\s+/g, " ");
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(cleaned);
  }
  return result;
}

function normalizeYearBound(raw: unknown): number | null {
  if (typeof raw !== "number" || !Number.isInteger(raw)) return null;
  if (raw < 1000 || raw > 2100) return null;
  return raw;
}

export function normalizeSmartListRules(raw: unknown): SmartListRules {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {
      ...DEFAULT_SMART_LIST_RULES,
      include_tags: [],
      exclude_tags: [],
    };
  }
  const record = raw as Record<string, unknown>;
  const scope: SmartListScope =
    record.scope === "shortlist" || record.scope === "history"
      ? record.scope
      : "all";
  const book_format = normalizeBookFormat(record.book_format);
  const owned = typeof record.owned === "boolean" ? record.owned : null;
  const include_tags = normalizeTagList(record.include_tags);
  const exclude_tags = normalizeTagList(record.exclude_tags);
  const min_rating =
    typeof record.min_rating === "number" &&
    Number.isFinite(record.min_rating) &&
    record.min_rating >= 0.5 &&
    record.min_rating <= 5
      ? record.min_rating
      : null;
  const year_min = normalizeYearBound(record.year_min);
  const year_max = normalizeYearBound(record.year_max);
  const sort: SmartListSort =
    record.sort === "title" ||
    record.sort === "author" ||
    record.sort === "rating_high" ||
    record.sort === "score_high"
      ? record.sort
      : "recent";
  return {
    scope,
    book_format,
    owned,
    include_tags,
    exclude_tags,
    min_rating,
    year_min,
    year_max,
    sort,
  };
}

export function formatSmartListScopeLabel(scope: SmartListScope): string {
  switch (scope) {
    case "shortlist":
      return "Shortlist";
    case "history":
      return "Reading history";
    default:
      return "All books";
  }
}

export function formatSmartListSortLabel(sort: SmartListSort): string {
  switch (sort) {
    case "title":
      return "Title A–Z";
    case "author":
      return "Author A–Z";
    case "rating_high":
      return "Highest rated";
    case "score_high":
      return "Highest score";
    default:
      return "Recently updated";
  }
}

export function formatSmartListRuleChips(rules: SmartListRules): string[] {
  const chips: string[] = [`Scope: ${formatSmartListScopeLabel(rules.scope)}`];
  if (rules.book_format) {
    chips.push(`Format: ${formatBookFormatLabel(rules.book_format)}`);
  }
  if (rules.owned === true) {
    chips.push("Owned only");
  } else if (rules.owned === false) {
    chips.push("Not owned");
  }
  if (rules.include_tags.length > 0) {
    chips.push(`Tags: ${rules.include_tags.join(", ")}`);
  }
  if (rules.exclude_tags.length > 0) {
    chips.push(`Exclude: ${rules.exclude_tags.join(", ")}`);
  }
  if (rules.min_rating !== null) {
    chips.push(`Rating: ${rules.min_rating.toFixed(1)}+`);
  }
  if (rules.year_min !== null && rules.year_max !== null) {
    chips.push(`Years: ${rules.year_min}–${rules.year_max}`);
  } else if (rules.year_min !== null) {
    chips.push(`Published: ${rules.year_min}+`);
  } else if (rules.year_max !== null) {
    chips.push(`Published: ≤${rules.year_max}`);
  }
  chips.push(`Sort: ${formatSmartListSortLabel(rules.sort)}`);
  return chips;
}

function toPositiveInt(raw: unknown): number | null {
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1) {
    return null;
  }
  return raw;
}

export function parsePositiveRouteId(
  raw: string | undefined,
  label = "ID",
): { ok: true; value: number } | { ok: false; message: string } {
  const trimmed = (raw ?? "").trim();
  if (!/^\d+$/.test(trimmed)) {
    return { ok: false, message: `${label} must be a positive integer.` };
  }
  const value = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(value) || value < 1) {
    return { ok: false, message: `${label} must be a positive integer.` };
  }
  return { ok: true, value };
}

export function normalizeCustomListMembers(
  raw: unknown,
): CustomListMemberSummary[] {
  if (!Array.isArray(raw)) return [];
  const members: CustomListMemberSummary[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const id = toPositiveInt(record.id);
    const position = toPositiveInt(record.position);
    if (id === null || position === null) continue;
    const candidate_id = toPositiveInt(record.candidate_id);
    const read_id = toPositiveInt(record.read_id);
    if ((candidate_id === null) === (read_id === null)) continue;
    members.push({
      id,
      candidate_id,
      read_id,
      position,
      note: typeof record.note === "string" ? record.note : "",
    });
  }
  return members;
}

export function normalizeCustomLists(raw: unknown): CustomListSummary[] {
  if (!Array.isArray(raw)) return [];
  const lists: CustomListSummary[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const id = toPositiveInt(record.id);
    const name = typeof record.name === "string" ? record.name.trim() : "";
    if (id === null || !name) continue;
    const list_kind = normalizeCustomListKind(record.list_kind);
    const rules =
      list_kind === "smart" ? normalizeSmartListRules(record.rules) : null;
    const members =
      list_kind === "smart" ? [] : normalizeCustomListMembers(record.members);
    const itemCount =
      typeof record.item_count === "number" &&
      Number.isInteger(record.item_count) &&
      record.item_count >= 0
        ? record.item_count
        : members.length;
    lists.push({
      id,
      name,
      description:
        typeof record.description === "string" ? record.description : "",
      list_kind,
      rules,
      item_count: itemCount,
      members,
      created_at: typeof record.created_at === "string" ? record.created_at : "",
      updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
    });
  }
  return lists;
}

export function normalizeCustomListItem(raw: unknown): CustomListItem | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const id = toPositiveInt(record.id);
  const list_id = toPositiveInt(record.list_id);
  const position = toPositiveInt(record.position);
  if (id === null || list_id === null || position === null) return null;
  const candidate_id = toPositiveInt(record.candidate_id);
  const read_id = toPositiveInt(record.read_id);
  const book_type: "read" | "candidate" =
    record.book_type === "read" || read_id !== null ? "read" : "candidate";
  const rating =
    typeof record.rating === "number" &&
    Number.isFinite(record.rating) &&
    record.rating > 0
      ? record.rating
      : null;
  return {
    id,
    list_id,
    book_type,
    candidate_id,
    read_id,
    position,
    note: typeof record.note === "string" ? record.note : "",
    title: typeof record.title === "string" ? record.title : "",
    author: typeof record.author === "string" ? record.author : "",
    status: typeof record.status === "string" ? record.status : "",
    rating,
    read_at: typeof record.read_at === "string" && record.read_at ? record.read_at : null,
    publisher: normalizePublisher(record.publisher),
    imprint: normalizeImprint(record.imprint),
    cover_url: typeof record.cover_url === "string" ? record.cover_url : "",
    isbn13:
      typeof record.isbn13 === "string" && record.isbn13.trim()
        ? record.isbn13.trim()
        : null,
    isbn10:
      typeof record.isbn10 === "string" && record.isbn10.trim()
        ? record.isbn10.trim()
        : null,
    isbn:
      typeof record.isbn === "string" && record.isbn.trim()
        ? record.isbn.trim()
        : null,
    book_format: normalizeBookFormat(record.book_format),
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function normalizeCustomListDetail(
  raw: unknown,
): CustomListDetail | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const id = toPositiveInt(record.id);
  const name = typeof record.name === "string" ? record.name.trim() : "";
  if (id === null || !name) return null;
  const list_kind = normalizeCustomListKind(record.list_kind);
  const rules =
    list_kind === "smart" ? normalizeSmartListRules(record.rules) : null;
  const items = Array.isArray(record.items)
    ? record.items
        .map((item) => normalizeCustomListItem(item))
        .filter((item): item is CustomListItem => item !== null)
    : [];
  return {
    id,
    name,
    description: typeof record.description === "string" ? record.description : "",
    list_kind,
    rules,
    item_count: items.length,
    items,
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function findMemberInList(
  list: CustomListSummary,
  target: CustomListBookTarget,
): CustomListMemberSummary | null {
  for (const member of list.members) {
    if (target.kind === "candidate" && member.candidate_id === target.id) {
      return member;
    }
    if (target.kind === "read" && member.read_id === target.id) {
      return member;
    }
  }
  return null;
}

export function parseListPositionInput(raw: string): number | null {
  const cleaned = raw.trim().replace(/^#/, "").trim();
  if (!/^\d+$/.test(cleaned)) return null;
  const parsed = Number.parseInt(cleaned, 10);
  if (!Number.isSafeInteger(parsed) || parsed < 1) return null;
  return parsed;
}
