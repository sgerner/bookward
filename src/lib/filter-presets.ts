import {
  MAX_EXCLUDE_GENRES,
  MAX_EXCLUDE_GENRE_LENGTH,
  MAX_INCLUDE_GENRES,
  normalizeBookLength,
  normalizeExcludeGenres,
  normalizeIncludeGenres,
  normalizePublicationYearBounds,
  readAuthorFamiliarity,
  readReleaseStatus,
  readSearchMode,
  readSeriesMode,
  type AuthorFamiliarity,
  type BookLengthBucket,
  type ReadingHistorySort,
  type ReleaseStatus,
  type SearchMode,
  type SeriesMode,
} from "./page-state.js";
import {
  normalizeBookFormatFilter,
  type BookFormatFilter,
} from "./book-format.js";
import {
  MAX_AWARD_NAME_LENGTH,
  normalizeHonorLevelFilter,
  type HonorLevelFilter,
} from "./book-awards.js";
import {
  normalizeDiscoverSort,
  normalizeShortlistSort,
  type DiscoverSort,
  type ShortlistSort,
} from "./shortlist-picker.js";
import {
  normalizePersonalTag,
  normalizePersonalTagFilterLists,
} from "./personal-tags.js";
import {
  MISSING_METADATA_FIELDS,
  type MissingMetadataFilter,
} from "./metadata-completeness.js";
import {
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPaceFilter,
} from "./mood-pace.js";
import {
  COPY_CONDITION_VALUES,
  INVENTORY_STATUS_VALUES,
  MAX_ACQUISITION_SOURCE_LENGTH,
  MAX_RECOMMENDED_BY_LENGTH,
  MAX_SHELF_LOCATION_LENGTH,
  type InventoryStatusFilter,
} from "./shelf-acquisition.js";
import type {
  ReadingHistoryRatingFilter,
  ReadingHistoryYearFilter,
} from "./reading-history-taste-summary.js";
import {
  normalizeShortlistChallengeFilter,
  type ShortlistChallengeFilter,
} from "./reading-challenges.js";
import {
  normalizeSavedCustomFieldFilter,
  type SavedCustomFieldFilter,
} from "./custom-fields.js";

export type FilterPresetView = "discover" | "saved" | "history";
export type ReadingHistoryExclusionFilter = "all" | "included" | "excluded";
export type FilterPresetLengthValue = BookLengthBucket | "unknown";

export type SavedFilterPresetFilters = {
  q: string;
  genre: string;
  genres?: string[];
  exclude_genres: string[];
  published_after: number | null;
  published_before: number | null;
  length: FilterPresetLengthValue;
  series_mode: SeriesMode;
  author_familiarity: AuthorFamiliarity;
  release_status: ReleaseStatus;
  source_id: number | null;
  sort: DiscoverSort | ShortlistSort | ReadingHistorySort | null;
  tag: string;
  tags?: string[];
  exclude_tags?: string[];
  owned_only: boolean;
  book_format: BookFormatFilter;
  challenge_filter?: ShortlistChallengeFilter;
  custom_field?: SavedCustomFieldFilter;
  award?: string;
  honor_level?: HonorLevelFilter;
  search_mode: SearchMode;
  rating?: ReadingHistoryRatingFilter;
  year?: ReadingHistoryYearFilter;
  author?: string;
  series_key?: string;
  source?: string;
  exclusion?: ReadingHistoryExclusionFilter;
  shelf_location?: string;
  inventory_status?: InventoryStatusFilter;
  copy_condition?: string;
  acquisition_source?: string;
  recommended_by?: string;
  on_loan_only?: boolean;
  on_hold_only?: boolean;
  pace?: BookPaceFilter;
  moods?: BookMood[];
  missing_metadata?: MissingMetadataFilter;
  setting_place?: string;
  setting_period?: string;
};

export type SavedFilterPreset = {
  id: string;
  name: string;
  view: FilterPresetView;
  filters: SavedFilterPresetFilters;
};

