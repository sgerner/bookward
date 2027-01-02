import {
  MAX_PERSONAL_TAG_LENGTH,
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
  normalizePersonalTag,
  normalizePersonalTags,
  parsePersonalTagsPayload,
} from "./personal-tags.js";

import {
  type BookFormat,
  normalizeBookFormat,
  parseBookFormatPayload,
} from "./book-format.js";

import {
  normalizeCountry,
  normalizeOriginalLanguage,
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "./world-coverage.js";

import {
  normalizeShelfLocation,
  parseShelfLocationPayload,
} from "./shelf-acquisition.js";

export const MAX_BULK_CURATION_IDS = 100;

export const BULK_CURATION_IDS_VALIDATION_MESSAGE = `Select between 1 and ${MAX_BULK_CURATION_IDS} books at a time.`;

export type BulkReadingHistoryItemResult = {
  id: number;
  tags: string[];
  previous_tags: string[];
  exclude_from_recommendations: boolean;
  previous_excluded: boolean;
  is_favorite?: boolean;
  previous_favorite?: boolean;
  original_language?: string | null;
  previous_original_language?: string | null;
  country?: string | null;
  previous_country?: string | null;
  shelf_location?: string | null;
  previous_shelf_location?: string | null;
  source: string;
  changed: boolean;
  capped_tags: string[];
};

export type BulkReadingHistoryEditResponse = {
  updated: number;
  skipped: number;
  capped_count: number;
  exclusion_changed_count: number;
  items: BulkReadingHistoryItemResult[];
  job_id: string | null;
};

export type BulkReadingHistoryRestoreItem = {
  id: number;
  tags?: string[];
  exclude_from_recommendations?: boolean;
  is_favorite?: boolean;
  original_language?: string | null;
  country?: string | null;
  shelf_location?: string | null;
};

export function parseBulkTagInput(raw: string): {
  ok: true;
  tags: string[];
} | {
  ok: false;
  message: string;
} {
  const parts = raw
    .split(/[,\n]/)
    .map((part) => normalizePersonalTag(part))
    .filter(Boolean);
  if (!parts.length) {
    return { ok: false, message: "Enter at least one tag." };
  }
  const normalized: string[] = [];
  const seen = new Set<string>();
  for (const part of parts) {
    if (part.length > MAX_PERSONAL_TAG_LENGTH) {
      return { ok: false, message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE };
    }
    const key = part.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    normalized.push(part);
  }
  return { ok: true, tags: normalized };
}

export function parseBulkPositiveIds(
  value: unknown,
): { ok: true; value: number[] } | { ok: false; message: string } {
  if (!Array.isArray(value)) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  if (value.length === 0 || value.length > MAX_BULK_CURATION_IDS) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  const unique: number[] = [];
  const seen = new Set<number>();
  for (const item of value) {
    if (typeof item !== "number" || !Number.isInteger(item) || item <= 0) {
      return { ok: false, message: "Book IDs must be positive integers." };
    }
    if (seen.has(item)) continue;
    seen.add(item);
    unique.push(item);
  }
  if (unique.length === 0 || unique.length > MAX_BULK_CURATION_IDS) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  return { ok: true, value: unique };
}

export function parseBulkTagDeltaPayload(
  value: unknown,
): { ok: true; value: string[] } | { ok: false; message: string } {
  if (value === undefined || value === null) {
    return { ok: true, value: [] };
  }
  if (!Array.isArray(value)) {
    return { ok: false, message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE };
  }
  return parsePersonalTagsPayload(value);
}

export function parseBulkReadingHistoryRestoreItems(
  value: unknown,
):
  | { ok: true; value: BulkReadingHistoryRestoreItem[] }
  | { ok: false; message: string } {
  if (
    !Array.isArray(value) ||
    value.length === 0 ||
    value.length > MAX_BULK_CURATION_IDS
  ) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  const result: BulkReadingHistoryRestoreItem[] = [];
  const seen = new Set<number>();
  for (const raw of value) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return { ok: false, message: "Invalid restore_items entry." };
    }
    const record = raw as Record<string, unknown>;
    if (
      typeof record.id !== "number" ||
      !Number.isInteger(record.id) ||
      record.id <= 0
    ) {
      return { ok: false, message: "Read IDs must be positive integers." };
    }
    const entry: BulkReadingHistoryRestoreItem = { id: record.id };
    if (record.tags !== undefined && record.tags !== null) {
      const parsedTags = parsePersonalTagsPayload(record.tags);
      if (!parsedTags.ok) return parsedTags;
      entry.tags = parsedTags.value;
    }
    if (
      record.exclude_from_recommendations !== undefined &&
      record.exclude_from_recommendations !== null
    ) {
      if (typeof record.exclude_from_recommendations !== "boolean") {
        return {
          ok: false,
          message: "exclude_from_recommendations must be a boolean.",
        };
      }
      entry.exclude_from_recommendations = record.exclude_from_recommendations;
    }
    if (record.is_favorite !== undefined && record.is_favorite !== null) {
      if (typeof record.is_favorite !== "boolean") {
        return {
          ok: false,
          message: "is_favorite must be a boolean.",
        };
      }
      entry.is_favorite = record.is_favorite;
    }
    if (Object.prototype.hasOwnProperty.call(record, "original_language")) {
      const parsedLang = parseOriginalLanguagePayload(record.original_language);
      if (!parsedLang.ok) return parsedLang;
      entry.original_language = parsedLang.value;
    }
    if (Object.prototype.hasOwnProperty.call(record, "country")) {
      const parsedCountry = parseCountryPayload(record.country);
      if (!parsedCountry.ok) return parsedCountry;
      entry.country = parsedCountry.value;
    }
    if (Object.prototype.hasOwnProperty.call(record, "shelf_location")) {
      const parsedShelf = parseShelfLocationPayload(record.shelf_location);
      if (!parsedShelf.ok) return parsedShelf;
      entry.shelf_location = parsedShelf.value;
    }
    if (seen.has(record.id)) continue;
    seen.add(record.id);
    result.push(entry);
  }
  return { ok: true, value: result };
}

