import { describe, expect, it } from "vitest";
import {
  countSelectedTraits,
  createEmptyTraitMixerSelection,
  deriveBookLengthTrait,
  derivePublicationEraDecade,
  extractBookTraits,
  matchesExcludedAuthor,
  toggleGenreSelection,
  toggleMoodSelection,
  toggleSingleTrait,
} from "./book-trait-mixer";

describe("book-trait-mixer", () => {
  it("extracts all supported traits and computes selectable count", () => {
    const traits = extractBookTraits({
      author: "  Susanna Clarke  ",
      genres: ["Fantasy", "Historical Fiction", "fantasy", " "],
      moods: ["dark", "mysterious", "invalid-mood"],
      pace: "fast",
      setting_places: ["London", "Venice", "london"],
      setting_periods: ["Victorian era", "19th century"],
      first_publication_year: 2004,
      page_count: 540,
      original_language: "en",
    });

    expect(traits.author).toBe("Susanna Clarke");
    expect(traits.genres).toEqual(["Fantasy", "Historical Fiction"]);
    expect(traits.moods).toEqual(["dark", "mysterious"]);
    expect(traits.pace).toBe("fast");
    expect(traits.settingPlaces).toEqual(["London", "Venice"]);
    expect(traits.settingPeriods).toEqual(["Victorian era", "19th century"]);
    expect(traits.era).toEqual({ start: 2000, end: 2009, label: "2000s" });
    expect(traits.length).toEqual({ bucket: "long", label: "Long (500+ pages)" });
    expect(traits.originalLanguage).toBe("English");
    expect(traits.selectableTraitCount).toBe(12);
    expect(traits.hasEnoughTraits).toBe(true);
  });

  it("hides mixer when book has fewer than two selectable traits even with an author", () => {
    const zeroTraits = extractBookTraits({ author: "Jane Doe" });
    expect(zeroTraits.selectableTraitCount).toBe(0);
    expect(zeroTraits.hasEnoughTraits).toBe(false);

    const oneTrait = extractBookTraits({
      author: "Jane Doe",
      genres: ["Mystery"],
      moods: [],
      pace: null,
      setting_places: [],
      setting_periods: [],
      first_publication_year: null,
      page_count: null,
      original_language: null,
    });
    expect(oneTrait.selectableTraitCount).toBe(1);
    expect(oneTrait.hasEnoughTraits).toBe(false);

    const twoTraits = extractBookTraits({
      genres: ["Mystery"],
      pace: "slow",
    });
    expect(twoTraits.selectableTraitCount).toBe(2);
    expect(twoTraits.hasEnoughTraits).toBe(true);
  });

  it("derives publication era decade safely and rejects out-of-range years", () => {
    expect(derivePublicationEraDecade(1897)).toEqual({
      start: 1890,
      end: 1899,
      label: "1890s",
    });
    expect(derivePublicationEraDecade(2100)).toEqual({
      start: 2100,
      end: 2100,
      label: "2100s",
    });
    expect(derivePublicationEraDecade(999)).toBeNull();
    expect(derivePublicationEraDecade(2101)).toBeNull();
    expect(derivePublicationEraDecade(1995.5)).toBeNull();
    expect(derivePublicationEraDecade(null)).toBeNull();
  });

  it("derives length buckets matching matchesBookLength thresholds", () => {
    expect(deriveBookLengthTrait(180)?.bucket).toBe("short");
    expect(deriveBookLengthTrait(299)?.bucket).toBe("short");
    expect(deriveBookLengthTrait(300)?.bucket).toBe("medium");
    expect(deriveBookLengthTrait(499)?.bucket).toBe("medium");
    expect(deriveBookLengthTrait(500)?.bucket).toBe("long");
    expect(deriveBookLengthTrait(0)).toBeNull();
    expect(deriveBookLengthTrait(-10)).toBeNull();
    expect(deriveBookLengthTrait(null)).toBeNull();
  });

  it("toggles multi-select genres and moods and single-select facets cleanly", () => {
    let genres = toggleGenreSelection([], "Fantasy");
    genres = toggleGenreSelection(genres, "Mystery");
    expect(genres).toEqual(["Fantasy", "Mystery"]);
    genres = toggleGenreSelection(genres, "fantasy");
    expect(genres).toEqual(["Mystery"]);

    let moods = toggleMoodSelection([], "tense");
    moods = toggleMoodSelection(moods, "dark");
    expect(moods).toEqual(["dark", "tense"]);
    moods = toggleMoodSelection(moods, "dark");
    expect(moods).toEqual(["tense"]);

    expect(toggleSingleTrait("", "London")).toBe("London");
    expect(toggleSingleTrait("London", "Venice")).toBe("Venice");
    expect(toggleSingleTrait("Venice", "venice")).toBe("");
  });

  it("counts selected traits including optional excludeAuthor", () => {
    const selection = createEmptyTraitMixerSelection();
    expect(countSelectedTraits(selection)).toBe(0);

    selection.genres = ["Fantasy", "Mystery"];
    selection.moods = ["dark"];
    selection.pace = "fast";
    selection.settingPlace = "London";
    selection.settingPeriod = "Victorian era";
    selection.era = { start: 1990, end: 1999, label: "1990s" };
    selection.length = "medium";
    selection.originalLanguage = "French";
    expect(countSelectedTraits(selection)).toBe(9);

    selection.excludeAuthor = true;
    expect(countSelectedTraits(selection)).toBe(10);
  });

  it("matches excluded authors across name formatting and non-Latin scripts", () => {
    expect(matchesExcludedAuthor("Ursula K. Le Guin", "Le Guin, Ursula K.")).toBe(true);
    expect(matchesExcludedAuthor("Elena Rostova", "elena rostova")).toBe(true);
    expect(matchesExcludedAuthor("Haruki Sato", "Elena Rostova")).toBe(false);
    expect(matchesExcludedAuthor("村上春樹", "村上春樹")).toBe(true);
    expect(matchesExcludedAuthor("Elena Rostova", "")).toBe(false);
    expect(matchesExcludedAuthor("", "Elena Rostova")).toBe(false);
  });
});
