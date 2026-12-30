import { buildViewUrl, readUrlViewState } from "./page-state.js";
import { describe, expect, it } from "vitest";
import {
  WORLD_REGIONS,
  computeWorldCoverageSummary,
  countryToRegion,
  isTranslatedBook,
  matchesWorldCoverageFilter,
  normalizeCountry,
  normalizeOriginalLanguage,
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "./world-coverage.js";

describe("world-coverage helpers", () => {
  it("normalizes ISO language codes, BCP-47 tags, and aliases", () => {
    expect(normalizeOriginalLanguage("ja")).toBe("Japanese");
    expect(normalizeOriginalLanguage("jpn")).toBe("Japanese");
    expect(normalizeOriginalLanguage("fr-FR")).toBe("French");
    expect(normalizeOriginalLanguage("español")).toBe("Spanish");
    expect(normalizeOriginalLanguage("EN-US")).toBe("English");
    expect(normalizeOriginalLanguage("und")).toBeNull();
    expect(normalizeOriginalLanguage("   ")).toBeNull();
    expect(normalizeOriginalLanguage("Esperanto")).toBe("Esperanto");
  });

  it("validates original_language payloads", () => {
    expect(parseOriginalLanguagePayload(null)).toEqual({ ok: true, value: null });
    expect(parseOriginalLanguagePayload("de")).toEqual({
      ok: true,
      value: "German",
    });
    expect(parseOriginalLanguagePayload(123).ok).toBe(false);
    expect(parseOriginalLanguagePayload("a".repeat(81)).ok).toBe(false);
  });

  it("normalizes countries and maps them to world regions", () => {
    expect(normalizeCountry("JP")).toBe("Japan");
    expect(normalizeCountry("JPN")).toBe("Japan");
    expect(normalizeCountry("USA")).toBe("United States");
    expect(normalizeCountry("UK")).toBe("United Kingdom");
    expect(normalizeCountry("South Korea")).toBe("South Korea");
    expect(normalizeCountry("unknown")).toBeNull();

    expect(countryToRegion("Japan")).toBe("Asia");
    expect(countryToRegion("Nigeria")).toBe("Africa");
    expect(countryToRegion("Poland")).toBe("Europe");
    expect(countryToRegion("Mexico")).toBe("North America");
    expect(countryToRegion("Brazil")).toBe("South America");
    expect(countryToRegion("New Zealand")).toBe("Oceania");
    expect(countryToRegion("Atlantis")).toBeNull();
  });

  it("validates country payloads", () => {
    expect(parseCountryPayload(null)).toEqual({ ok: true, value: null });
    expect(parseCountryPayload("fr")).toEqual({ ok: true, value: "France" });
    expect(parseCountryPayload(42).ok).toBe(false);
    expect(parseCountryPayload("x".repeat(101)).ok).toBe(false);
  });

  it("detects translated books from translator or non-English original_language", () => {
    expect(isTranslatedBook({ translator: "Emily Wilson" })).toBe(true);
    expect(isTranslatedBook({ original_language: "Japanese" })).toBe(true);
    expect(isTranslatedBook({ original_language: "ja" })).toBe(true);
    expect(isTranslatedBook({ original_language: "English" })).toBe(false);
    expect(
      isTranslatedBook({ original_language: "English", translator: "Someone" }),
    ).toBe(true);
    expect(isTranslatedBook({})).toBe(false);
  });

  it("matches world coverage filter criteria", () => {
    const jpBook = {
      original_language: "Japanese",
      country: "Japan",
      translator: "Philip Gabriel",
    };
    const enBook = {
      original_language: "English",
      country: "Ireland",
      translator: null,
    };

    expect(matchesWorldCoverageFilter(jpBook, { translatedOnly: true })).toBe(
      true,
    );
    expect(matchesWorldCoverageFilter(enBook, { translatedOnly: true })).toBe(
      false,
    );
    expect(
      matchesWorldCoverageFilter(jpBook, { originalLanguage: "ja" }),
    ).toBe(true);
    expect(
      matchesWorldCoverageFilter(jpBook, { country: "JP" }),
    ).toBe(true);
    expect(
      matchesWorldCoverageFilter(enBook, { country: "Japan" }),
    ).toBe(false);
  });

  it("computes lifetime and yearly world coverage summaries", () => {
    const summary = computeWorldCoverageSummary([
      { original_language: "ja", country: "JP", translator: "Jay Rubin" },
      { original_language: "Japanese", country: "Japan" },
      { original_language: "Spanish", country: "Argentina" },
      { original_language: "English", country: "Nigeria" },
      { original_language: null, country: null, translator: null },
    ]);

    expect(summary.totalBooks).toBe(5);
    expect(summary.translatedCount).toBe(3);
    expect(summary.translatedPercentage).toBeCloseTo(60, 5);
    expect(summary.languageTaggedCount).toBe(4);
    expect(summary.distinctLanguageCount).toBe(3);
    expect(summary.topLanguages[0]).toMatchObject({
      name: "Japanese",
      count: 2,
    });
    expect(summary.countryTaggedCount).toBe(4);
    expect(summary.distinctCountryCount).toBe(3);
    expect(summary.coveredRegionCount).toBe(3);
    expect(summary.regions.map((r) => r.region)).toEqual([...WORLD_REGIONS]);
    expect(summary.regions.find((r) => r.region === "Asia")).toMatchObject({
      count: 2,
      distinctCountries: 1,
    });
    expect(
      summary.regions.find((r) => r.region === "South America"),
    ).toMatchObject({
      count: 1,
      distinctCountries: 1,
    });
    expect(summary.regions.find((r) => r.region === "Africa")).toMatchObject({
      count: 1,
      distinctCountries: 1,
    });
    expect(summary.hasAnyCoverage).toBe(true);
  });
});

describe("world filters in the view URL", () => {
  const base = new URL("http://localhost/");

  it("round-trips discover and shortlist filters", () => {
    for (const view of ["discover", "saved"] as const) {
      const url = buildViewUrl(base, {
        view,
        translatedOnly: true,
        originalLanguage: "Japanese ",
        country: "Japan",
      });
      expect(readUrlViewState(url)).toMatchObject({
        translatedOnly: true,
        originalLanguage: "Japanese",
        country: "Japan",
      });
    }
  });

  it("drops them once cleared or in other views", () => {
    const filtered = buildViewUrl(base, { view: "discover", country: "Japan" });
    expect(buildViewUrl(filtered, { view: "discover" }).search).toBe("");
    expect(
      buildViewUrl(filtered, { view: "sources", country: "Japan" }).searchParams.has(
        "country",
      ),
    ).toBe(false);
  });

  it("filters books by countryFamiliarity and excludes missing or ignored countries", () => {
    const readCountries = new Set(["japan", "united states"]);

    expect(
      matchesWorldCoverageFilter(
        { country: "Nigeria" },
        { countryFamiliarity: "new_countries", readCountries },
      ),
    ).toBe(true);
    expect(
      matchesWorldCoverageFilter(
        { country: "USA" },
        { countryFamiliarity: "new_countries", readCountries },
      ),
    ).toBe(false);
    expect(
      matchesWorldCoverageFilter(
        { country: "USA" },
        { countryFamiliarity: "read_countries", readCountries },
      ),
    ).toBe(true);
    expect(
      matchesWorldCoverageFilter(
        { country: "Nigeria" },
        { countryFamiliarity: "read_countries", readCountries },
      ),
    ).toBe(false);
    expect(
      matchesWorldCoverageFilter(
        { country: null },
        { countryFamiliarity: "new_countries", readCountries },
      ),
    ).toBe(false);
    expect(
      matchesWorldCoverageFilter(
        { country: "unknown" },
        { countryFamiliarity: "read_countries", readCountries },
      ),
    ).toBe(false);
    expect(
      matchesWorldCoverageFilter(
        { country: null },
        { countryFamiliarity: "all", readCountries },
      ),
    ).toBe(true);
  });
});
