import type { BookCopy } from "./book-copies.js";
import type { ShelfAcquisitionMetadata } from "./shelf-acquisition.js";

export type MetadataTaxonomyField =
  | "publisher"
  | "imprint"
  | "series"
  | "narrator"
  | "translator"
  | "acquisition_source";

export type MetadataTaxonomySort =
  | "most-books"
  | "alphabetical"
  | "least-books";

export type MetadataTaxonomyCategoryConfig = {
  field: MetadataTaxonomyField;
  label: string;
  singularLabel: string;
  pluralLabel: string;
  description: string;
  maxLength: number;
  emptyHint: string;
};

export const METADATA_TAXONOMY_CATEGORIES: readonly MetadataTaxonomyCategoryConfig[] =
  [
    {
      field: "publisher",
      label: "Publishers",
      singularLabel: "Publisher",
      pluralLabel: "publishers",
      description:
        "Normalize publisher spellings across your reading history and shortlist.",
      maxLength: 300,
      emptyHint:
        "No publishers recorded yet. Import books or add a publisher on any book detail panel.",
    },
    {
      field: "imprint",
      label: "Imprints",
      singularLabel: "Imprint",
      pluralLabel: "imprints",
      description:
        "Consolidate imprint labels across your reading history and shortlist.",
      maxLength: 300,
      emptyHint:
        "No imprints recorded yet. Import books or add an imprint on any book detail panel.",
    },
    {
      field: "series",
      label: "Series",
      singularLabel: "Series",
      pluralLabel: "series",
      description:
        "Align series tags, held series, and series notes under one consistent name.",
      maxLength: 120,
      emptyHint:
        "No series recorded yet. Series appear here from series tags, held series, or series notes.",
    },
    {
      field: "narrator",
      label: "Narrators",
      singularLabel: "Narrator",
      pluralLabel: "narrators",
      description:
        "Fix audiobook narrator typos across books, reread completions, and narrator notes.",
      maxLength: 300,
      emptyHint:
        "No narrators recorded yet. Add a narrator to any audiobook in your library.",
    },
    {
      field: "translator",
      label: "Translators",
      singularLabel: "Translator",
      pluralLabel: "translators",
      description:
        "Unify translator credits across books and translator notes.",
      maxLength: 300,
      emptyHint:
        "No translators recorded yet. Add a translator to any translated edition in your library.",
    },
    {
      field: "acquisition_source",
      label: "Acquisition sources",
      singularLabel: "Acquisition source",
      pluralLabel: "acquisition sources",
      description:
        "Clean up bookstore, library, and gift sources across books, copies, and saved views.",
      maxLength: 120,
      emptyHint:
        "No acquisition sources recorded yet. Record where you acquired a book or copy to manage sources here.",
    },
  ] as const;

const CATEGORY_MAP = new Map<MetadataTaxonomyField, MetadataTaxonomyCategoryConfig>(
  METADATA_TAXONOMY_CATEGORIES.map((item) => [item.field, item]),
);

const CONTROL_CHAR_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;
const SERIES_PREFIX_RE = /^series\s*:\s*/i;

export type MetadataTaxonomyEntry = {
  value: string;
  read_count: number;
  shortlist_count: number;
  candidate_count: number;
  copy_count: number;
  completion_count: number;
  entity_note_count: number;
  held_series_count: number;
  muted_series_count?: number;
  preset_count: number;
  book_count: number;
  total_count: number;
};

export type MetadataTaxonomySummaryResponse = {
  field: MetadataTaxonomyField;
  max_length: number;
  values: MetadataTaxonomyEntry[];
};

export type MetadataTaxonomyRenameResult = {
  field: MetadataTaxonomyField;
  from_value: string;
  to_value: string;
  merged: boolean;
  updated_reads: number;
  updated_candidates: number;
  updated_shortlist: number;
  updated_copies: number;
  updated_completions: number;
  updated_entity_notes: number;
  updated_held_series: number;
  updated_muted_series?: number;
  updated_presets: number;
  total_updated: number;
  saved_filter_presets?: unknown[];
  held_series?: { key: string; name: string; author_keys?: string[]; created_at?: string }[];
  muted_series?: {
    key: string;
    name: string;
    author_keys?: string[];
    mode?: "hide" | "label";
    label_text?: string;
  }[];
  values: MetadataTaxonomyEntry[];
};

