import { describe, expect, it } from "vitest";
import {
  MAX_SETTING_FACET_LENGTH,
  collectSettingFacetOptions,
  matchesSettingPeriodFilter,
  matchesSettingPlaceFilter,
  normalizeSettingFacet,
  normalizeSettingFacets,
} from "./setting-facets.js";

describe("setting-facets helpers", () => {
  it("normalizes, deduplicates, trims, and caps setting facets", () => {
    expect(normalizeSettingFacet("  London   (England)  ")).toBe("London (England)");
    expect(normalizeSettingFacet("x".repeat(MAX_SETTING_FACET_LENGTH + 20))).toHaveLength(
      MAX_SETTING_FACET_LENGTH,
    );
    expect(normalizeSettingFacet(null)).toBe("");

    expect(
      normalizeSettingFacets(
        ["  London ", "london", "", "Paris", 42, "Vienna", "Rome"],
        3,
      ),
    ).toEqual(["London", "Paris", "Vienna"]);
  });

  it("matches setting place and period filters case-insensitively", () => {
    expect(matchesSettingPlaceFilter(["England", "London"], "")).toBe(true);
    expect(matchesSettingPlaceFilter([], "")).toBe(true);
    expect(matchesSettingPlaceFilter(["England", "London"], "london")).toBe(true);
    expect(matchesSettingPlaceFilter(["England", "London"], "France")).toBe(false);
    expect(matchesSettingPlaceFilter([], "London")).toBe(false);

    expect(matchesSettingPeriodFilter(["16th century", "Tudor"], "16TH CENTURY")).toBe(true);
    expect(matchesSettingPeriodFilter(["16th century"], "19th century")).toBe(false);
    expect(matchesSettingPeriodFilter(undefined, "16th century")).toBe(false);
  });

  it("collects facet options ordered by frequency then label and dedupes per book", () => {
    const options = collectSettingFacetOptions([
      ["London", "london", "Paris"],
      ["London", "Vienna"],
      [],
      undefined,
    ]);
    expect(options).toEqual([
      { value: "London", count: 2 },
      { value: "Paris", count: 1 },
      { value: "Vienna", count: 1 },
    ]);
  });
});
