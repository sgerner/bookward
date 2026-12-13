import { describe, expect, it } from "vitest";
import {
  buildRecommendationsSearchParams,
  matchesBookLength,
  normalizeBookLength,
} from "./page-state";

describe("book length bucket helpers", () => {
  it("normalizes valid length buckets and maps unknown values to empty string", () => {
    expect(normalizeBookLength("short")).toBe("short");
    expect(normalizeBookLength(" MEDIUM ")).toBe("medium");
    expect(normalizeBookLength("Long")).toBe("long");
    expect(normalizeBookLength("")).toBe("");
    expect(normalizeBookLength("novella")).toBe("");
    expect(normalizeBookLength(null)).toBe("");
    expect(normalizeBookLength(undefined)).toBe("");
  });

  it("matches exact page count bucket boundaries and handles null page counts", () => {
    expect(matchesBookLength(null, "")).toBe(true);
    expect(matchesBookLength(undefined, "")).toBe(true);
    expect(matchesBookLength(null, "short")).toBe(false);
    expect(matchesBookLength(0, "short")).toBe(false);
    expect(matchesBookLength(1, "short")).toBe(true);
    expect(matchesBookLength(299, "short")).toBe(true);
    expect(matchesBookLength(300, "short")).toBe(false);

    expect(matchesBookLength(299, "medium")).toBe(false);
    expect(matchesBookLength(300, "medium")).toBe(true);
    expect(matchesBookLength(499, "medium")).toBe(true);
    expect(matchesBookLength(500, "medium")).toBe(false);

    expect(matchesBookLength(499, "long")).toBe(false);
    expect(matchesBookLength(500, "long")).toBe(true);
    expect(matchesBookLength(1200, "long")).toBe(true);
  });

  it("serializes length into recommendations search params only when set", () => {
    const withLength = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      length: "medium",
    });
    expect(withLength.get("length")).toBe("medium");

    const withoutLength = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      length: "",
    });
    expect(withoutLength.has("length")).toBe(false);
  });
});