export type FilterPresetValidationResult =
  | {
      ok: true;
      name: string;
      view: FilterPresetView;
      filters: SavedFilterPresetFilters;
    }
  | {
      ok: false;
      error: string;
    };

export const MAX_SAVED_FILTER_PRESETS = 24;
export const MAX_FILTER_PRESET_NAME_LENGTH = 40;
export const MAX_FILTER_PRESET_ID_LENGTH = 64;
export const MAX_FILTER_PRESET_SEARCH_LENGTH = 200;
export const MAX_FILTER_PRESET_GENRE_LENGTH = MAX_EXCLUDE_GENRE_LENGTH;
export const MAX_FILTER_PRESET_AUTHOR_LENGTH = 200;
export const MAX_FILTER_PRESET_SERIES_KEY_LENGTH = 200;
export const MAX_FILTER_PRESET_SOURCE_LENGTH = 64;
export const MAX_FILTER_PRESET_SETTING_LENGTH = 120;

const SAFE_ID_RE = /[^a-z0-9_-]+/g;
const VALID_HISTORY_SORTS = new Set<ReadingHistorySort>([
  "recent",
  "oldest",
  "score_high",
  "score_low",
  "rating_high",
  "rating_low",
  "title",
  "author",
  "ddc",
  "lcc",
  "call_number",
]);
const VALID_HISTORY_RATINGS = new Set<ReadingHistoryRatingFilter>([
  "all",
  "rated",
  "5",
  "4",
  "3",
  "2",
  "1",
  "unrated",
]);
const VALID_HISTORY_EXCLUSIONS = new Set<ReadingHistoryExclusionFilter>([
  "all",
  "included",
  "excluded",
]);
const VALID_INVENTORY_STATUS_FILTERS = new Set<InventoryStatusFilter>([
  "all",
  "unverified",
  ...INVENTORY_STATUS_VALUES,
]);
const VALID_COPY_CONDITIONS = new Set<string>(COPY_CONDITION_VALUES);
const VALID_MISSING_METADATA = new Set<string>([
  "any",
  ...MISSING_METADATA_FIELDS,
]);

function cleanString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function normalizeSourceId(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value > 0 ? value : null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) return null;
    const parsed = Number(trimmed);
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
  }
  return null;
}

export function normalizeReadingHistorySort(value: unknown): ReadingHistorySort {
  const cleaned = cleanString(value).toLowerCase() as ReadingHistorySort;
  return VALID_HISTORY_SORTS.has(cleaned) ? cleaned : "recent";
}

function normalizeHistoryLength(value: unknown): FilterPresetLengthValue {
  const cleaned = cleanString(value).toLowerCase();
  if (cleaned === "unknown") return "unknown";
  if (cleaned === "all") return "";
  return normalizeBookLength(cleaned);
}

function normalizeHistoryRating(value: unknown): ReadingHistoryRatingFilter {
  const cleaned = cleanString(value).toLowerCase() as ReadingHistoryRatingFilter;
  return VALID_HISTORY_RATINGS.has(cleaned) ? cleaned : "all";
}

function normalizeHistoryYear(value: unknown): ReadingHistoryYearFilter {
  if (typeof value === "number" && Number.isInteger(value) && value >= 1000 && value <= 9999) {
    return String(value);
  }
  const cleaned = cleanString(value).toLowerCase();
  if (!cleaned || cleaned === "all") return "all";
  if (cleaned === "undated") return "undated";
  if (/^\d{4}$/.test(cleaned)) {
    const parsed = Number(cleaned);
    if (parsed >= 1000 && parsed <= 9999) return cleaned;
  }
  return "all";
}

function normalizeHistoryExclusion(value: unknown): ReadingHistoryExclusionFilter {
  const cleaned = cleanString(value).toLowerCase() as ReadingHistoryExclusionFilter;
  return VALID_HISTORY_EXCLUSIONS.has(cleaned) ? cleaned : "all";
}