export function getTaxonomyCategoryConfig(
  field: MetadataTaxonomyField,
): MetadataTaxonomyCategoryConfig {
  return CATEGORY_MAP.get(field) ?? METADATA_TAXONOMY_CATEGORIES[0];
}

export function parseTaxonomyField(
  raw: unknown,
): { ok: true; value: MetadataTaxonomyField } | { ok: false; message: string } {
  if (typeof raw !== "string") {
    return {
      ok: false,
      message:
        "Choose one of: publisher, imprint, series, narrator, translator, or acquisition_source.",
    };
  }
  const cleaned = raw.trim().toLowerCase() as MetadataTaxonomyField;
  if (!CATEGORY_MAP.has(cleaned)) {
    return {
      ok: false,
      message:
        "Choose one of: publisher, imprint, series, narrator, translator, or acquisition_source.",
    };
  }
  return { ok: true, value: cleaned };
}

export function normalizeTaxonomyValue(
  field: MetadataTaxonomyField,
  raw: string,
): string {
  const withoutControl = raw.replace(CONTROL_CHAR_RE, "");
  const withoutPrefix =
    field === "series"
      ? withoutControl.replace(SERIES_PREFIX_RE, "")
      : withoutControl;
  return withoutPrefix.replace(/\s+/g, " ").trim();
}