export function pruneBulkSelectionToVisible(
  selectedIds: ReadonlySet<number>,
  visibleItems: ReadonlyArray<{ id: number }>,
): Set<number> | null {
  if (selectedIds.size === 0) return null;
  const next = new Set<number>();
  for (const item of visibleItems) {
    if (selectedIds.has(item.id)) {
      next.add(item.id);
    }
  }
  return next.size === selectedIds.size ? null : next;
}

export function normalizeBulkReadingHistoryResponse(
  raw: BulkReadingHistoryEditResponse,
): BulkReadingHistoryEditResponse {
  return {
    updated: Number(raw.updated ?? 0),
    skipped: Number(raw.skipped ?? 0),
    capped_count: Number(raw.capped_count ?? 0),
    exclusion_changed_count: Number(raw.exclusion_changed_count ?? 0),
    items: (raw.items ?? []).map((item) => ({
      ...item,
      tags: normalizePersonalTags(item.tags),
      previous_tags: normalizePersonalTags(item.previous_tags),
      exclude_from_recommendations: Boolean(item.exclude_from_recommendations),
      previous_excluded: Boolean(item.previous_excluded),
      ...(item.is_favorite !== undefined
        ? { is_favorite: Boolean(item.is_favorite) }
        : {}),
      ...(item.previous_favorite !== undefined
        ? { previous_favorite: Boolean(item.previous_favorite) }
        : {}),
      ...(item.original_language !== undefined
        ? { original_language: normalizeOriginalLanguage(item.original_language) }
        : {}),
      ...(item.previous_original_language !== undefined
        ? {
            previous_original_language: normalizeOriginalLanguage(
              item.previous_original_language,
            ),
          }
        : {}),
      ...(item.country !== undefined
        ? { country: normalizeCountry(item.country) }
        : {}),
      ...(item.previous_country !== undefined
        ? { previous_country: normalizeCountry(item.previous_country) }
        : {}),
      ...(item.shelf_location !== undefined
        ? { shelf_location: normalizeShelfLocation(item.shelf_location) }
        : {}),
      ...(item.previous_shelf_location !== undefined
        ? {
            previous_shelf_location: normalizeShelfLocation(
              item.previous_shelf_location,
            ),
          }
        : {}),
      capped_tags: normalizePersonalTags(item.capped_tags),
    })),
    job_id: raw.job_id ?? null,
  };
}

export type BulkCandidateItemResult = {
  id: number;
  status: string;
  tags: string[];
  previous_tags: string[];
  owned: boolean;
  previous_owned: boolean;
  book_format: BookFormat | null;
  previous_book_format: BookFormat | null;
  shelf_location?: string | null;
  previous_shelf_location?: string | null;
  added_to_list_id: number | null;
  removed_from_list_id: number | null;
  changed: boolean;
  capped_tags: string[];
};

export type BulkCandidateEditResponse = {
  updated: number;
  skipped: number;
  capped_count: number;
  list_added_count: number;
  list_skipped_existing_count: number;
  list_removed_count: number;
  items: BulkCandidateItemResult[];
  job_id: string | null;
};