function normalizeHistoryInventoryStatus(value: unknown): InventoryStatusFilter {
  const cleaned = cleanString(value).toLowerCase() as InventoryStatusFilter;
  return VALID_INVENTORY_STATUS_FILTERS.has(cleaned) ? cleaned : "all";
}

function normalizeHistoryCopyCondition(value: unknown): string {
  const cleaned = cleanString(value).toLowerCase();
  return VALID_COPY_CONDITIONS.has(cleaned) ? cleaned : "";
}

function normalizeHistoryMissingMetadata(value: unknown): MissingMetadataFilter {
  const cleaned = cleanString(value).toLowerCase();
  return VALID_MISSING_METADATA.has(cleaned)
    ? (cleaned as MissingMetadataFilter)
    : "";
}

export function normalizeFilterPresetView(value: unknown): FilterPresetView | null {
  const cleaned = cleanString(value).toLowerCase();
  if (cleaned === "discover" || cleaned === "saved" || cleaned === "history") {
    return cleaned;
  }
  return null;
}

export function normalizeFilterPresetFilters(
  view: FilterPresetView,
  raw: unknown,
): SavedFilterPresetFilters {
  const input =
    raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const q = cleanString(input.q).slice(0, MAX_FILTER_PRESET_SEARCH_LENGTH);
  const rawGenres = Array.isArray(input.genres)
    ? input.genres.filter((item): item is string => typeof item === "string")
    : typeof input.genre === "string" && cleanString(input.genre)
      ? [input.genre]
      : [];
  const genres = normalizeIncludeGenres(rawGenres).slice(0, MAX_INCLUDE_GENRES);
  const genre = genres[0] ?? "";
  const includedGenreLowers = new Set(genres.map((item) => item.toLowerCase()));
  const rawExcluded = Array.isArray(input.exclude_genres)
    ? input.exclude_genres.filter((item): item is string => typeof item === "string")
    : [];
  const exclude_genres = normalizeExcludeGenres(rawExcluded)
    .filter((item) => !includedGenreLowers.has(item.toLowerCase()))
    .slice(0, MAX_EXCLUDE_GENRES);
  const { publishedAfter, publishedBefore } = normalizePublicationYearBounds(
    input.published_after as number | string | null | undefined,
    input.published_before as number | string | null | undefined,
  );
  const length: FilterPresetLengthValue =
    view === "history"
      ? normalizeHistoryLength(input.length)
      : normalizeBookLength(input.length);
  const series_mode = readSeriesMode(
    typeof input.series_mode === "string" ? input.series_mode : null,
  );
  const author_familiarity = readAuthorFamiliarity(
    typeof input.author_familiarity === "string"
      ? input.author_familiarity
      : null,
  );
  const release_status = readReleaseStatus(
    typeof input.release_status === "string" ? input.release_status : null,
  );
  const source_id =
    view === "discover" ? normalizeSourceId(input.source_id) : null;
  const normalizedDiscoverSort = normalizeDiscoverSort(input.sort);
  const sort: DiscoverSort | ShortlistSort | ReadingHistorySort | null =
    view === "saved"
      ? normalizeShortlistSort(input.sort)
      : view === "history"
        ? normalizeReadingHistorySort(input.sort)
        : normalizedDiscoverSort !== "score"
          ? normalizedDiscoverSort
          : null;
  const rawTags =
    view !== "discover"
      ? Array.isArray(input.tags)
        ? input.tags.filter((item): item is string => typeof item === "string")
        : typeof input.tag === "string" && cleanString(input.tag)
          ? [input.tag]
          : []
      : [];
  const rawExcludeTags =
    view !== "discover" && Array.isArray(input.exclude_tags)
      ? input.exclude_tags.filter(
          (item): item is string => typeof item === "string",
        )
      : [];
  const normalizedTagFilters =
    view !== "discover"
      ? normalizePersonalTagFilterLists(rawTags, rawExcludeTags)
      : { tags: [], excludeTags: [] };
  const tags = normalizedTagFilters.tags;
  const exclude_tags = normalizedTagFilters.excludeTags;
  const tag = tags[0] ?? "";
  const owned_only =
    view === "saved" || view === "history" ? input.owned_only === true : false;
  const book_format: BookFormatFilter =
    view === "saved" || view === "history"
      ? normalizeBookFormatFilter(input.book_format)
      : "";
  const challenge_filter: ShortlistChallengeFilter =
    view === "saved"
      ? normalizeShortlistChallengeFilter(input.challenge_filter)
      : "";
  const custom_field: SavedCustomFieldFilter | undefined =
    view === "saved" || view === "history"
      ? normalizeSavedCustomFieldFilter(input.custom_field)
      : undefined;
  const award = cleanString(input.award).slice(0, MAX_AWARD_NAME_LENGTH);
  const honor_level: HonorLevelFilter = normalizeHonorLevelFilter(
    input.honor_level,
  );
  const search_mode = readSearchMode(input.search_mode);

  const base: SavedFilterPresetFilters = {
    q,
    genre,
    genres,
    exclude_genres,
    published_after: publishedAfter,
    published_before: publishedBefore,
    length,
    series_mode,
    author_familiarity,
    release_status,
    source_id,
    sort,
    tag,
    tags,
    exclude_tags,
    owned_only,
    book_format,
    ...(challenge_filter ? { challenge_filter } : {}),
    ...(custom_field ? { custom_field } : {}),
    award,
    honor_level,
    search_mode,
  };

  if (view !== "history") {
    return base;
  }

  return {
    ...base,
    rating: normalizeHistoryRating(input.rating),
    year: normalizeHistoryYear(input.year),
    author: cleanString(input.author).slice(0, MAX_FILTER_PRESET_AUTHOR_LENGTH),
    series_key: cleanString(input.series_key).slice(
      0,
      MAX_FILTER_PRESET_SERIES_KEY_LENGTH,
    ),
    source:
      cleanString(input.source).slice(0, MAX_FILTER_PRESET_SOURCE_LENGTH) ||
      "all",
    exclusion: normalizeHistoryExclusion(input.exclusion),
    shelf_location: cleanString(input.shelf_location).slice(
      0,
      MAX_SHELF_LOCATION_LENGTH,
    ),
    inventory_status: normalizeHistoryInventoryStatus(input.inventory_status),
    copy_condition: normalizeHistoryCopyCondition(input.copy_condition),
    acquisition_source: cleanString(input.acquisition_source).slice(
      0,
      MAX_ACQUISITION_SOURCE_LENGTH,
    ),
    recommended_by: cleanString(input.recommended_by).slice(
      0,
      MAX_RECOMMENDED_BY_LENGTH,
    ),
    on_loan_only: input.on_loan_only === true,
    on_hold_only: input.on_hold_only === true,
    pace: (normalizePace(input.pace) ?? "") as BookPaceFilter,
    moods: normalizeMoods(input.moods),
    missing_metadata: normalizeHistoryMissingMetadata(input.missing_metadata),
    setting_place: cleanString(input.setting_place).slice(
      0,
      MAX_FILTER_PRESET_SETTING_LENGTH,
    ),
    setting_period: cleanString(input.setting_period).slice(
      0,
      MAX_FILTER_PRESET_SETTING_LENGTH,
    ),
  };
}

