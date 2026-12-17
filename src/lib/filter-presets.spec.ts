import { describe, expect, it } from "vitest";
import {
  MAX_SAVED_FILTER_PRESETS,
  doesPresetMatchCurrentFilters,
  normalizeFilterPresetFilters,
  normalizeSavedFilterPresets,
  validateNewFilterPreset,
  type SavedFilterPreset,
} from "./filter-presets";

describe("filter-presets helpers", () => {
  it("validates new presets and rejects empty, overlong, duplicate, and over-limit submissions", () => {
    const empty = validateNewFilterPreset({
      name: "   ",
      view: "saved",
      filters: {},
    });
    expect(empty.ok).toBe(false);
    if (!empty.ok) expect(empty.error.toLowerCase()).toContain("name");

    const tooLong = validateNewFilterPreset({
      name: "x".repeat(41),
      view: "saved",
      filters: {},
    });
    expect(tooLong.ok).toBe(false);
    if (!tooLong.ok) expect(tooLong.error).toContain("40");

    const existing: SavedFilterPreset[] = [
      {
        id: "quick-sci-fi",
        name: "Quick sci-fi",
        view: "saved",
        filters: normalizeFilterPresetFilters("saved", {
          genre: "Sci-Fi",
          length: "short",
          series_mode: "standalone",
          sort: "oldest_saved",
        }),
      },
    ];

    const duplicate = validateNewFilterPreset({
      name: "quick SCI-FI",
      view: "saved",
      filters: {},
      existing,
    });
    expect(duplicate.ok).toBe(false);
    if (!duplicate.ok) expect(duplicate.error.toLowerCase()).toContain("already exists");

    const sameNameOtherView = validateNewFilterPreset({
      name: "Quick sci-fi",
      view: "discover",
      filters: { genre: "Sci-Fi", source_id: 3 },
      existing,
    });
    expect(sameNameOtherView.ok).toBe(true);
    if (sameNameOtherView.ok) {
      expect(sameNameOtherView.filters.source_id).toBe(3);
      expect(sameNameOtherView.filters.sort).toBeNull();
    }

    const twelve: SavedFilterPreset[] = Array.from(
      { length: MAX_SAVED_FILTER_PRESETS },
      (_, idx) => ({
        id: `preset-${idx + 1}`,
        name: `Preset ${idx + 1}`,
        view: idx % 2 === 0 ? "discover" : "saved",
        filters: normalizeFilterPresetFilters(
          idx % 2 === 0 ? "discover" : "saved",
          {},
        ),
      }),
    );
    const thirteenth = validateNewFilterPreset({
      name: "Preset 13",
      view: "saved",
      filters: {},
      existing: twelve,
    });
    expect(thirteenth.ok).toBe(false);
    if (!thirteenth.ok) expect(thirteenth.error).toContain("12");
  });

  it("normalizes filters per view and matches active presets case-insensitively", () => {
    const savedPreset: SavedFilterPreset = {
      id: "quick-sci-fi",
      name: "Quick sci-fi",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        q: "  chambers ",
        genre: "Sci-Fi",
        exclude_genres: ["Horror", "sci-fi", "Romance", "horror"],
        published_after: 2018,
        published_before: 2025,
        length: "short",
        series_mode: "standalone",
        author_familiarity: "read_authors",
        release_status: "upcoming",
        source_id: 99,
        sort: "oldest_saved",
        tag: "  staff-picks ",
      }),
    };
    expect(savedPreset.filters).toEqual({
      q: "chambers",
      genre: "Sci-Fi",
      exclude_genres: ["Horror", "Romance"],
      published_after: 2018,
      published_before: 2025,
      length: "short",
      series_mode: "standalone",
      author_familiarity: "read_authors",
      release_status: "upcoming",
      source_id: null,
      sort: "oldest_saved",
      tag: "staff-picks",
    });

    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        q: "CHAMBERS",
        genre: "sci-fi",
        exclude_genres: ["romance", "Horror"],
        published_after: 2018,
        published_before: 2025,
        length: "short",
        series_mode: "standalone",
        author_familiarity: "read_authors",
        release_status: "upcoming",
        source_id: null,
        sort: "oldest_saved",
        tag: "STAFF-PICKS",
      }),
    ).toBe(true);

    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        sort: "score",
      }),
    ).toBe(false);

    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        tag: "other-tag",
      }),
    ).toBe(false);

    const starterResult = validateNewFilterPreset({
      name: "Series starters",
      view: "discover",
      filters: { series_mode: "series_starter" },
    });
    expect(starterResult.ok).toBe(true);
    if (starterResult.ok) {
      expect(starterResult.filters.series_mode).toBe("series_starter");
    }

    const followedResult = validateNewFilterPreset({
      name: "Followed upcoming",
      view: "discover",
      filters: {
        author_familiarity: "followed_authors",
        release_status: "upcoming",
      },
    });
    expect(followedResult.ok).toBe(true);
    if (followedResult.ok) {
      expect(followedResult.filters.author_familiarity).toBe("followed_authors");
      expect(followedResult.filters.release_status).toBe("upcoming");
    }
  });

  it("deduplicates and bounds normalized presets from untrusted payloads", () => {
    const normalized = normalizeSavedFilterPresets([
      null,
      { name: "", view: "saved", filters: {} },
      { name: "Valid", view: "invalid", filters: {} },
      { id: "a", name: "Weekend", view: "saved", filters: { length: "short" } },
      { id: "a", name: "weekend", view: "saved", filters: { length: "long" } },
      { id: "a", name: "Weekend", view: "discover", filters: { source_id: 4 } },
    ]);
    expect(normalized).toHaveLength(2);
    expect(normalized[0]?.id).toBe("a");
    expect(normalized[0]?.view).toBe("saved");
    expect(normalized[1]?.id).toBe("a-2");
    expect(normalized[1]?.view).toBe("discover");
    expect(normalized[1]?.filters.source_id).toBe(4);
  });

  it("matches Discover presets against fallbackSourceId without matching all-sources presets", () => {
    const pausedSourcePreset: SavedFilterPreset = {
      id: "paused-source-scifi",
      name: "Paused feed sci-fi",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        genre: "Science Fiction",
        source_id: 99,
      }),
    };
    const allSourcesPreset: SavedFilterPreset = {
      id: "all-sources-scifi",
      name: "All sources sci-fi",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        genre: "Science Fiction",
        source_id: null,
      }),
    };
    const otherSourcePreset: SavedFilterPreset = {
      id: "other-source-scifi",
      name: "Other feed sci-fi",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        genre: "Science Fiction",
        source_id: 7,
      }),
    };
    const currentFallbackFilters = normalizeFilterPresetFilters("discover", {
      genre: "Science Fiction",
      source_id: null,
    });

    // When fallback notice for source 99 is active, only the source 99 preset matches.
    expect(
      doesPresetMatchCurrentFilters(pausedSourcePreset, currentFallbackFilters, {
        fallbackSourceId: 99,
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(allSourcesPreset, currentFallbackFilters, {
        fallbackSourceId: 99,
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(otherSourcePreset, currentFallbackFilters, {
        fallbackSourceId: 99,
      }),
    ).toBe(false);

    // Non-matching other filters must still fail even when fallbackSourceId matches.
    expect(
      doesPresetMatchCurrentFilters(
        pausedSourcePreset,
        { ...currentFallbackFilters, genre: "Mystery" },
        { fallbackSourceId: 99 },
      ),
    ).toBe(false);

    // An explicit active source_id takes precedence over fallbackSourceId.
    expect(
      doesPresetMatchCurrentFilters(
        otherSourcePreset,
        { ...currentFallbackFilters, source_id: 7 },
        { fallbackSourceId: 99 },
      ),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(
        pausedSourcePreset,
        { ...currentFallbackFilters, source_id: 7 },
        { fallbackSourceId: 99 },
      ),
    ).toBe(false);

    // Once fallbackSourceId is cleared, the all-sources preset matches again.
    expect(
      doesPresetMatchCurrentFilters(pausedSourcePreset, currentFallbackFilters, {
        fallbackSourceId: null,
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(allSourcesPreset, currentFallbackFilters, {
        fallbackSourceId: null,
      }),
    ).toBe(true);
  });

  it('preserves and matches sort: "custom" for Shortlist presets', () => {
    const validated = validateNewFilterPreset({
      name: "Custom reading order",
      view: "saved",
      filters: {
        genre: "Sci-Fi",
        sort: "custom",
      },
    });
    expect(validated.ok).toBe(true);
    if (validated.ok) {
      expect(validated.filters.sort).toBe("custom");
    }

    const normalizedSaved = normalizeFilterPresetFilters("saved", {
      sort: " CUSTOM ",
    });
    expect(normalizedSaved.sort).toBe("custom");

    const normalizedDiscover = normalizeFilterPresetFilters("discover", {
      sort: "custom",
    });
    expect(normalizedDiscover.sort).toBeNull();

    const parsed = normalizeSavedFilterPresets([
      {
        id: "custom-order",
        name: "Custom reading order",
        view: "saved",
        filters: {
          genre: "Sci-Fi",
          sort: "custom",
        },
      },
    ]);
    expect(parsed).toHaveLength(1);
    expect(parsed[0]?.filters.sort).toBe("custom");

    const customPreset = parsed[0]!;
    expect(
      doesPresetMatchCurrentFilters(customPreset, {
        ...customPreset.filters,
        sort: "custom",
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(customPreset, {
        ...customPreset.filters,
        sort: "score",
      }),
    ).toBe(false);
  });

  it("persists and matches sort=release_asc for Discover and Shortlist presets", () => {
    const discoverUpcoming: SavedFilterPreset = {
      id: "upcoming-soonest",
      name: "Upcoming soonest",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        release_status: "upcoming",
        sort: "release_asc",
      }),
    };
    expect(discoverUpcoming.filters.sort).toBe("release_asc");
    expect(
      normalizeFilterPresetFilters("discover", { sort: "score" }).sort,
    ).toBeNull();
    expect(
      normalizeFilterPresetFilters("discover", { sort: "oldest_saved" }).sort,
    ).toBeNull();

    expect(
      doesPresetMatchCurrentFilters(
        discoverUpcoming,
        normalizeFilterPresetFilters("discover", {
          release_status: "upcoming",
          sort: "release_asc",
        }),
      ),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(
        discoverUpcoming,
        normalizeFilterPresetFilters("discover", {
          release_status: "upcoming",
          sort: null,
        }),
      ),
    ).toBe(false);

    const shortlistUpcoming: SavedFilterPreset = {
      id: "shortlist-soonest",
      name: "Shortlist soonest",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        release_status: "upcoming",
        sort: "release_asc",
      }),
    };
    expect(shortlistUpcoming.filters.sort).toBe("release_asc");
    expect(
      doesPresetMatchCurrentFilters(
        shortlistUpcoming,
        normalizeFilterPresetFilters("saved", {
          release_status: "upcoming",
          sort: "release_asc",
        }),
      ),
    ).toBe(true);
  });
});
