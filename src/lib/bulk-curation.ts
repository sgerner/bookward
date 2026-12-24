import {
  MAX_PERSONAL_TAG_LENGTH,
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
  normalizePersonalTag,
  normalizePersonalTags,
  parsePersonalTagsPayload,
} from "./personal-tags.js";

import {
  normalizeCountry,
  normalizeOriginalLanguage,
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "./world-coverage.js";

export const MAX_BULK_CURATION_IDS = 100;

export const BULK_CURATION_IDS_VALIDATION_MESSAGE = `Select between 1 and ${MAX_BULK_CURATION_IDS} books at a time.`;

export type BulkRecommendationItemResult = {
  id: number;
  tags: string[];
  previous_tags: string[];
  original_language?: string | null;
  previous_original_language?: string | null;
  country?: string | null;
  previous_country?: string | null;
  status: string;
  previous_status: string;
  shortlist_position?: number | null;
  previous_shortlist_position?: number | null;
  decision_id: number | null;
  changed: boolean;
  capped_tags: string[];
};

export type BulkRecommendationsEditResponse = {
  updated: number;
  skipped: number;
  capped_count: number;
  items: BulkRecommendationItemResult[];
  decisions: Array<{ id: number; decision_id: number }>;
  positions: Array<{ id: number; shortlist_position: number }>;
  job_id: string | null;
};

export type BulkReadingHistoryItemResult = {
  id: number;
  tags: string[];
  previous_tags: string[];
  exclude_from_recommendations: boolean;
  previous_excluded: boolean;
  original_language?: string | null;
  previous_original_language?: string | null;
  country?: string | null;
  previous_country?: string | null;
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

export type BulkRecommendationRestoreItem = {
  id: number;
  tags: string[];
  original_language?: string | null;
  country?: string | null;
};

export type BulkReadingHistoryRestoreItem = {
  id: number;
  tags?: string[];
  exclude_from_recommendations?: boolean;
  original_language?: string | null;
  country?: string | null;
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

export function parseBulkRecommendationRestoreItems(
  value: unknown,
):
  | { ok: true; value: BulkRecommendationRestoreItem[] }
  | { ok: false; message: string } {
  if (
    !Array.isArray(value) ||
    value.length === 0 ||
    value.length > MAX_BULK_CURATION_IDS
  ) {
    return { ok: false, message: BULK_CURATION_IDS_VALIDATION_MESSAGE };
  }
  const result: BulkRecommendationRestoreItem[] = [];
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
      return { ok: false, message: "Book IDs must be positive integers." };
    }
    const parsedTags = parsePersonalTagsPayload(record.tags ?? []);
    if (!parsedTags.ok) return parsedTags;
    const entry: BulkRecommendationRestoreItem = {
      id: record.id,
      tags: parsedTags.value,
    };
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
    if (seen.has(record.id)) continue;
    seen.add(record.id);
    result.push(entry);
  }
  return { ok: true, value: result };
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
    if (seen.has(record.id)) continue;
    seen.add(record.id);
    result.push(entry);
  }
  return { ok: true, value: result };
}

export function normalizeBulkRecommendationResponse(
  raw: BulkRecommendationsEditResponse,
): BulkRecommendationsEditResponse {
  return {
    updated: Number(raw.updated ?? 0),
    skipped: Number(raw.skipped ?? 0),
    capped_count: Number(raw.capped_count ?? 0),
    items: (raw.items ?? []).map((item) => ({
      ...item,
      tags: normalizePersonalTags(item.tags),
      previous_tags: normalizePersonalTags(item.previous_tags),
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
      capped_tags: normalizePersonalTags(item.capped_tags),
    })),
    decisions: raw.decisions ?? [],
    positions: raw.positions ?? [],
    job_id: raw.job_id ?? null,
  };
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
      capped_tags: normalizePersonalTags(item.capped_tags),
    })),
    job_id: raw.job_id ?? null,
  };
}
