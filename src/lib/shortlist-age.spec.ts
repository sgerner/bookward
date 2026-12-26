import { describe, expect, it } from "vitest";
import {
  classifyShortlistAgeBucket,
  matchesShortlistAgeBucket,
} from "./shortlist-age.js";

const NOW_MS = Date.parse("2026-12-21T12:00:00Z");
const DAY_MS = 86_400_000;

function isoDaysAgo(days: number): string {
  return new Date(NOW_MS - days * DAY_MS).toISOString();
}

describe("classifyShortlistAgeBucket and matchesShortlistAgeBucket", () => {
  it("classifies saved_at timestamps at exact bucket boundaries", () => {
    expect(classifyShortlistAgeBucket(isoDaysAgo(0), NOW_MS)).toBe("under_30d");
    expect(classifyShortlistAgeBucket(isoDaysAgo(29.9), NOW_MS)).toBe("under_30d");
    expect(classifyShortlistAgeBucket(isoDaysAgo(30), NOW_MS)).toBe("1_to_6m");
    expect(classifyShortlistAgeBucket(isoDaysAgo(179.9), NOW_MS)).toBe("1_to_6m");
    expect(classifyShortlistAgeBucket(isoDaysAgo(180), NOW_MS)).toBe("6_to_12m");
    expect(classifyShortlistAgeBucket(isoDaysAgo(364.9), NOW_MS)).toBe("6_to_12m");
    expect(classifyShortlistAgeBucket(isoDaysAgo(365), NOW_MS)).toBe("over_1y");
    expect(classifyShortlistAgeBucket(isoDaysAgo(900), NOW_MS)).toBe("over_1y");
  });

  it("handles future timestamps, SQLite UTC strings, and missing or invalid dates", () => {
    // Clock skew into the future stays in < 30 days
    expect(classifyShortlistAgeBucket(isoDaysAgo(-5), NOW_MS)).toBe("under_30d");

    // SQLite UTC timestamp format ("YYYY-MM-DD HH:MM:SS")
    expect(classifyShortlistAgeBucket("2026-12-10 08:30:00", NOW_MS)).toBe(
      "under_30d",
    );
    expect(classifyShortlistAgeBucket("2025-01-15 10:00:00", NOW_MS)).toBe(
      "over_1y",
    );

    // Missing, blank, or invalid timestamps map to "unknown"
    expect(classifyShortlistAgeBucket(null, NOW_MS)).toBe("unknown");
    expect(classifyShortlistAgeBucket(undefined, NOW_MS)).toBe("unknown");
    expect(classifyShortlistAgeBucket("", NOW_MS)).toBe("unknown");
    expect(classifyShortlistAgeBucket("   ", NOW_MS)).toBe("unknown");
    expect(classifyShortlistAgeBucket("not-a-date", NOW_MS)).toBe("unknown");
  });

  it("matches age buckets", () => {
    expect(matchesShortlistAgeBucket(null, "", NOW_MS)).toBe(true);
    expect(matchesShortlistAgeBucket(null, "unknown", NOW_MS)).toBe(true);
    expect(matchesShortlistAgeBucket(null, "over_1y", NOW_MS)).toBe(false);
    expect(matchesShortlistAgeBucket(isoDaysAgo(200), "6_to_12m", NOW_MS)).toBe(
      true,
    );
    expect(matchesShortlistAgeBucket(isoDaysAgo(200), "over_1y", NOW_MS)).toBe(
      false,
    );
  });
});
