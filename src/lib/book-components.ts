import { isQuarterStarRating } from "./reading-history-ratings.js";

export const VALID_COMPONENT_TYPES = [
  "story",
  "novella",
  "essay",
  "poem",
  "other",
] as const;

export type ComponentType = (typeof VALID_COMPONENT_TYPES)[number];

export const COMPONENT_TYPE_LABELS: Record<ComponentType, string> = {
  story: "Story",
  novella: "Novella",
  essay: "Essay",
  poem: "Poem",
  other: "Other",
};

export const COMPONENT_TYPE_OPTIONS: ReadonlyArray<{
  value: ComponentType;
  label: string;
}> = VALID_COMPONENT_TYPES.map((value) => ({
  value,
  label: COMPONENT_TYPE_LABELS[value],
}));

export type BookComponent = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  position: number;
  title: string;
  component_type: ComponentType | null;
  is_read: boolean;
  completed_at: string | null;
  rating: number | null;
  note: string;
  created_at?: string;
  updated_at?: string;
};

export type BookComponentInput = {
  title: string;
  component_type: ComponentType | null;
  is_read: boolean;
  completed_at: string | null;
  rating: number | null;
  note: string;
};

export type BookComponentSummary = {
  read: number;
  total: number;
};

export const MAX_COMPONENT_TITLE_LENGTH = 240;
export const MAX_COMPONENT_NOTE_LENGTH = 1000;

export const COMPONENT_TITLE_VALIDATION_MESSAGE =
  "Enter a title for this piece.";
export const COMPONENT_TYPE_VALIDATION_MESSAGE =
  "Choose a valid piece type (Story, Novella, Essay, Poem, or Other) or leave blank.";
export const COMPONENT_DATE_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY-MM-DD) or leave blank.";
export const COMPONENT_RATING_VALIDATION_MESSAGE =
  "Rating must be in 0.25-star increments from 0.25 to 5, or left blank.";

const VALID_COMPONENT_TYPE_SET = new Set<string>(VALID_COMPONENT_TYPES);
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function normalizeComponentType(value: unknown): ComponentType | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (VALID_COMPONENT_TYPE_SET.has(cleaned)) {
    return cleaned as ComponentType;
  }
  return null;
}

export function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE_RE.test(value)) return false;
  const [y, m, d] = value.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return (
    dt.getUTCFullYear() === y &&
    dt.getUTCMonth() === m - 1 &&
    dt.getUTCDate() === d
  );
}

export function normalizeComponentCompletedAt(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === undefined || value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: COMPONENT_DATE_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (!isValidIsoDate(cleaned)) {
    return { ok: false, message: COMPONENT_DATE_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned };
}

export function normalizeComponentRating(
  value: unknown,
): { ok: true; value: number | null } | { ok: false; message: string } {
  if (value === undefined || value === null) {
    return { ok: true, value: null };
  }
  if (typeof value === "boolean") {
    return { ok: false, message: COMPONENT_RATING_VALIDATION_MESSAGE };
  }
  if (typeof value === "number") {
    if (isQuarterStarRating(value)) {
      return { ok: true, value: Math.round(value * 4) / 4 };
    }
    return { ok: false, message: COMPONENT_RATING_VALIDATION_MESSAGE };
  }
  if (typeof value === "string") {
    const cleaned = value.trim();
    if (!cleaned) {
      return { ok: true, value: null };
    }
    if (/^\d+(?:\.\d+)?$/.test(cleaned)) {
      const parsed = Number(cleaned);
      if (isQuarterStarRating(parsed)) {
        return { ok: true, value: Math.round(parsed * 4) / 4 };
      }
    }
    return { ok: false, message: COMPONENT_RATING_VALIDATION_MESSAGE };
  }
  return { ok: false, message: COMPONENT_RATING_VALIDATION_MESSAGE };
}

export function normalizeBookComponent(value: unknown): BookComponent | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const title =
    typeof record.title === "string"
      ? record.title.replace(/\s+/g, " ").trim()
      : "";
  if (!title) return null;
  const id =
    typeof record.id === "number" && Number.isFinite(record.id) ? record.id : 0;
  const candidateId =
    typeof record.candidate_id === "number" &&
    Number.isFinite(record.candidate_id)
      ? record.candidate_id
      : null;
  const readId =
    typeof record.read_id === "number" && Number.isFinite(record.read_id)
      ? record.read_id
      : null;
  const position =
    typeof record.position === "number" &&
    Number.isInteger(record.position) &&
    record.position >= 1
      ? record.position
      : 1;
  const componentType = normalizeComponentType(record.component_type);
  const isRead = Boolean(record.is_read);
  const parsedDate = normalizeComponentCompletedAt(record.completed_at);
  const completedAt = parsedDate.ok ? parsedDate.value : null;
  const parsedRating = normalizeComponentRating(record.rating);
  const rating = parsedRating.ok ? parsedRating.value : null;
  const note = typeof record.note === "string" ? record.note.trim() : "";

  return {
    id,
    candidate_id: candidateId,
    read_id: readId,
    position,
    title,
    component_type: componentType,
    is_read: isRead,
    completed_at: completedAt,
    rating,
    note,
    ...(typeof record.created_at === "string"
      ? { created_at: record.created_at }
      : {}),
    ...(typeof record.updated_at === "string"
      ? { updated_at: record.updated_at }
      : {}),
  };
}