export function parseTaxonomyValuePayload(
  field: MetadataTaxonomyField,
  value: unknown,
  emptyMessage: string,
): { ok: true; value: string } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: emptyMessage };
  }
  const cleaned = normalizeTaxonomyValue(field, value);
  if (!cleaned) {
    return { ok: false, message: emptyMessage };
  }
  const config = getTaxonomyCategoryConfig(field);
  if (cleaned.length > config.maxLength) {
    return {
      ok: false,
      message: `${config.singularLabel} must be ${config.maxLength} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

const toNonNegativeInt = (raw: unknown): number => {
  const num = Number(raw);
  return Number.isFinite(num) && num > 0 ? Math.trunc(num) : 0;
};

export function normalizeMetadataTaxonomySummaries(
  raw: unknown,
): MetadataTaxonomyEntry[] {
  if (!Array.isArray(raw)) return [];
  const entries: MetadataTaxonomyEntry[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const record = item as Record<string, unknown>;
    const rawValue = typeof record.value === "string" ? record.value.trim() : "";
    if (!rawValue) continue;
    const key = rawValue.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    const readCount = toNonNegativeInt(record.read_count);
    const shortlistCount = toNonNegativeInt(record.shortlist_count);
    const candidateCount = toNonNegativeInt(record.candidate_count);
    const copyCount = toNonNegativeInt(record.copy_count);
    const completionCount = toNonNegativeInt(record.completion_count);
    const entityNoteCount = toNonNegativeInt(record.entity_note_count);
    const heldSeriesCount = toNonNegativeInt(record.held_series_count);
    const mutedSeriesCount = toNonNegativeInt(record.muted_series_count);
    const presetCount = toNonNegativeInt(record.preset_count);
    const bookCount =
      record.book_count !== undefined
        ? toNonNegativeInt(record.book_count)
        : readCount + candidateCount;
    const totalCount =
      record.total_count !== undefined
        ? toNonNegativeInt(record.total_count)
        : readCount +
          candidateCount +
          copyCount +
          completionCount +
          entityNoteCount +
          heldSeriesCount +
          mutedSeriesCount +
          presetCount;
    entries.push({
      value: rawValue,
      read_count: readCount,
      shortlist_count: shortlistCount,
      candidate_count: candidateCount,
      copy_count: copyCount,
      completion_count: completionCount,
      entity_note_count: entityNoteCount,
      held_series_count: heldSeriesCount,
      muted_series_count: mutedSeriesCount,
      preset_count: presetCount,
      book_count: bookCount,
      total_count: totalCount,
    });
  }
  return entries;
}

export function filterAndSortTaxonomyEntries(
  entries: readonly MetadataTaxonomyEntry[],
  query: string,
  sort: MetadataTaxonomySort,
): MetadataTaxonomyEntry[] {
  const normalizedQuery = query.trim().toLowerCase();
  const filtered = normalizedQuery
    ? entries.filter((entry) =>
        entry.value.toLowerCase().includes(normalizedQuery),
      )
    : entries.slice();

  filtered.sort((left, right) => {
    if (sort === "alphabetical") {
      return (
        left.value.localeCompare(right.value, undefined, {
          sensitivity: "base",
        }) || right.book_count - left.book_count
      );
    }
    if (sort === "least-books") {
      return (
        left.book_count - right.book_count ||
        left.total_count - right.total_count ||
        left.value.localeCompare(right.value, undefined, {
          sensitivity: "base",
        })
      );
    }
    return (
      right.book_count - left.book_count ||
      right.total_count - left.total_count ||
      left.value.localeCompare(right.value, undefined, { sensitivity: "base" })
    );
  });
  return filtered;
}

export function findTaxonomyMergeTarget(
  entries: readonly MetadataTaxonomyEntry[],
  field: MetadataTaxonomyField,
  sourceValue: string,
  draftValue: string,
): MetadataTaxonomyEntry | null {
  const cleanedDraft = normalizeTaxonomyValue(field, draftValue);
  if (!cleanedDraft) return null;
  const sourceKey = sourceValue.toLowerCase();
  const targetKey = cleanedDraft.toLowerCase();
  if (sourceKey === targetKey) return null;
  return (
    entries.find((entry) => entry.value.toLowerCase() === targetKey) ?? null
  );
}

const pluralize = (count: number, singular: string, plural = `${singular}s`) =>
  `${count} ${count === 1 ? singular : plural}`;

export function formatTaxonomyUsageCounts(entry: MetadataTaxonomyEntry): string {
  const parts: string[] = [];
  if (entry.read_count > 0) {
    parts.push(pluralize(entry.read_count, "read"));
  }
  if (entry.candidate_count > 0) {
    parts.push(pluralize(entry.candidate_count, "catalog book"));
  }
  if (entry.copy_count > 0) {
    parts.push(pluralize(entry.copy_count, "copy", "copies"));
  }
  if (entry.completion_count > 0) {
    parts.push(pluralize(entry.completion_count, "completion"));
  }
  if (entry.held_series_count > 0) {
    parts.push(pluralize(entry.held_series_count, "held series", "held series"));
  }
  if ((entry.muted_series_count ?? 0) > 0) {
    parts.push(
      pluralize(entry.muted_series_count ?? 0, "muted series", "muted series"),
    );
  }
  if (entry.entity_note_count > 0) {
    parts.push(pluralize(entry.entity_note_count, "note"));
  }
  if (entry.preset_count > 0) {
    parts.push(pluralize(entry.preset_count, "saved view"));
  }
  return parts.length > 0 ? parts.join(" · ") : "0 records";
}

export function formatTaxonomyImpactList(entry: MetadataTaxonomyEntry): string {
  const parts: string[] = [];
  if (entry.read_count > 0) {
    parts.push(pluralize(entry.read_count, "read"));
  }
  if (entry.candidate_count > 0) {
    parts.push(pluralize(entry.candidate_count, "catalog book"));
  }
  if (entry.copy_count > 0) {
    parts.push(pluralize(entry.copy_count, "copy", "copies"));
  }
  if (entry.completion_count > 0) {
    parts.push(pluralize(entry.completion_count, "reread completion"));
  }
  if (entry.held_series_count > 0) {
    parts.push(pluralize(entry.held_series_count, "held series", "held series"));
  }
  if ((entry.muted_series_count ?? 0) > 0) {
    parts.push(
      pluralize(entry.muted_series_count ?? 0, "muted series", "muted series"),
    );
  }
  if (entry.entity_note_count > 0) {
    parts.push(pluralize(entry.entity_note_count, "entity note"));
  }
  if (entry.preset_count > 0) {
    parts.push(pluralize(entry.preset_count, "saved view"));
  }
  if (parts.length === 0) return "0 records";
  if (parts.length === 1) return parts[0];
  if (parts.length === 2) return `${parts[0]} and ${parts[1]}`;
  return `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}`;
}

export function formatTaxonomyRenameSummary(
  result: MetadataTaxonomyRenameResult,
): string {
  const action = result.merged
    ? `Merged "${result.from_value}" into "${result.to_value}"`
    : `Renamed "${result.from_value}" to "${result.to_value}"`;
  const parts: string[] = [];
  if (result.updated_reads > 0) {
    parts.push(pluralize(result.updated_reads, "read"));
  }
  if (result.updated_candidates > 0) {
    parts.push(pluralize(result.updated_candidates, "catalog book"));
  }
  if (result.updated_copies > 0) {
    parts.push(pluralize(result.updated_copies, "copy", "copies"));
  }
  if (result.updated_completions > 0) {
    parts.push(pluralize(result.updated_completions, "completion"));
  }
  if (result.updated_held_series > 0) {
    parts.push(
      pluralize(result.updated_held_series, "held series", "held series"),
    );
  }
  if ((result.updated_muted_series ?? 0) > 0) {
    parts.push(
      pluralize(
        result.updated_muted_series ?? 0,
        "muted series",
        "muted series",
      ),
    );
  }
  if (result.updated_entity_notes > 0) {
    parts.push(pluralize(result.updated_entity_notes, "entity note"));
  }
  if (result.updated_presets > 0) {
    parts.push(pluralize(result.updated_presets, "saved view"));
  }
  if (parts.length === 0) {
    return `${action}.`;
  }
  const detail =
    parts.length === 1
      ? parts[0]
      : parts.length === 2
        ? `${parts[0]} and ${parts[1]}`
        : `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}`;
  return `${action} (${detail} updated).`;
}

export function rewriteTaxonomyFilterValue(
  currentValue: string,
  fromValue: string,
  toValue: string,
): string {
  const fromKey = fromValue.trim().toLowerCase();
  if (!fromKey) return currentValue;
  if (
    currentValue.trim().toLowerCase() === fromKey &&
    currentValue !== toValue
  ) {
    return toValue;
  }
  return currentValue;
}

export function rewriteNullableStringOverrides(
  overrides: Record<number, string | null>,
  fromValue: string,
  toValue: string,
): Record<number, string | null> {
  const fromKey = fromValue.trim().toLowerCase();
  if (!fromKey) return overrides;
  const entries = Object.entries(overrides);
  if (entries.length === 0) return overrides;

  let changed = false;
  const next: Record<number, string | null> = {};
  for (const [key, value] of entries) {
    const id = Number(key);
    if (
      typeof value === "string" &&
      value.trim().toLowerCase() === fromKey &&
      value !== toValue
    ) {
      next[id] = toValue;
      changed = true;
    } else {
      next[id] = value;
    }
  }
  return changed ? next : overrides;
}

export function rewriteShelfAcquisitionOverrides(
  overrides: Record<number, Partial<ShelfAcquisitionMetadata>>,
  fromValue: string,
  toValue: string,
): Record<number, Partial<ShelfAcquisitionMetadata>> {
  const fromKey = fromValue.trim().toLowerCase();
  if (!fromKey) return overrides;
  const entries = Object.entries(overrides);
  if (entries.length === 0) return overrides;

  let changed = false;
  const next: Record<number, Partial<ShelfAcquisitionMetadata>> = {};
  for (const [key, value] of entries) {
    const id = Number(key);
    const current = value?.acquisition_source;
    if (
      typeof current === "string" &&
      current.trim().toLowerCase() === fromKey &&
      current !== toValue
    ) {
      next[id] = { ...value, acquisition_source: toValue };
      changed = true;
    } else {
      next[id] = value;
    }
  }
  return changed ? next : overrides;
}

export function rewriteBookCopiesAcquisitionSource<
  T extends Pick<BookCopy, "acquisition_source">,
>(copies: readonly T[], fromValue: string, toValue: string): T[] {
  const fromKey = fromValue.trim().toLowerCase();
  if (!fromKey || copies.length === 0) return copies as T[];

  let changed = false;
  const next = copies.map((copy) => {
    const current = copy.acquisition_source;
    if (
      typeof current === "string" &&
      current.trim().toLowerCase() === fromKey &&
      current !== toValue
    ) {
      changed = true;
      return { ...copy, acquisition_source: toValue };
    }
    return copy;
  });
  return changed ? next : (copies as T[]);
}

export function rewriteBookCopyOverrides(
  overrides: Record<number, BookCopy[]>,
  fromValue: string,
  toValue: string,
): Record<number, BookCopy[]> {
  const fromKey = fromValue.trim().toLowerCase();
  if (!fromKey) return overrides;
  const entries = Object.entries(overrides);
  if (entries.length === 0) return overrides;

  let changed = false;
  const next: Record<number, BookCopy[]> = {};
  for (const [key, copies] of entries) {
    const id = Number(key);
    const updatedCopies = rewriteBookCopiesAcquisitionSource(
      copies,
      fromValue,
      toValue,
    );
    if (updatedCopies !== copies) {
      changed = true;
    }
    next[id] = updatedCopies;
  }
  return changed ? next : overrides;
}
