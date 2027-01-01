export const ALLOWED_LIBRARY_SEARCH_TYPES = [
  "books",
  "quotes",
  "notes",
  "lists",
] as const;

export type LibrarySearchGroupKey =
  (typeof ALLOWED_LIBRARY_SEARCH_TYPES)[number];

export const LIBRARY_SEARCH_MIN_QUERY_LENGTH = 2;
export const LIBRARY_SEARCH_MAX_QUERY_LENGTH = 200;
export const LIBRARY_SEARCH_DEFAULT_LIMIT = 20;
export const LIBRARY_SEARCH_MAX_LIMIT = 50;

export type LibrarySearchItemKind =
  | "read"
  | "candidate"
  | "quote"
  | "entity_note"
  | "copy_note"
  | "custom_list"
  | "custom_list_item";

export type LibrarySearchTarget = {
  view: "discover" | "saved" | "decisions";
  decision_filter?: "all" | "waiting" | "rejected" | "dnf" | "read";
  candidate_id?: number;
  read_id?: number;
  quote_id?: number;
  list_id?: number;
  entity_type?: string;
  entity_key?: string;
  entity_name?: string;
  open_details?: boolean;
};

export type LibrarySearchItem = {
  kind: LibrarySearchItemKind;
  id: number;
  title: string;
  subtitle: string;
  matched_field: string;
  snippet: string;
  target: LibrarySearchTarget;
};

export type LibrarySearchGroup = {
  items: LibrarySearchItem[];
  total: number;
};

export type LibrarySearchResponse = {
  query: string;
  min_query_length: number;
  groups: Record<LibrarySearchGroupKey, LibrarySearchGroup>;
  total: number;
};

export function createEmptyLibrarySearchResponse(
  query = "",
): LibrarySearchResponse {
  return {
    query,
    min_query_length: LIBRARY_SEARCH_MIN_QUERY_LENGTH,
    groups: {
      books: { items: [], total: 0 },
      quotes: { items: [], total: 0 },
      notes: { items: [], total: 0 },
      lists: { items: [], total: 0 },
    },
    total: 0,
  };
}

const ALLOWED_TYPE_SET = new Set<string>(ALLOWED_LIBRARY_SEARCH_TYPES);

export function parseLibrarySearchTypes(
  raw: string | null,
):
  | { ok: true; value: LibrarySearchGroupKey[] }
  | { ok: false; message: string } {
  if (raw === null || raw.trim() === "") {
    return { ok: true, value: [...ALLOWED_LIBRARY_SEARCH_TYPES] };
  }
  const tokens = raw.split(",").map((part) => part.trim().toLowerCase());
  if (tokens.some((token) => !token || !ALLOWED_TYPE_SET.has(token))) {
    return {
      ok: false,
      message: `types must be a comma-separated list of: ${ALLOWED_LIBRARY_SEARCH_TYPES.join(", ")}.`,
    };
  }
  const deduped: LibrarySearchGroupKey[] = [];
  const seen = new Set<string>();
  for (const token of tokens) {
    if (!seen.has(token)) {
      seen.add(token);
      deduped.push(token as LibrarySearchGroupKey);
    }
  }
  return { ok: true, value: deduped };
}

export function parseLibrarySearchLimit(
  raw: string | null,
): { ok: true; value: number | null } | { ok: false; message: string } {
  if (raw === null || raw.trim() === "") {
    return { ok: true, value: null };
  }
  const trimmed = raw.trim();
  if (!/^[1-9]\d*$/.test(trimmed)) {
    return {
      ok: false,
      message: `limit must be between 1 and ${LIBRARY_SEARCH_MAX_LIMIT}.`,
    };
  }
  const parsed = Number(trimmed);
  if (
    !Number.isSafeInteger(parsed) ||
    parsed < 1 ||
    parsed > LIBRARY_SEARCH_MAX_LIMIT
  ) {
    return {
      ok: false,
      message: `limit must be between 1 and ${LIBRARY_SEARCH_MAX_LIMIT}.`,
    };
  }
  return { ok: true, value: parsed };
}

export type HighlightSegment = {
  text: string;
  match: boolean;
};

export function splitHighlightSegments(
  text: string,
  rawQuery: string,
): HighlightSegment[] {
  const query = rawQuery.trim();
  if (!text || !query) {
    return text ? [{ text, match: false }] : [];
  }
  const lowerText = text.toLowerCase();
  const lowerQuery = query.toLowerCase();
  const segments: HighlightSegment[] = [];
  let cursor = 0;

  while (cursor < text.length) {
    const idx = lowerText.indexOf(lowerQuery, cursor);
    if (idx < 0) {
      segments.push({ text: text.slice(cursor), match: false });
      break;
    }
    if (idx > cursor) {
      segments.push({ text: text.slice(cursor, idx), match: false });
    }
    segments.push({
      text: text.slice(idx, idx + query.length),
      match: true,
    });
    cursor = idx + query.length;
  }

  return segments;
}

export function formatMatchedFieldLabel(
  item: Pick<LibrarySearchItem, "kind" | "matched_field" | "subtitle">,
): string {
  if (item.matched_field.startsWith("custom_field:")) {
    const label = item.matched_field.slice("custom_field:".length).trim();
    return label || "Custom field";
  }
  switch (item.kind) {
    case "read":
      if (item.matched_field === "review") return "Book review";
      if (item.matched_field === "tags") return "Tag";
      if (item.matched_field === "shelf_location") return "Shelf";
      if (item.matched_field === "acquisition_source") return "Acquired";
      if (item.matched_field === "recommended_by") return "Recommended by";
      return "Reading history";
    case "candidate":
      if (item.matched_field === "note") return "Shortlist note";
      if (item.matched_field === "tags") return "Tag";
      if (item.matched_field === "description") return "Synopsis";
      return "Book";
    case "quote":
      return item.matched_field === "note" ? "Quote note" : "Quote";
    case "entity_note":
      return item.subtitle || "Note";
    case "copy_note":
      return "Copy note";
    case "custom_list":
      return "Custom list";
    case "custom_list_item":
      return "List item note";
  }
}

export type QuickJumpShortcutContext = {
  restoreFenced?: boolean;
  isOpen?: boolean;
  root?: Pick<Document, "querySelector"> | null;
};

export function canOpenQuickJumpShortcut(
  event: Pick<
    KeyboardEvent,
    "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey" | "defaultPrevented" | "isComposing"
  > & { target?: EventTarget | null },
  context: QuickJumpShortcutContext = {},
): boolean {
  if (event.defaultPrevented || event.isComposing) return false;
  if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) {
    return false;
  }
  if (event.key.toLowerCase() !== "k") return false;
  // Text controls keep their own shortcut, such as Ctrl+K on macOS.
  const target = event.target as Partial<Element> | null | undefined;
  if (
    target?.closest?.(
      'input, textarea, select, [contenteditable]:not([contenteditable="false"])',
    )
  ) {
    return false;
  }
  if (context.restoreFenced) return false;
  if (context.isOpen) return false;

  const root =
    context.root !== undefined
      ? context.root
      : typeof document !== "undefined"
        ? document
        : null;
  if (root && typeof root.querySelector === "function") {
    if (root.querySelector("dialog[open]")) return false;
    if (root.querySelector('[data-popover-root][data-popover-open="true"]')) {
      return false;
    }
    try {
      if (root.querySelector(":popover-open:not([inert])")) return false;
    } catch {
      // Ignore environments whose selector engine lacks :popover-open.
    }
  }
  return true;
}