export function normalizeBookComponents(value: unknown): BookComponent[] {
  if (!Array.isArray(value)) return [];
  const result: BookComponent[] = [];
  for (const item of value) {
    const normalized = normalizeBookComponent(item);
    if (normalized) {
      result.push(normalized);
    }
  }
  return result.sort((a, b) =>
    a.position !== b.position ? a.position - b.position : a.id - b.id,
  );
}

export function parseBookComponentPayload(
  raw: unknown,
): { ok: true; value: BookComponentInput } | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  if (typeof record.title !== "string") {
    return { ok: false, message: COMPONENT_TITLE_VALIDATION_MESSAGE };
  }
  const title = record.title.replace(/\s+/g, " ").trim();
  if (!title) {
    return { ok: false, message: COMPONENT_TITLE_VALIDATION_MESSAGE };
  }
  if (title.length > MAX_COMPONENT_TITLE_LENGTH) {
    return {
      ok: false,
      message: `Title must be ${MAX_COMPONENT_TITLE_LENGTH} characters or fewer.`,
    };
  }

  let componentType: ComponentType | null = null;
  if (record.component_type !== undefined && record.component_type !== null) {
    if (typeof record.component_type !== "string") {
      return { ok: false, message: COMPONENT_TYPE_VALIDATION_MESSAGE };
    }
    const trimmedType = record.component_type.trim();
    if (trimmedType) {
      const normalizedType = normalizeComponentType(trimmedType);
      if (!normalizedType) {
        return { ok: false, message: COMPONENT_TYPE_VALIDATION_MESSAGE };
      }
      componentType = normalizedType;
    }
  }

  let isRead = false;
  if (record.is_read !== undefined) {
    if (typeof record.is_read !== "boolean") {
      return { ok: false, message: "is_read must be a boolean." };
    }
    isRead = record.is_read;
  }

  const parsedDate = normalizeComponentCompletedAt(record.completed_at);
  if (!parsedDate.ok) {
    return parsedDate;
  }

  const parsedRating = normalizeComponentRating(record.rating);
  if (!parsedRating.ok) {
    return parsedRating;
  }

  let note = "";
  if (record.note !== undefined && record.note !== null) {
    if (typeof record.note !== "string") {
      return { ok: false, message: "Note must be text." };
    }
    note = record.note.trim();
    if (note.length > MAX_COMPONENT_NOTE_LENGTH) {
      return {
        ok: false,
        message: `Note must be ${MAX_COMPONENT_NOTE_LENGTH} characters or fewer.`,
      };
    }
  }

  return {
    ok: true,
    value: {
      title,
      component_type: componentType,
      is_read: isRead,
      completed_at: parsedDate.value,
      rating: parsedRating.value,
      note,
    },
  };
}

export function parseBookComponentReorderPayload(
  raw: unknown,
): { ok: true; value: { ordered_ids: number[] } } | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  if (!Array.isArray(record.ordered_ids)) {
    return {
      ok: false,
      message: "ordered_ids must be an array of component IDs.",
    };
  }
  const seen = new Set<number>();
  const orderedIds: number[] = [];
  for (const item of record.ordered_ids) {
    if (
      typeof item !== "number" ||
      !Number.isSafeInteger(item) ||
      item <= 0
    ) {
      return {
        ok: false,
        message: "ordered_ids must contain positive integer component IDs.",
      };
    }
    if (seen.has(item)) {
      return {
        ok: false,
        message: "ordered_ids must not contain duplicate component IDs.",
      };
    }
    seen.add(item);
    orderedIds.push(item);
  }
  return { ok: true, value: { ordered_ids: orderedIds } };
}

export function summarizeBookComponents(
  components: readonly Pick<BookComponent, "is_read">[] | undefined | null,
): BookComponentSummary {
  if (!components || components.length === 0) {
    return { read: 0, total: 0 };
  }
  let read = 0;
  for (const item of components) {
    if (item.is_read) read += 1;
  }
  return { read, total: components.length };
}

export function formatComponentProgressLabel(
  components: readonly Pick<BookComponent, "is_read">[] | undefined | null,
): string {
  const { read, total } = summarizeBookComponents(components);
  if (total === 0) return "";
  return `${read} of ${total} read`;
}
