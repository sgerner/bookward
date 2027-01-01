import { describe, expect, it } from "vitest";
import {
  MAX_SAVED_FILTER_PRESETS,
  doesPresetMatchCurrentFilters,
  normalizeFilterPresetFilters,
  normalizeSavedFilterPresets,
  validateNewFilterPreset,
  validateUpdatedFilterPreset,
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

    const atCap: SavedFilterPreset[] = Array.from(
      { length: MAX_SAVED_FILTER_PRESETS },
      (_, idx) => ({
        id: `preset-${idx + 1}`,
        name: `Preset ${idx + 1}`,
        view: idx % 3 === 0 ? "discover" : idx % 3 === 1 ? "saved" : "history",
        filters: normalizeFilterPresetFilters(
          idx % 3 === 0 ? "discover" : idx % 3 === 1 ? "saved" : "history",
          {},
        ),
      }),
    );
    const overCap = validateNewFilterPreset({
      name: `Preset ${MAX_SAVED_FILTER_PRESETS + 1}`,
      view: "saved",
      filters: {},
      existing: atCap,
    });
    expect(overCap.ok).toBe(false);
    if (!overCap.ok) expect(overCap.error).toContain("24");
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
      genres: ["Sci-Fi"],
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
      tags: ["staff-picks"],
      exclude_tags: [],
      owned_only: false,
      book_format: "",
      award: "",
      honor_level: "",
      search_mode: "literal",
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
        owned_only: false,
        book_format: "",
        search_mode: "literal",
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

    const multiTagPreset: SavedFilterPreset = {
      id: "wwii-france",
      name: "WWII France",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        tags: ["france", "wwii", "FRANCE"],
        exclude_tags: ["fiction", "wwii", "memoir"],
      }),
    };
    expect(multiTagPreset.filters.tags).toEqual(["france", "wwii"]);
    expect(multiTagPreset.filters.exclude_tags).toEqual(["fiction", "memoir"]);
    expect(multiTagPreset.filters.tag).toBe("france");
    expect(
      doesPresetMatchCurrentFilters(multiTagPreset, {
        ...multiTagPreset.filters,
        tags: ["WWII", "france"],
        exclude_tags: ["MEMOIR", "fiction"],
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(multiTagPreset, {
        ...multiTagPreset.filters,
        exclude_tags: ["fiction"],
      }),
    ).toBe(false);

    const multiGenreDiscoverPreset: SavedFilterPreset = {
      id: "scifi-mystery-discover",
      name: "Sci-Fi Mystery",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        genres: ["  Science Fiction ", "Mystery", "science fiction"],
        exclude_genres: ["Horror", "mystery", "HORROR"],
      }),
    };
    expect(multiGenreDiscoverPreset.filters.genres).toEqual([
      "Science Fiction",
      "Mystery",
    ]);
    expect(multiGenreDiscoverPreset.filters.genre).toBe("Science Fiction");
    expect(multiGenreDiscoverPreset.filters.exclude_genres).toEqual(["Horror"]);
    expect(
      doesPresetMatchCurrentFilters(multiGenreDiscoverPreset, {
        ...multiGenreDiscoverPreset.filters,
        genre: "Mystery",
        genres: ["MYSTERY", "Science Fiction"],
        exclude_genres: ["horror"],
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(multiGenreDiscoverPreset, {
        ...multiGenreDiscoverPreset.filters,
        genre: "Science Fiction",
        genres: ["Science Fiction"],
      }),
    ).toBe(false);

    const legacySingleGenrePreset: SavedFilterPreset = {
      id: "legacy-fantasy",
      name: "Legacy Fantasy",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        genre: "  Fantasy ",
        exclude_genres: ["fantasy", "Horror"],
      }),
    };
    expect(legacySingleGenrePreset.filters.genre).toBe("Fantasy");
    expect(legacySingleGenrePreset.filters.genres).toEqual(["Fantasy"]);
    expect(legacySingleGenrePreset.filters.exclude_genres).toEqual(["Horror"]);
    expect(
      doesPresetMatchCurrentFilters(legacySingleGenrePreset, {
        ...legacySingleGenrePreset.filters,
        genre: "Fantasy",
        genres: ["Fantasy"],
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(legacySingleGenrePreset, {
        ...legacySingleGenrePreset.filters,
        genre: "Fantasy",
        genres: ["Fantasy", "Mystery"],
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

  it("persists sort=contrast for Discover presets and excludes contrast from Shortlist presets", () => {
    const discoverContrast: SavedFilterPreset = {
      id: "outside-comfort-zone",
      name: "Outside comfort zone",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        length: "short",
        sort: "contrast",
      }),
    };
    expect(discoverContrast.filters.sort).toBe("contrast");
    expect(
      doesPresetMatchCurrentFilters(
        discoverContrast,
        normalizeFilterPresetFilters("discover", {
          length: "short",
          sort: "contrast",
        }),
      ),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(
        discoverContrast,
        normalizeFilterPresetFilters("discover", {
          length: "short",
          sort: null,
        }),
      ),
    ).toBe(false);
    expect(
      normalizeFilterPresetFilters("saved", { sort: "contrast" }).sort,
    ).toBe("score");
  });

  it("normalizes and matches owned_only, book_format, and search_mode per view with legacy defaults", () => {
    const savedPreset: SavedFilterPreset = {
      id: "owned-ebooks-semantic",
      name: "Owned ebooks",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        q: "cozy mystery",
        owned_only: true,
        book_format: " EBOOK ",
        search_mode: " SEMANTIC ",
      }),
    };
    expect(savedPreset.filters.owned_only).toBe(true);
    expect(savedPreset.filters.book_format).toBe("ebook");
    expect(savedPreset.filters.search_mode).toBe("semantic");

    expect(
      doesPresetMatchCurrentFilters(savedPreset, { ...savedPreset.filters }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        owned_only: false,
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        book_format: "print",
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        search_mode: "literal",
      }),
    ).toBe(false);

    // Discover preserves search_mode and normalizes owned_only and book_format
    const discoverSemantic: SavedFilterPreset = {
      id: "semantic-discover",
      name: "Semantic discover",
      view: "discover",
      filters: normalizeFilterPresetFilters("discover", {
        q: "found family",
        owned_only: true,
        book_format: "audiobook",
        search_mode: "semantic",
      }),
    };
    expect(discoverSemantic.filters.owned_only).toBe(false);
    expect(discoverSemantic.filters.book_format).toBe("");
    expect(discoverSemantic.filters.search_mode).toBe("semantic");

    expect(
      doesPresetMatchCurrentFilters(
        discoverSemantic,
        normalizeFilterPresetFilters("discover", {
          q: "found family",
          search_mode: "semantic",
        }),
      ),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(
        discoverSemantic,
        normalizeFilterPresetFilters("discover", {
          q: "found family",
          search_mode: "literal",
        }),
      ),
    ).toBe(false);

    // Legacy 12-field presets default to owned_only: false, book_format: "", search_mode: "literal"
    const legacy = normalizeSavedFilterPresets([
      {
        id: "legacy-saved",
        name: "Legacy saved",
        view: "saved",
        filters: {
          q: "chambers",
          genre: "Sci-Fi",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "short",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: "score",
          tag: "",
        },
      },
    ]);
    expect(legacy).toHaveLength(1);
    expect(legacy[0]?.filters.owned_only).toBe(false);
    expect(legacy[0]?.filters.book_format).toBe("");
    expect(legacy[0]?.filters.search_mode).toBe("literal");
    expect(
      doesPresetMatchCurrentFilters(legacy[0]!, {
        ...legacy[0]!.filters,
        owned_only: true,
      }),
    ).toBe(false);
  });

  it("normalizes, matches, and validates Reading History presets and in-place updates", () => {
    const validated = validateNewFilterPreset({
      name: "Owned missing covers",
      view: "history",
      filters: {
        q: "  clarke ",
        genre: "Fantasy",
        length: "unknown",
        tag: "  re-read ",
        tags: ["re-read", "classic"],
        exclude_tags: ["fiction", "CLASSIC"],
        owned_only: true,
        book_format: "print",
        sort: "rating_high",
        rating: "5",
        year: "2024",
        author: "susanna clarke",
        series_key: "house",
        source: "goodreads",
        exclusion: "excluded",
        shelf_location: "Top shelf",
        inventory_status: "missing",
        copy_condition: "worn",
        acquisition_source: "Bookshop",
        recommended_by: "Alex",
        on_loan_only: true,
        on_hold_only: false,
        pace: "slow",
        moods: ["reflective", "mysterious", "reflective"],
        missing_metadata: "cover_url",
        setting_place: "London",
        setting_period: "19th century",
      },
    });
    expect(validated.ok).toBe(true);
    if (!validated.ok) return;
    expect(validated.view).toBe("history");
    expect(validated.filters.tags).toEqual(["re-read", "classic"]);
    expect(validated.filters.exclude_tags).toEqual(["fiction"]);
    expect(validated.filters.length).toBe("unknown");
    expect(validated.filters.moods).toEqual(["mysterious", "reflective"]);
    expect(validated.filters.missing_metadata).toBe("cover_url");
    expect(validated.filters.sort).toBe("rating_high");

    const historyPreset: SavedFilterPreset = {
      id: "owned-missing-covers",
      name: validated.name,
      view: "history",
      filters: validated.filters,
    };

    expect(
      doesPresetMatchCurrentFilters(historyPreset, {
        ...historyPreset.filters,
        q: "CLARKE",
        shelf_location: "top shelf",
        moods: ["reflective", "mysterious"],
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(historyPreset, {
        ...historyPreset.filters,
        missing_metadata: "page_count",
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(historyPreset, {
        ...historyPreset.filters,
        on_hold_only: true,
      }),
    ).toBe(false);

    // Updating in place allows keeping own name even at max capacity, and rejects collisions with other presets
    const atCap: SavedFilterPreset[] = [
      historyPreset,
      ...Array.from({ length: MAX_SAVED_FILTER_PRESETS - 1 }, (_, idx) => ({
        id: `other-${idx + 1}`,
        name: `Other ${idx + 1}`,
        view: "history" as const,
        filters: normalizeFilterPresetFilters("history", {}),
      })),
    ];
    const selfRename = validateUpdatedFilterPreset({
      id: historyPreset.id,
      name: "Owned missing covers",
      view: "history",
      filters: { ...historyPreset.filters, missing_metadata: "page_count" },
      existing: atCap,
    });
    expect(selfRename.ok).toBe(true);

    const dupRename = validateUpdatedFilterPreset({
      id: historyPreset.id,
      name: "other 1",
      view: "history",
      filters: historyPreset.filters,
      existing: atCap,
    });
    expect(dupRename.ok).toBe(false);
    if (!dupRename.ok) {
      expect(dupRename.error.toLowerCase()).toContain("already exists");
    }
  });

  it("persists and matches Shortlist challenge_filter on saved presets while omitting empty defaults", () => {
    const defaultSaved = normalizeFilterPresetFilters("saved", {});
    expect("challenge_filter" in defaultSaved).toBe(false);

    const anyPresetResult = validateNewFilterPreset({
      name: "Challenge shortlist",
      view: "saved",
      filters: { challenge_filter: "any" },
    });
    expect(anyPresetResult.ok).toBe(true);
    if (!anyPresetResult.ok) return;
    expect(anyPresetResult.filters.challenge_filter).toBe("any");

    const specificPreset: SavedFilterPreset = {
      id: "challenge-12",
      name: "Bingo 2026",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", { challenge_filter: "12" }),
    };
    expect(specificPreset.filters.challenge_filter).toBe("12");
    expect(
      doesPresetMatchCurrentFilters(specificPreset, {
        ...specificPreset.filters,
        challenge_filter: "12",
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(specificPreset, {
        ...specificPreset.filters,
        challenge_filter: "none",
      }),
    ).toBe(false);

    // Discover presets ignore challenge_filter
    const discoverFilters = normalizeFilterPresetFilters("discover", {
      challenge_filter: "any",
    });
    expect("challenge_filter" in discoverFilters).toBe(false);
  });

  it("persists, normalizes, and matches custom_field filters on shortlist and history presets while omitting empty defaults", () => {
    const defaultSaved = normalizeFilterPresetFilters("saved", {});
    expect("custom_field" in defaultSaved).toBe(false);
    const defaultHistory = normalizeFilterPresetFilters("history", {});
    expect("custom_field" in defaultHistory).toBe(false);

    const savedPreset: SavedFilterPreset = {
      id: "signed-shortlist",
      name: "Signed shortlist",
      view: "saved",
      filters: normalizeFilterPresetFilters("saved", {
        custom_field: {
          field: "  Signed_Copy ",
          operator: "EQ",
          value: " true ",
        },
      }),
    };
    expect(savedPreset.filters.custom_field).toEqual({
      field: "signed_copy",
      operator: "eq",
      value: "true",
    });
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        custom_field: { field: "signed_copy", operator: "eq", value: "TRUE" },
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        custom_field: { field: "signed_copy", operator: "eq", value: "false" },
      }),
    ).toBe(false);
    expect(
      doesPresetMatchCurrentFilters(savedPreset, {
        ...savedPreset.filters,
        custom_field: undefined,
      }),
    ).toBe(false);

    const historyPreset: SavedFilterPreset = {
      id: "gifts-from-alice",
      name: "Gifts from Alice",
      view: "history",
      filters: normalizeFilterPresetFilters("history", {
        custom_field: {
          field: "gift_giver",
          operator: "contains",
          value: "  Alice ",
        },
      }),
    };
    expect(historyPreset.filters.custom_field).toEqual({
      field: "gift_giver",
      operator: "contains",
      value: "Alice",
    });
    expect(
      doesPresetMatchCurrentFilters(historyPreset, {
        ...historyPreset.filters,
        custom_field: {
          field: "gift_giver",
          operator: "contains",
          value: "alice",
        },
      }),
    ).toBe(true);
    expect(
      doesPresetMatchCurrentFilters(historyPreset, {
        ...historyPreset.filters,
        custom_field: {
          field: "gift_giver",
          operator: "eq",
          value: "alice",
        },
      }),
    ).toBe(false);

    // Discover presets strip custom_field
    const discoverFilters = normalizeFilterPresetFilters("discover", {
      custom_field: { field: "signed_copy", operator: "eq", value: "true" },
    });
    expect("custom_field" in discoverFilters).toBe(false);
  });
});