export function createFilterPresetId(
  name: string,
  existingIds: ReadonlySet<string> = new Set(),
): string {
  const baseSlug =
    name
      .trim()
      .toLowerCase()
      .replace(SAFE_ID_RE, "-")
      .replace(/^[-_]+|[-_]+$/g, "")
      .slice(0, MAX_FILTER_PRESET_ID_LENGTH) || "view";
  let candidate = baseSlug;
  let suffix = 2;
  while (existingIds.has(candidate)) {
    const suffixText = `-${suffix}`;
    candidate = `${baseSlug.slice(0, MAX_FILTER_PRESET_ID_LENGTH - suffixText.length)}${suffixText}`;
    suffix += 1;
  }
  return candidate;
}

export function validateNewFilterPreset(params: {
  name: unknown;
  view: unknown;
  filters: unknown;
  existing?: readonly SavedFilterPreset[];
}): FilterPresetValidationResult {
  const name = cleanString(params.name);
  if (!name) {
    return {
      ok: false,
      error: "Enter a name for this saved view.",
    };
  }
  if (name.length > MAX_FILTER_PRESET_NAME_LENGTH) {
    return {
      ok: false,
      error: `Saved view name must be ${MAX_FILTER_PRESET_NAME_LENGTH} characters or fewer.`,
    };
  }
  const view = normalizeFilterPresetView(params.view);
  if (!view) {
    return {
      ok: false,
      error: "Saved view must target Discover, Shortlist, or Reading History.",
    };
  }
  const existing = params.existing ?? [];
  if (existing.length >= MAX_SAVED_FILTER_PRESETS) {
    return {
      ok: false,
      error: `You can save at most ${MAX_SAVED_FILTER_PRESETS} saved views.`,
    };
  }
  const nameLower = name.toLowerCase();
  if (
    existing.some(
      (item) => item.view === view && item.name.trim().toLowerCase() === nameLower,
    )
  ) {
    return {
      ok: false,
      error: `A saved view named "${name}" already exists.`,
    };
  }
  const filters = normalizeFilterPresetFilters(view, params.filters);
  return {
    ok: true,
    name,
    view,
    filters,
  };
}

