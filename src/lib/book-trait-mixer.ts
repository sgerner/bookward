import {
  formatMoodLabel,
  formatPaceLabel,
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPace,
  type BookPaceFilter,
} from "./mood-pace.js";
import { extractAuthorMatchKeys } from "./muted-authors.js";
import {
  MAX_PUBLICATION_YEAR,
  MIN_PUBLICATION_YEAR,
  matchesBookLength,
  type BookLengthBucket,
} from "./page-state.js";
import { normalizeSettingFacets } from "./setting-facets.js";
import { normalizeOriginalLanguage } from "./world-coverage.js";

export type BookTraitSource = {
  author?: string | null;
  genres?: readonly string[] | null;
  moods?: readonly string[] | null;
  pace?: string | null;
  setting_places?: readonly string[] | null;
  setting_periods?: readonly string[] | null;
  first_publication_year?: number | null;
  page_count?: number | null;
  original_language?: string | null;
};

export type BookEraTrait = {
  start: number;
  end: number;
  label: string;
};

export type NonEmptyBookLengthBucket = Exclude<BookLengthBucket, "">;

export type BookLengthTrait = {
  bucket: NonEmptyBookLengthBucket;
  label: string;
};

export type ExtractedBookTraits = {
  genres: string[];
  moods: BookMood[];
  pace: BookPace | null;
  settingPlaces: string[];
  settingPeriods: string[];
  era: BookEraTrait | null;
  length: BookLengthTrait | null;
  originalLanguage: string | null;
  author: string;
  selectableTraitCount: number;
  hasEnoughTraits: boolean;
};

export type TraitMixerSelection = {
  genres: string[];
  moods: BookMood[];
  pace: BookPaceFilter;
  settingPlace: string;
  settingPeriod: string;
  era: BookEraTrait | null;
  length: BookLengthBucket;
  originalLanguage: string;
  excludeAuthor: boolean;
};

const LENGTH_BUCKET_LABELS: Readonly<Record<NonEmptyBookLengthBucket, string>> = {
  short: "Short (<300 pages)",
  medium: "Medium (300-499 pages)",
  long: "Long (500+ pages)",
};

const LENGTH_BUCKETS: readonly NonEmptyBookLengthBucket[] = [
  "short",
  "medium",
  "long",
];

function normalizeBookGenres(values: readonly string[] | null | undefined): string[] {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of values) {
    if (typeof raw !== "string") continue;
    const cleaned = raw.replace(/\s+/g, " ").trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(cleaned);
  }
  return out;
}

export function derivePublicationEraDecade(
  firstPublicationYear: number | null | undefined,
): BookEraTrait | null {
  if (
    typeof firstPublicationYear !== "number" ||
    !Number.isInteger(firstPublicationYear) ||
    firstPublicationYear < MIN_PUBLICATION_YEAR ||
    firstPublicationYear > MAX_PUBLICATION_YEAR
  ) {
    return null;
  }
  const start = Math.floor(firstPublicationYear / 10) * 10;
  const end = Math.min(start + 9, MAX_PUBLICATION_YEAR);
  return {
    start,
    end,
    label: `${start}s`,
  };
}

export function deriveBookLengthTrait(
  pageCount: number | null | undefined,
): BookLengthTrait | null {
  if (typeof pageCount !== "number" || !Number.isFinite(pageCount) || pageCount <= 0) {
    return null;
  }
  for (const bucket of LENGTH_BUCKETS) {
    if (matchesBookLength(pageCount, bucket)) {
      return {
        bucket,
        label: LENGTH_BUCKET_LABELS[bucket],
      };
    }
  }
  return null;
}

export function extractBookTraits(book: BookTraitSource): ExtractedBookTraits {
  const genres = normalizeBookGenres(book.genres);
  const moods = normalizeMoods(book.moods);
  const pace = normalizePace(book.pace);
  const settingPlaces = normalizeSettingFacets(book.setting_places);
  const settingPeriods = normalizeSettingFacets(book.setting_periods);
  const era = derivePublicationEraDecade(book.first_publication_year);
  const length = deriveBookLengthTrait(book.page_count);
  const originalLanguage = normalizeOriginalLanguage(book.original_language);
  const author = typeof book.author === "string" ? book.author.trim() : "";

  const selectableTraitCount =
    genres.length +
    moods.length +
    (pace ? 1 : 0) +
    settingPlaces.length +
    settingPeriods.length +
    (era ? 1 : 0) +
    (length ? 1 : 0) +
    (originalLanguage ? 1 : 0);

  return {
    genres,
    moods,
    pace,
    settingPlaces,
    settingPeriods,
    era,
    length,
    originalLanguage,
    author,
    selectableTraitCount,
    hasEnoughTraits: selectableTraitCount >= 2,
  };
}

export function createEmptyTraitMixerSelection(): TraitMixerSelection {
  return {
    genres: [],
    moods: [],
    pace: "",
    settingPlace: "",
    settingPeriod: "",
    era: null,
    length: "",
    originalLanguage: "",
    excludeAuthor: false,
  };
}

export function toggleGenreSelection(
  current: readonly string[],
  genre: string,
): string[] {
  const cleaned = genre.replace(/\s+/g, " ").trim();
  if (!cleaned) return [...current];
  const key = cleaned.toLowerCase();
  if (current.some((item) => item.trim().toLowerCase() === key)) {
    return current.filter((item) => item.trim().toLowerCase() !== key);
  }
  return [...current, cleaned];
}

export function toggleMoodSelection(
  current: readonly BookMood[],
  mood: BookMood,
): BookMood[] {
  if (current.includes(mood)) {
    return current.filter((item) => item !== mood);
  }
  return normalizeMoods([...current, mood]);
}

export function toggleSingleTrait<T extends string>(current: T, value: T): T | "" {
  return current.trim().toLowerCase() === value.trim().toLowerCase() ? "" : value;
}

export function countSelectedTraits(selection: TraitMixerSelection): number {
  return (
    selection.genres.length +
    selection.moods.length +
    (selection.pace ? 1 : 0) +
    (selection.settingPlace.trim() ? 1 : 0) +
    (selection.settingPeriod.trim() ? 1 : 0) +
    (selection.era ? 1 : 0) +
    (selection.length ? 1 : 0) +
    (selection.originalLanguage.trim() ? 1 : 0) +
    (selection.excludeAuthor ? 1 : 0)
  );
}

export function matchesExcludedAuthor(
  bookAuthor: string | null | undefined,
  excludedAuthor: string | null | undefined,
): boolean {
  const target = typeof excludedAuthor === "string" ? excludedAuthor.trim() : "";
  const candidate = typeof bookAuthor === "string" ? bookAuthor.trim() : "";
  if (!target || !candidate) return false;
  const targetKeys = extractAuthorMatchKeys(target);
  const candidateKeys = extractAuthorMatchKeys(candidate);
  if (targetKeys.length > 0 && candidateKeys.length > 0) {
    const targetSet = new Set(targetKeys);
    return candidateKeys.some((key) => targetSet.has(key));
  }
  return candidate.toLowerCase() === target.toLowerCase();
}

export function formatTraitMoodLabel(mood: BookMood): string {
  return formatMoodLabel(mood);
}

export function formatTraitPaceLabel(pace: BookPace): string {
  return `${formatPaceLabel(pace)} pace`;
}
