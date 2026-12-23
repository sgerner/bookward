export type BookRelationshipType =
  | "contains"
  | "companion"
  | "prequel"
  | "retelling"
  | "adaptation"
  | "references";

export type BookRelationshipInverseType =
  | "contained_in"
  | "companion_to"
  | "sequel_or_follows"
  | "retold_by"
  | "adapted_by"
  | "referenced_by";

export type BookRelationshipDisplayType =
  | BookRelationshipType
  | BookRelationshipInverseType;

export type BookRelationshipDirection = "outgoing" | "incoming";

export type BookRelationshipBookType = "candidate" | "read";

export type BookRelationshipBookRef = {
  book_type: BookRelationshipBookType;
  candidate_id: number | null;
  read_id: number | null;
  title: string;
  author: string;
  status: string;
};

export type BookRelationshipRecord = {
  id: number;
  relationship_type: BookRelationshipType;
  inverse_type: BookRelationshipInverseType;
  note: string;
  created_at: string;
  updated_at: string;
  source: BookRelationshipBookRef;
  target: BookRelationshipBookRef;
  direction?: BookRelationshipDirection;
  display_type?: BookRelationshipDisplayType;
  related_book?: BookRelationshipBookRef;
};

export type BookRelationshipTarget = {
  kind: BookRelationshipBookType;
  id: number;
  title: string;
  author?: string;
};

export type LinkableBookOption = {
  kind: BookRelationshipBookType;
  id: number;
  title: string;
  author: string;
  status: string;
};

export type ResolvedBookRelationship = {
  id: number;
  relationship_type: BookRelationshipType;
  display_type: BookRelationshipDisplayType;
  display_label: string;
  direction: BookRelationshipDirection;
  note: string;
  related_book: BookRelationshipBookRef;
};

export type BookRelationshipOption = {
  value: BookRelationshipType;
  label: string;
  inverseType: BookRelationshipInverseType;
  inverseLabel: string;
  description: string;
};

export const MAX_BOOK_RELATIONSHIP_NOTE_LENGTH = 200;

export const BOOK_RELATIONSHIP_OPTIONS: readonly BookRelationshipOption[] = [
  {
    value: "contains",
    label: "Contains",
    inverseType: "contained_in",
    inverseLabel: "Contained in",
    description: "This omnibus or collection contains the linked work.",
  },
  {
    value: "companion",
    label: "Companion",
    inverseType: "companion_to",
    inverseLabel: "Companion to",
    description: "Companion volume, guide, or side story.",
  },
  {
    value: "prequel",
    label: "Prequel to",
    inverseType: "sequel_or_follows",
    inverseLabel: "Follows",
    description: "This work is a prequel to the linked work.",
  },
  {
    value: "retelling",
    label: "Retelling",
    inverseType: "retold_by",
    inverseLabel: "Retold by",
    description: "This work retells or reimagines the linked work.",
  },
  {
    value: "adaptation",
    label: "Adaptation",
    inverseType: "adapted_by",
    inverseLabel: "Adapted by",
    description: "This work adapts the linked work.",
  },
  {
    value: "references",
    label: "References",
    inverseType: "referenced_by",
    inverseLabel: "Referenced by",
    description: "This work cites or directly references the linked work.",
  },
] as const;

const INVERSE_MAP: Record<BookRelationshipType, BookRelationshipInverseType> = {
  contains: "contained_in",
  companion: "companion_to",
  prequel: "sequel_or_follows",
  retelling: "retold_by",
  adaptation: "adapted_by",
  references: "referenced_by",
};

const DISPLAY_LABEL_MAP: Record<BookRelationshipDisplayType, string> = {
  contains: "Contains",
  contained_in: "Contained in",
  companion: "Companion",
  companion_to: "Companion to",
  prequel: "Prequel to",
  sequel_or_follows: "Follows",
  retelling: "Retelling",
  retold_by: "Retold by",
  adaptation: "Adaptation",
  adapted_by: "Adapted by",
  references: "References",
  referenced_by: "Referenced by",
};

const POSITIVE_INT_PATTERN = /^[1-9]\d*$/;

export function isBookRelationshipType(
  value: unknown,
): value is BookRelationshipType {
  return (
    typeof value === "string" &&
    Object.prototype.hasOwnProperty.call(INVERSE_MAP, value)
  );
}

export function isBookRelationshipDisplayType(
  value: unknown,
): value is BookRelationshipDisplayType {
  return (
    typeof value === "string" &&
    Object.prototype.hasOwnProperty.call(DISPLAY_LABEL_MAP, value)
  );
}

export function getInverseRelationshipType(
  type: BookRelationshipType,
): BookRelationshipInverseType {
  return INVERSE_MAP[type];
}

export function getRelationshipLabel(
  displayType: BookRelationshipDisplayType,
): string {
  return DISPLAY_LABEL_MAP[displayType] ?? displayType;
}

export function parsePositiveRouteId(
  raw: string | null | undefined,
  label = "ID",
): { ok: true; value: number } | { ok: false; message: string } {
  const trimmed = typeof raw === "string" ? raw.trim() : "";
  if (!POSITIVE_INT_PATTERN.test(trimmed)) {
    return { ok: false, message: `${label} must be a positive integer.` };
  }
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(parsed) || parsed < 1) {
    return { ok: false, message: `${label} must be a positive integer.` };
  }
  return { ok: true, value: parsed };
}