export function validateUpdatedFilterPreset(params: {
  id: unknown;
  name: unknown;
  view: unknown;
  filters: unknown;
  existing?: readonly SavedFilterPreset[];
}): FilterPresetValidationResult {
  const id = cleanString(params.id);
  if (!id) {
    return {
      ok: false,
      error: "Saved view ID is required.",
    };
  }
  const name = cleanString(params.name);
  if (!name) {
    return {
      ok: false,
      error: "Enter a name for this saved view.",
    };
  }
  if (name.length > MAX_FILTER_PRESET_NAME_LENGTH) {
    return {
      ok: false,
      error: `Saved view name must be ${MAX_FILTER_PRESET_NAME_LENGTH} characters or fewer.`,
    };
  }
  const view = normalizeFilterPresetView(params.view);
  if (!view) {
    return {
      ok: false,
      error: "Saved view must target Discover, Shortlist, or Reading History.",
    };
  }
  const existing = params.existing ?? [];
  const nameLower = name.toLowerCase();
  if (
    existing.some(
      (item) =>
        item.id !== id &&
        item.view === view &&
        item.name.trim().toLowerCase() === nameLower,
    )
  ) {
    return {
      ok: false,
      error: `A saved view named "${name}" already exists.`,
    };
  }
  const filters = normalizeFilterPresetFilters(view, params.filters);
  return {
    ok: true,
    name,
    view,
    filters,
  };
}

export function normalizeSavedFilterPresets(raw: unknown): SavedFilterPreset[] {
  if (!Array.isArray(raw)) return [];
  const result: SavedFilterPreset[] = [];
  const seenIds = new Set<string>();
  const seenNames = new Set<string>();
  for (const item of raw) {
    if (result.length >= MAX_SAVED_FILTER_PRESETS) break;
    if (!item || typeof item !== "object") continue;
    const entry = item as Record<string, unknown>;
    const name = cleanString(entry.name);
    if (!name || name.length > MAX_FILTER_PRESET_NAME_LENGTH) continue;
    const view = normalizeFilterPresetView(entry.view);
    if (!view) continue;
    const nameKey = `${view}:${name.toLowerCase()}`;
    if (seenNames.has(nameKey)) continue;
    seenNames.add(nameKey);
    const rawId = cleanString(entry.id)
      .toLowerCase()
      .replace(SAFE_ID_RE, "-")
      .replace(/^[-_]+|[-_]+$/g, "")
      .slice(0, MAX_FILTER_PRESET_ID_LENGTH);
    let id = rawId || createFilterPresetId(name, seenIds);
    if (seenIds.has(id)) {
      id = createFilterPresetId(rawId || name, seenIds);
    }
    seenIds.add(id);
    result.push({
      id,
      name,
      view,
      filters: normalizeFilterPresetFilters(view, entry.filters),
    });
  }
  return result;
}

