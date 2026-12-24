import { normalizeAudioMinutes } from "./audio-duration.js";
import { normalizeBookFormat, type BookFormat } from "./book-format.js";
import { normalizeMoods, normalizePace } from "./mood-pace.js";
import { normalizeCountry, normalizeOriginalLanguage } from "./world-coverage.js";

export const MISSING_METADATA_FIELDS = [
  "page_count",
  "audio_minutes",
  "cover_url",
  "isbn",
  "genres",
  "original_language",
  "country",
  "moods",
  "pace",
] as const;

export type MissingMetadataField = (typeof MISSING_METADATA_FIELDS)[number];
export type MissingMetadataFilter = "" | "any" | MissingMetadataField;

export type MissingMetadataFieldOption = {
  readonly field: MissingMetadataField;
  readonly label: string;
  readonly shortLabel: string;
};

export const MISSING_METADATA_FIELD_OPTIONS: readonly MissingMetadataFieldOption[] =
  [
    { field: "page_count", label: "Missing pages", shortLabel: "Pages" },
    { field: "audio_minutes", label: "Missing audio", shortLabel: "Audio" },
    { field: "cover_url", label: "Missing cover", shortLabel: "Cover" },
    { field: "isbn", label: "Missing ISBN", shortLabel: "ISBN" },
    { field: "genres", label: "Missing genres", shortLabel: "Genres" },
    {
      field: "original_language",
      label: "Missing language",
      shortLabel: "Language",
    },
    { field: "country", label: "Missing country", shortLabel: "Country" },
    { field: "moods", label: "Missing moods", shortLabel: "Moods" },
    { field: "pace", label: "Missing pace", shortLabel: "Pace" },
  ] as const;

export type MetadataCompletenessSourceItem = {
  page_count?: number | null;
  audio_minutes?: number | null;
  book_format?: BookFormat | string | null;
  cover_url?: string | null;
  isbn?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  genres?: readonly string[] | null;
  original_language?: string | null;
  country?: string | null;
  moods?: readonly string[] | null;
  pace?: string | null;
};

export type MetadataCompletenessSummary = {
  totalBooks: number;
  incompleteCount: number;
  completeCount: number;
  counts: Record<MissingMetadataField, number>;
  hasAnyMissing: boolean;
};

function hasNonEmptyString(value: unknown): boolean {
  return typeof value === "string" && value.trim().length > 0;
}

function hasValidPageCount(value: unknown): boolean {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

export function isMetadataFieldMissing(
  item: MetadataCompletenessSourceItem,
  field: MissingMetadataField,
): boolean {
  switch (field) {
    case "page_count":
      return !hasValidPageCount(item.page_count);
    case "audio_minutes":
      if (normalizeBookFormat(item.book_format) !== "audiobook") {
        return false;
      }
      return normalizeAudioMinutes(item.audio_minutes) === null;
    case "cover_url":
      return !hasNonEmptyString(item.cover_url);
    case "isbn":
      return !(
        hasNonEmptyString(item.isbn) ||
        hasNonEmptyString(item.isbn13) ||
        hasNonEmptyString(item.isbn10)
      );
    case "genres":
      return (
        !Array.isArray(item.genres) ||
        !item.genres.some((genre) => hasNonEmptyString(genre))
      );
    case "original_language":
      return normalizeOriginalLanguage(item.original_language) === null;
    case "country":
      return normalizeCountry(item.country) === null;
    case "moods":
      return normalizeMoods(item.moods).length === 0;
    case "pace":
      return normalizePace(item.pace) === null;
  }
}

export function getMissingMetadataFields(
  item: MetadataCompletenessSourceItem,
): MissingMetadataField[] {
  const missing: MissingMetadataField[] = [];
  for (const field of MISSING_METADATA_FIELDS) {
    if (isMetadataFieldMissing(item, field)) {
      missing.push(field);
    }
  }
  return missing;
}

export function matchesMissingMetadataFilter(
  item: MetadataCompletenessSourceItem,
  filter: MissingMetadataFilter,
): boolean {
  if (!filter) return true;
  if (filter === "any") {
    return getMissingMetadataFields(item).length > 0;
  }
  return isMetadataFieldMissing(item, filter);
}

export function computeMetadataCompletenessSummary(
  items: readonly MetadataCompletenessSourceItem[],
): MetadataCompletenessSummary {
  const counts: Record<MissingMetadataField, number> = {
    page_count: 0,
    audio_minutes: 0,
    cover_url: 0,
    isbn: 0,
    genres: 0,
    original_language: 0,
    country: 0,
    moods: 0,
    pace: 0,
  };
  let incompleteCount = 0;

  for (const item of items) {
    let anyMissing = false;
    for (const field of MISSING_METADATA_FIELDS) {
      if (isMetadataFieldMissing(item, field)) {
        counts[field] += 1;
        anyMissing = true;
      }
    }
    if (anyMissing) {
      incompleteCount += 1;
    }
  }

  const totalBooks = items.length;
  return {
    totalBooks,
    incompleteCount,
    completeCount: totalBooks - incompleteCount,
    counts,
    hasAnyMissing: incompleteCount > 0,
  };
}
