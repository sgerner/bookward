import { describe, expect, it } from "vitest";
import {
  buildDiscoverFilterKey,
  buildRecommendationsSearchParams,
} from "./page-state";
import { formatShortlistFilterSummary } from "./printable-checklist";

describe("shortlist filters across search, fetch and print", () => {
  it("sends loan, hold and world filters with a paged search", () => {
    const params = buildRecommendationsSearchParams({
      status: "saved",
      limit: 24,
      offset: 0,
      onLoanOnly: true,
      onHoldOnly: true,
      translatedOnly: true,
      originalLanguage: "Japanese",
      country: "Japan",
    });
    expect(params.get("on_loan_only")).toBe("true");
    expect(params.get("on_hold_only")).toBe("true");
    expect(params.get("translated_only")).toBe("true");
    expect(params.get("original_language")).toBe("Japanese");
    expect(params.get("country")).toBe("Japan");
  });

  it("refetches a semantic search when a loan or world filter changes", () => {
    const base = { search: "moons", searchMode: "semantic" as const };
    const keys = [
      {},
      { onLoanOnly: true },
      { onHoldOnly: true },
      { translatedOnly: true },
      { country: "Japan" },
    ].map((filters) => buildDiscoverFilterKey({ ...base, ...filters }));
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("tells a printed checklist reader when other filters narrow it", () => {
    expect(
      formatShortlistFilterSummary({ sort: "custom", moreFilters: true }),
    ).toContain("More filters applied");
    expect(
      formatShortlistFilterSummary({ sort: "custom", onHoldOnly: true }),
    ).toContain("On hold");
  });
});
