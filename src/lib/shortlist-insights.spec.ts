import { describe, expect, it } from "vitest";
import {
  classifyShortlistAgeBucket,
  computeShortlistInsights,
  formatShortlistAgeBucketLabel,
  matchesShortlistAgeBucket,
  type ShortlistInsightsSourceBook,
} from "./shortlist-insights.js";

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

  it("matches age buckets and returns readable labels", () => {
    expect(matchesShortlistAgeBucket(null, "", NOW_MS)).toBe(true);
    expect(matchesShortlistAgeBucket(null, "unknown", NOW_MS)).toBe(true);
    expect(matchesShortlistAgeBucket(null, "over_1y", NOW_MS)).toBe(false);
    expect(matchesShortlistAgeBucket(isoDaysAgo(200), "6_to_12m", NOW_MS)).toBe(
      true,
    );
    expect(matchesShortlistAgeBucket(isoDaysAgo(200), "over_1y", NOW_MS)).toBe(
      false,
    );

    expect(formatShortlistAgeBucketLabel("")).toBe("");
    expect(formatShortlistAgeBucketLabel("under_30d")).toBe("< 30 days");
    expect(formatShortlistAgeBucketLabel("1_to_6m")).toBe("1-6 months");
    expect(formatShortlistAgeBucketLabel("6_to_12m")).toBe("6-12 months");
    expect(formatShortlistAgeBucketLabel("over_1y")).toBe("1+ year");
    expect(formatShortlistAgeBucketLabel("unknown")).toBe("Unknown date");
  });
});

