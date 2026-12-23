import { normalizeBookFormat, type BookFormat } from "#lib/book-format.js";

export const MAX_CUSTOM_LIST_NAME_LENGTH = 80;
export const MAX_CUSTOM_LIST_DESCRIPTION_LENGTH = 500;
export const MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH = 500;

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
  item_count: number;
  items: CustomListItem[];
  created_at: string;
  updated_at: string;
};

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
    const members = normalizeCustomListMembers(record.members);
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
  const items = Array.isArray(record.items)
    ? record.items
        .map((item) => normalizeCustomListItem(item))
        .filter((item): item is CustomListItem => item !== null)
    : [];
  return {
    id,
    name,
    description: typeof record.description === "string" ? record.description : "",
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