function normalizePositiveId(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    return null;
  }
  return value;
}

export function normalizeBookRef(raw: unknown): BookRelationshipBookRef | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const bookType =
    obj.book_type === "read" || obj.book_type === "candidate"
      ? obj.book_type
      : normalizePositiveId(obj.read_id) !== null
        ? "read"
        : normalizePositiveId(obj.candidate_id) !== null
          ? "candidate"
          : null;
  if (!bookType) return null;

  const candidateId =
    bookType === "candidate" ? normalizePositiveId(obj.candidate_id) : null;
  const readId = bookType === "read" ? normalizePositiveId(obj.read_id) : null;
  if (candidateId === null && readId === null) return null;

  return {
    book_type: bookType,
    candidate_id: candidateId,
    read_id: readId,
    title: typeof obj.title === "string" ? obj.title : "",
    author: typeof obj.author === "string" ? obj.author : "",
    status:
      typeof obj.status === "string"
        ? obj.status
        : bookType === "read"
          ? "read"
          : "",
  };
}

export function normalizeBookRelationship(
  raw: unknown,
): BookRelationshipRecord | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const id = normalizePositiveId(obj.id);
  if (id === null) return null;
  if (!isBookRelationshipType(obj.relationship_type)) return null;

  const source = normalizeBookRef(obj.source);
  const target = normalizeBookRef(obj.target);
  if (!source || !target) return null;

  const relationshipType = obj.relationship_type;
  const inverseType = getInverseRelationshipType(relationshipType);
  const record: BookRelationshipRecord = {
    id,
    relationship_type: relationshipType,
    inverse_type: inverseType,
    note: typeof obj.note === "string" ? obj.note : "",
    created_at: typeof obj.created_at === "string" ? obj.created_at : "",
    updated_at: typeof obj.updated_at === "string" ? obj.updated_at : "",
    source,
    target,
  };

  if (obj.direction === "outgoing" || obj.direction === "incoming") {
    record.direction = obj.direction;
  }
  if (isBookRelationshipDisplayType(obj.display_type)) {
    record.display_type = obj.display_type;
  }
  const relatedBook = normalizeBookRef(obj.related_book);
  if (relatedBook) {
    record.related_book = relatedBook;
  }

  return record;
}

export function normalizeBookRelationships(
  raw: unknown,
): BookRelationshipRecord[] {
  if (!Array.isArray(raw)) return [];
  const result: BookRelationshipRecord[] = [];
  for (const item of raw) {
    const normalized = normalizeBookRelationship(item);
    if (normalized) {
      result.push(normalized);
    }
  }
  return result;
}

export function matchesBookRef(
  ref: BookRelationshipBookRef,
  target: BookRelationshipTarget,
): boolean {
  if (target.kind === "candidate") {
    return ref.book_type === "candidate" && ref.candidate_id === target.id;
  }
  return ref.book_type === "read" && ref.read_id === target.id;
}

export function resolveRelationshipsForBook(
  relationships: readonly BookRelationshipRecord[],
  target: BookRelationshipTarget,
): ResolvedBookRelationship[] {
  const resolved: ResolvedBookRelationship[] = [];
  for (const rel of relationships) {
    if (matchesBookRef(rel.source, target)) {
      resolved.push({
        id: rel.id,
        relationship_type: rel.relationship_type,
        display_type: rel.relationship_type,
        display_label: getRelationshipLabel(rel.relationship_type),
        direction: "outgoing",
        note: rel.note,
        related_book: rel.target,
      });
    } else if (matchesBookRef(rel.target, target)) {
      const displayType = getInverseRelationshipType(rel.relationship_type);
      resolved.push({
        id: rel.id,
        relationship_type: rel.relationship_type,
        display_type: displayType,
        display_label: getRelationshipLabel(displayType),
        direction: "incoming",
        note: rel.note,
        related_book: rel.source,
      });
    }
  }
  return resolved;
}

export function showsBookRelationships(
  activeView: string,
  decisionFilter: string,
): boolean {
  return (
    activeView === "saved" ||
    (activeView === "decisions" && decisionFilter === "read")
  );
}

export function filterLinkableBooks(
  books: readonly LinkableBookOption[],
  currentTarget: BookRelationshipTarget,
  query: string,
  limit = 12,
): LinkableBookOption[] {
  const needle = query.trim().toLowerCase();
  const seen = new Set<string>();
  const matches: LinkableBookOption[] = [];
  for (const book of books) {
    if (book.kind === currentTarget.kind && book.id === currentTarget.id) {
      continue;
    }
    const key = `${book.kind}:${book.id}`;
    if (seen.has(key)) continue;
    seen.add(key);

    if (needle) {
      const haystack = `${book.title} ${book.author}`.toLowerCase();
      if (!haystack.includes(needle)) {
        continue;
      }
    }
    matches.push(book);
    if (matches.length >= limit) break;
  }
  return matches;
}