describe("computeShortlistInsights", () => {
  it("returns zeroed summary for an empty shortlist", () => {
    const summary = computeShortlistInsights([], { nowMs: NOW_MS });
    expect(summary.totalBooks).toBe(0);
    expect(summary.ownedCount).toBe(0);
    expect(summary.ownedPercentage).toBe(0);
    expect(summary.staleCount).toBe(0);
    expect(summary.totalAudioMinutes).toBe(0);
    expect(summary.booksWithAudioDuration).toBe(0);
    expect(summary.ageBuckets.every((b) => b.count === 0)).toBe(true);
    expect(summary.formatBuckets.every((b) => b.count === 0)).toBe(true);
    expect(summary.lengthBuckets.every((b) => b.count === 0)).toBe(true);
    expect(summary.topGenres).toEqual([]);
    expect(summary.paceBuckets.every((b) => b.count === 0)).toBe(true);
    expect(summary.topMoods).toEqual([]);
  });

  it("computes accurate totals, owned share, stale count, and composition buckets", () => {
    const books: ShortlistInsightsSourceBook[] = [
      {
        saved_at: isoDaysAgo(10),
        owned: true,
        book_format: "print",
        page_count: 240,
        genres: ["Sci-Fi", "sci-fi", "Mystery"],
        pace: "fast",
        moods: ["tense", "mysterious"],
      },
      {
        saved_at: isoDaysAgo(90),
        owned: false,
        book_format: "ebook",
        page_count: 350,
        genres: ["Mystery", "Literary Fiction"],
        pace: "medium",
        moods: ["reflective", "mysterious"],
      },
      {
        saved_at: isoDaysAgo(210),
        owned: true,
        book_format: "audiobook",
        page_count: 540,
        audio_minutes: 720,
        genres: ["Fantasy", "Sci-Fi"],
        pace: "slow",
        moods: ["dark", "mysterious"],
      },
      {
        saved_at: isoDaysAgo(420),
        owned: false,
        book_format: null,
        page_count: null,
        audio_minutes: null,
        genres: ["Fantasy"],
        pace: null,
        moods: [],
      },
      {
        saved_at: "invalid-timestamp",
        owned: true,
        book_format: "audiobook",
        page_count: 0,
        audio_minutes: 480,
        genres: ["  Sci-Fi  ", "History"],
        pace: "fast",
        moods: ["informative"],
      },
    ];

    const summary = computeShortlistInsights(books, { nowMs: NOW_MS });

    expect(summary.totalBooks).toBe(5);
    expect(summary.ownedCount).toBe(3);
    expect(summary.ownedPercentage).toBe(60);
    // 210 days (6-12m) + 420 days (1+ year) = 2 stale books
    expect(summary.staleCount).toBe(2);
    expect(summary.totalAudioMinutes).toBe(1200);
    expect(summary.booksWithAudioDuration).toBe(2);

    expect(summary.ageBuckets.map((b) => [b.key, b.count])).toEqual([
      ["under_30d", 1],
      ["1_to_6m", 1],
      ["6_to_12m", 1],
      ["over_1y", 1],
      ["unknown", 1],
    ]);
    expect(summary.ageBuckets.reduce((sum, b) => sum + b.count, 0)).toBe(5);

    expect(summary.formatBuckets.map((b) => [b.key, b.count])).toEqual([
      ["print", 1],
      ["ebook", 1],
      ["audiobook", 2],
      ["unspecified", 1],
    ]);
    expect(summary.formatBuckets.reduce((sum, b) => sum + b.count, 0)).toBe(5);

    expect(summary.lengthBuckets.map((b) => [b.key, b.count])).toEqual([
      ["short", 1],
      ["medium", 1],
      ["long", 1],
      ["unknown", 2],
    ]);
    expect(summary.lengthBuckets.reduce((sum, b) => sum + b.count, 0)).toBe(5);

    // Deduplicated per book, sorted by count desc then name asc
    expect(summary.topGenres.map((g) => [g.name, g.count])).toEqual([
      ["Sci-Fi", 3],
      ["Fantasy", 2],
      ["Mystery", 2],
      ["History", 1],
      ["Literary Fiction", 1],
    ]);

    expect(summary.paceBuckets.map((p) => [p.key, p.count])).toEqual([
      ["slow", 1],
      ["medium", 1],
      ["fast", 2],
    ]);

    expect(summary.topMoods.map((m) => [m.key, m.count])).toEqual([
      ["mysterious", 3],
      ["dark", 1],
      ["informative", 1],
      ["reflective", 1],
      ["tense", 1],
    ]);
  });

  it("caps topGenres and topMoods when configured", () => {
    const books: ShortlistInsightsSourceBook[] = [
      {
        genres: ["Alpha", "Beta", "Gamma", "Delta"],
        moods: ["dark", "funny", "hopeful", "tense"],
      },
    ];
    const summary = computeShortlistInsights(books, {
      nowMs: NOW_MS,
      maxTopGenres: 2,
      maxTopMoods: 2,
    });
    expect(summary.topGenres).toHaveLength(2);
    expect(summary.topMoods).toHaveLength(2);
  });

  it("computes playback-adjusted audio totals and personal time-budget buckets", () => {
    const books: ShortlistInsightsSourceBook[] = [
      // 240p print: 6h at 40 pph (4_to_8h), 3h at 80 pph (under_4h)
      { book_format: "print", page_count: 240 },
      // 600m audiobook: 10h at 1.0x (8_to_15h), 6h 40m at 1.5x (4_to_8h)
      { book_format: "audiobook", audio_minutes: 600 },
      // 900p print: 22.5h at 40 pph (over_15h), 11.25h at 80 pph (8_to_15h)
      { book_format: "print", page_count: 900 },
      // Unknown length
      { book_format: null, page_count: null, audio_minutes: null },
    ];

    const defaultSummary = computeShortlistInsights(books, { nowMs: NOW_MS });
    expect(defaultSummary.totalAudioMinutes).toBe(600);
    expect(defaultSummary.adjustedAudioMinutes).toBe(600);
    expect(defaultSummary.timeBudgetBuckets.map((b) => [b.key, b.count])).toEqual([
      ["under_4h", 0],
      ["4_to_8h", 1],
      ["8_to_15h", 1],
      ["over_15h", 1],
      ["unknown", 1],
    ]);

    const fastSummary = computeShortlistInsights(books, {
      nowMs: NOW_MS,
      speedPreferences: { pagesPerHour: 80, audioPlaybackSpeed: 1.5 },
    });
    expect(fastSummary.totalAudioMinutes).toBe(600);
    expect(fastSummary.adjustedAudioMinutes).toBe(400);
    expect(fastSummary.speedPreferences).toEqual({
      pagesPerHour: 80,
      audioPlaybackSpeed: 1.5,
    });
    expect(fastSummary.timeBudgetBuckets.map((b) => [b.key, b.count])).toEqual([
      ["under_4h", 1],
      ["4_to_8h", 1],
      ["8_to_15h", 1],
      ["over_15h", 0],
      ["unknown", 1],
    ]);
  });
});