export type BulkCandidateRestoreItem = {
  id: number;
  tags?: string[];
  owned?: boolean;
  book_format?: BookFormat | null;
  shelf_location?: string | null;
  remove_from_list_id?: number | null;
};

export function parseBulkCandidateRestoreItems(
  value: unknown,
):
  | { ok: true; value: BulkCandidateRestoreItem[] }
  | { ok: false; message: string } {
  if (
    !Array.isArray(value) ||
    value.length === 0 ||
    value.length > MAX_BULK_CURATION_IDS
  ) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  const result: BulkCandidateRestoreItem[] = [];
  const seen = new Set<number>();
  for (const raw of value) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return { ok: false, message: "Invalid restore_items entry." };
    }
    const record = raw as Record<string, unknown>;
    if (
      typeof record.id !== "number" ||
      !Number.isInteger(record.id) ||
      record.id <= 0
    ) {
      return { ok: false, message: "Candidate IDs must be positive integers." };
    }
    const entry: BulkCandidateRestoreItem = { id: record.id };
    if (record.tags !== undefined && record.tags !== null) {
      const parsedTags = parsePersonalTagsPayload(record.tags);
      if (!parsedTags.ok) return parsedTags;
      entry.tags = parsedTags.value;
    }
    if (record.owned !== undefined && record.owned !== null) {
      if (typeof record.owned !== "boolean") {
        return { ok: false, message: "owned must be a boolean." };
      }
      entry.owned = record.owned;
    }
    if (Object.prototype.hasOwnProperty.call(record, "book_format")) {
      const parsedFormat = parseBookFormatPayload(record.book_format);
      if (!parsedFormat.ok) return parsedFormat;
      entry.book_format = parsedFormat.value;
    }
    if (Object.prototype.hasOwnProperty.call(record, "shelf_location")) {
      const parsedShelf = parseShelfLocationPayload(record.shelf_location);
      if (!parsedShelf.ok) return parsedShelf;
      entry.shelf_location = parsedShelf.value;
    }
    if (
      record.remove_from_list_id !== undefined &&
      record.remove_from_list_id !== null
    ) {
      if (
        typeof record.remove_from_list_id !== "number" ||
        !Number.isInteger(record.remove_from_list_id) ||
        record.remove_from_list_id <= 0
      ) {
        return {
          ok: false,
          message: "remove_from_list_id must be a positive integer.",
        };
      }
      entry.remove_from_list_id = record.remove_from_list_id;
    }
    if (seen.has(record.id)) continue;
    seen.add(record.id);
    result.push(entry);
  }
  return { ok: true, value: result };
}

export function normalizeBulkCandidateEditResponse(
  raw: BulkCandidateEditResponse,
): BulkCandidateEditResponse {
  return {
    updated: Number(raw.updated ?? 0),
    skipped: Number(raw.skipped ?? 0),
    capped_count: Number(raw.capped_count ?? 0),
    list_added_count: Number(raw.list_added_count ?? 0),
    list_skipped_existing_count: Number(raw.list_skipped_existing_count ?? 0),
    list_removed_count: Number(raw.list_removed_count ?? 0),
    items: (raw.items ?? []).map((item) => ({
      ...item,
      status: typeof item.status === "string" ? item.status : "",
      tags: normalizePersonalTags(item.tags),
      previous_tags: normalizePersonalTags(item.previous_tags),
      owned: Boolean(item.owned),
      previous_owned: Boolean(item.previous_owned),
      book_format: normalizeBookFormat(item.book_format),
      previous_book_format: normalizeBookFormat(item.previous_book_format),
      ...(item.shelf_location !== undefined
        ? { shelf_location: normalizeShelfLocation(item.shelf_location) }
        : {}),
      ...(item.previous_shelf_location !== undefined
        ? {
            previous_shelf_location: normalizeShelfLocation(
              item.previous_shelf_location,
            ),
          }
        : {}),
      added_to_list_id:
        typeof item.added_to_list_id === "number" &&
        Number.isInteger(item.added_to_list_id) &&
        item.added_to_list_id > 0
          ? item.added_to_list_id
          : null,
      removed_from_list_id:
        typeof item.removed_from_list_id === "number" &&
        Number.isInteger(item.removed_from_list_id) &&
        item.removed_from_list_id > 0
          ? item.removed_from_list_id
          : null,
      changed: Boolean(item.changed),
      capped_tags: normalizePersonalTags(item.capped_tags),
    })),
    job_id: raw.job_id ?? null,
  };
}