export function doesPresetMatchCurrentFilters(
  preset: SavedFilterPreset,
  current: SavedFilterPresetFilters,
  options?: { fallbackSourceId?: number | null },
): boolean {
  const a = normalizeFilterPresetFilters(preset.view, preset.filters);
  const currentTagAdjusted =
    preset.view === "saved" &&
    Array.isArray(current.tags) &&
    current.tags.length === 1 &&
    typeof current.tag === "string" &&
    normalizePersonalTag(current.tag).toLowerCase() !==
      normalizePersonalTag(current.tags[0] ?? "").toLowerCase()
      ? {
          ...current,
          tags: normalizePersonalTag(current.tag)
            ? [normalizePersonalTag(current.tag)]
            : [],
        }
      : current;
  const currentForNormalize =
    Array.isArray(currentTagAdjusted.genres) &&
    currentTagAdjusted.genres.length === 1 &&
    typeof currentTagAdjusted.genre === "string" &&
    cleanString(currentTagAdjusted.genre).toLowerCase() !==
      cleanString(currentTagAdjusted.genres[0] ?? "").toLowerCase()
      ? {
          ...currentTagAdjusted,
          genres: cleanString(currentTagAdjusted.genre)
            ? [cleanString(currentTagAdjusted.genre)]
            : [],
        }
      : currentTagAdjusted;
  const b = normalizeFilterPresetFilters(preset.view, currentForNormalize);
  if (a.q.toLowerCase() !== b.q.toLowerCase()) return false;
  const aGenres = (a.genres ?? (a.genre ? [a.genre] : []))
    .map((g) => g.toLowerCase())
    .sort();
  const bGenres = (b.genres ?? (b.genre ? [b.genre] : []))
    .map((g) => g.toLowerCase())
    .sort();
  if (
    aGenres.length !== bGenres.length ||
    !aGenres.every((g, idx) => g === bGenres[idx])
  ) {
    return false;
  }
  if (a.length !== b.length) return false;
  const aTags = (a.tags ?? []).map((t) => t.toLowerCase()).sort();
  const bTags = (b.tags ?? []).map((t) => t.toLowerCase()).sort();
  if (
    aTags.length !== bTags.length ||
    !aTags.every((t, idx) => t === bTags[idx])
  ) {
    return false;
  }
  const aExclTags = (a.exclude_tags ?? []).map((t) => t.toLowerCase()).sort();
  const bExclTags = (b.exclude_tags ?? []).map((t) => t.toLowerCase()).sort();
  if (
    aExclTags.length !== bExclTags.length ||
    !aExclTags.every((t, idx) => t === bExclTags[idx])
  ) {
    return false;
  }


  const aCustomField = a.custom_field;
  const bCustomField = b.custom_field;
  if (Boolean(aCustomField) !== Boolean(bCustomField)) return false;
  if (aCustomField && bCustomField) {
    if (
      aCustomField.field !== bCustomField.field ||
      aCustomField.operator !== bCustomField.operator ||
      aCustomField.value.toLowerCase() !== bCustomField.value.toLowerCase()
    ) {
      return false;
    }
  }

  if (preset.view === "history") {
    if (Boolean(a.owned_only) !== b.owned_only) return false;
    if (normalizeBookFormatFilter(a.book_format) !== b.book_format) return false;
    if (normalizeReadingHistorySort(a.sort) !== normalizeReadingHistorySort(b.sort)) {
      return false;
    }
    if ((a.rating ?? "all") !== (b.rating ?? "all")) return false;
    if ((a.year ?? "all") !== (b.year ?? "all")) return false;
    if ((a.author ?? "").toLowerCase() !== (b.author ?? "").toLowerCase()) return false;
    if ((a.series_key ?? "") !== (b.series_key ?? "")) return false;
    if ((a.source ?? "all") !== (b.source ?? "all")) return false;
    if ((a.exclusion ?? "all") !== (b.exclusion ?? "all")) return false;
    if ((a.shelf_location ?? "").toLowerCase() !== (b.shelf_location ?? "").toLowerCase()) {
      return false;
    }
    if ((a.inventory_status ?? "all") !== (b.inventory_status ?? "all")) return false;
    if ((a.copy_condition ?? "") !== (b.copy_condition ?? "")) return false;
    if (
      (a.acquisition_source ?? "").toLowerCase() !==
      (b.acquisition_source ?? "").toLowerCase()
    ) {
      return false;
    }
    if (
      (a.recommended_by ?? "").toLowerCase() !==
      (b.recommended_by ?? "").toLowerCase()
    ) {
      return false;
    }
    if (Boolean(a.on_loan_only) !== Boolean(b.on_loan_only)) return false;
    if (Boolean(a.on_hold_only) !== Boolean(b.on_hold_only)) return false;
    if ((a.pace ?? "") !== (b.pace ?? "")) return false;
    const aMoods = a.moods ?? [];
    const bMoods = b.moods ?? [];
    if (aMoods.length !== bMoods.length) return false;
    if (!aMoods.every((m, idx) => m === bMoods[idx])) return false;
    if ((a.missing_metadata ?? "") !== (b.missing_metadata ?? "")) return false;
    if (
      (a.setting_place ?? "").toLowerCase() !==
      (b.setting_place ?? "").toLowerCase()
    ) {
      return false;
    }
    if (
      (a.setting_period ?? "").toLowerCase() !==
      (b.setting_period ?? "").toLowerCase()
    ) {
      return false;
    }
    return true;
  }

  if (a.published_after !== b.published_after) return false;
  if (a.published_before !== b.published_before) return false;
  if (a.series_mode !== b.series_mode) return false;
  if (a.author_familiarity !== b.author_familiarity) return false;
  if (a.release_status !== b.release_status) return false;
  if ((a.award ?? "").toLowerCase() !== (b.award ?? "").toLowerCase()) return false;
  if (normalizeHonorLevelFilter(a.honor_level) !== normalizeHonorLevelFilter(b.honor_level)) return false;
  if (readSearchMode(a.search_mode) !== b.search_mode) return false;
  if (preset.view === "discover") {
    const fallbackSourceId = normalizeSourceId(
      options?.fallbackSourceId ?? null,
    );
    const effectiveCurrentSourceId = b.source_id ?? fallbackSourceId;
    if ((a.source_id ?? null) !== effectiveCurrentSourceId) return false;
    if (normalizeDiscoverSort(a.sort) !== normalizeDiscoverSort(b.sort)) {
      return false;
    }
  } else {
    if (Boolean(a.owned_only) !== b.owned_only) return false;
    if (normalizeBookFormatFilter(a.book_format) !== b.book_format) return false;
    if (
      normalizeShortlistChallengeFilter(a.challenge_filter) !==
      normalizeShortlistChallengeFilter(b.challenge_filter)
    ) {
      return false;
    }
    if (normalizeShortlistSort(a.sort) !== normalizeShortlistSort(b.sort)) {
      return false;
    }
  }
  if (a.exclude_genres.length !== b.exclude_genres.length) return false;
  const aExcl = a.exclude_genres.map((g) => g.toLowerCase()).sort();
  const bExcl = b.exclude_genres.map((g) => g.toLowerCase()).sort();
  return aExcl.every((g, idx) => g === bExcl[idx]);
}
