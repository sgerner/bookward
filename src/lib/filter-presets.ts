import {
  MAX_EXCLUDE_GENRES,
  MAX_EXCLUDE_GENRE_LENGTH,
  normalizeBookLength,
  normalizeExcludeGenres,
  normalizePublicationYearBounds,
  readAuthorFamiliarity,
  readReleaseStatus,
  readSearchMode,
  readSeriesMode,
  type AuthorFamiliarity,
  type BookLengthBucket,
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

export type FilterPresetView = "discover" | "saved";

export type SavedFilterPresetFilters = {
  q: string;
  genre: string;
  exclude_genres: string[];
  published_after: number | null;
  published_before: number | null;
  length: BookLengthBucket;
  series_mode: SeriesMode;
  author_familiarity: AuthorFamiliarity;
  release_status: ReleaseStatus;
  source_id: number | null;
  sort: DiscoverSort | ShortlistSort | null;
  tag: string;
  tags?: string[];
  exclude_tags?: string[];
  owned_only: boolean;
  book_format: BookFormatFilter;
  award?: string;
  honor_level?: HonorLevelFilter;
  search_mode: SearchMode;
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

export const MAX_SAVED_FILTER_PRESETS = 12;
export const MAX_FILTER_PRESET_NAME_LENGTH = 40;
export const MAX_FILTER_PRESET_ID_LENGTH = 64;
export const MAX_FILTER_PRESET_SEARCH_LENGTH = 200;
export const MAX_FILTER_PRESET_GENRE_LENGTH = MAX_EXCLUDE_GENRE_LENGTH;

const SAFE_ID_RE = /[^a-z0-9_-]+/g;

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

export function normalizeFilterPresetView(value: unknown): FilterPresetView | null {
  const cleaned = cleanString(value).toLowerCase();
  if (cleaned === "discover" || cleaned === "saved") {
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
  const genre = cleanString(input.genre).slice(0, MAX_FILTER_PRESET_GENRE_LENGTH);
  const genreLower = genre.toLowerCase();
  const rawExcluded = Array.isArray(input.exclude_genres)
    ? input.exclude_genres.filter((item): item is string => typeof item === "string")
    : [];
  const exclude_genres = normalizeExcludeGenres(rawExcluded)
    .filter((item) => item.toLowerCase() !== genreLower)
    .slice(0, MAX_EXCLUDE_GENRES);
  const { publishedAfter, publishedBefore } = normalizePublicationYearBounds(
    input.published_after as number | string | null | undefined,
    input.published_before as number | string | null | undefined,
  );
  const length = normalizeBookLength(input.length);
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
  const sort: DiscoverSort | ShortlistSort | null =
    view === "saved"
      ? normalizeShortlistSort(input.sort)
      : normalizedDiscoverSort !== "score"
        ? normalizedDiscoverSort
        : null;
  const rawTags =
    view === "saved"
      ? Array.isArray(input.tags)
        ? input.tags.filter((item): item is string => typeof item === "string")
        : typeof input.tag === "string" && cleanString(input.tag)
          ? [input.tag]
          : []
      : [];
  const rawExcludeTags =
    view === "saved" && Array.isArray(input.exclude_tags)
      ? input.exclude_tags.filter(
          (item): item is string => typeof item === "string",
        )
      : [];
  const normalizedTagFilters =
    view === "saved"
      ? normalizePersonalTagFilterLists(rawTags, rawExcludeTags)
      : { tags: [], excludeTags: [] };
  const tags = normalizedTagFilters.tags;
  const exclude_tags = normalizedTagFilters.excludeTags;
  const tag = tags[0] ?? "";
  const owned_only = view === "saved" ? input.owned_only === true : false;
  const book_format: BookFormatFilter =
    view === "saved" ? normalizeBookFormatFilter(input.book_format) : "";
  const award = cleanString(input.award).slice(0, MAX_AWARD_NAME_LENGTH);
  const honor_level: HonorLevelFilter = normalizeHonorLevelFilter(
    input.honor_level,
  );
  const search_mode = readSearchMode(input.search_mode);

  return {
    q,
    genre,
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
    award,
    honor_level,
    search_mode,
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
      error: "Saved view must target either Discover or Shortlist.",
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
  const currentForNormalize =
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
  const b = normalizeFilterPresetFilters(preset.view, currentForNormalize);
  if (a.q.toLowerCase() !== b.q.toLowerCase()) return false;
  if (a.genre.toLowerCase() !== b.genre.toLowerCase()) return false;
  if (a.published_after !== b.published_after) return false;
  if (a.published_before !== b.published_before) return false;
  if (a.length !== b.length) return false;
  if (a.series_mode !== b.series_mode) return false;
  if (a.author_familiarity !== b.author_familiarity) return false;
  if (a.release_status !== b.release_status) return false;
  if ((a.award ?? "").toLowerCase() !== (b.award ?? "").toLowerCase()) return false;
  if (normalizeHonorLevelFilter(a.honor_level) !== normalizeHonorLevelFilter(b.honor_level)) return false;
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
    if (normalizeShortlistSort(a.sort) !== normalizeShortlistSort(b.sort)) {
      return false;
    }
  }
  if (a.exclude_genres.length !== b.exclude_genres.length) return false;
  const aExcl = a.exclude_genres.map((g) => g.toLowerCase()).sort();
  const bExcl = b.exclude_genres.map((g) => g.toLowerCase()).sort();
  return aExcl.every((g, idx) => g === bExcl[idx]);
}
