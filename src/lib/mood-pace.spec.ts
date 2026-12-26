import { describe, expect, it } from "vitest";
import {
  DEFAULT_MOOD_STRICTNESS,
  MOOD_OPTIONS,
  MOOD_STRICTNESS_OPTIONS,
  PACE_OPTIONS,
  VALID_MOODS,
  VALID_MOOD_STRICTNESS,
  VALID_PACES,
  formatMoodLabel,
  formatPaceLabel,
  matchesMoodsAndPaceFilter,
  moodStrictnessToSliderValue,
  normalizeMoodStrictness,
  normalizeMoods,
  normalizePace,
  normalizePaceFilter,
  parseMoodsPayload,
  parsePacePayload,
  scoreMoodPaceLength,
  sliderValueToMoodStrictness,
} from "./mood-pace.js";

describe("mood-pace canonical vocabulary and helpers", () => {
  it("exposes the canonical 14 moods and 3 paces", () => {
    expect(VALID_MOODS).toHaveLength(14);
    expect(MOOD_OPTIONS).toHaveLength(14);
    expect(VALID_PACES).toEqual(["slow", "medium", "fast"]);
    expect(PACE_OPTIONS.map((opt) => opt.value)).toEqual([
      "slow",
      "medium",
      "fast",
    ]);
  });

  it("normalizes pace and moods leniently into deterministic canonical order", () => {
    expect(normalizePace("  FAST ")).toBe("fast");
    expect(normalizePace("ludicrous")).toBeNull();
    expect(normalizePace(null)).toBeNull();
    expect(normalizePaceFilter("Medium")).toBe("medium");
    expect(normalizePaceFilter("invalid")).toBe("");

    expect(
      normalizeMoods(["Tense", "dark", "tense", "unknown", 42, "adventurous"]),
    ).toEqual(["adventurous", "dark", "tense"]);
    expect(normalizeMoods(null)).toEqual([]);
  });

  it("formats display labels cleanly", () => {
    expect(formatPaceLabel("slow")).toBe("Slow");
    expect(formatPaceLabel("medium")).toBe("Medium");
    expect(formatPaceLabel("fast")).toBe("Fast");
    expect(formatPaceLabel(null)).toBe("");

    expect(formatMoodLabel("mysterious")).toBe("Mysterious");
    expect(formatMoodLabel("lighthearted")).toBe("Lighthearted");
    expect(formatMoodLabel("unknown")).toBe("");
  });

  it("strictly validates API payloads for pace and moods", () => {
    expect(parsePacePayload("Slow")).toEqual({ ok: true, value: "slow" });
    expect(parsePacePayload("")).toEqual({ ok: true, value: null });
    expect(parsePacePayload(null)).toEqual({ ok: true, value: null });
    expect(parsePacePayload("warp")).toMatchObject({ ok: false });
    expect(parsePacePayload(123)).toMatchObject({ ok: false });

    expect(parseMoodsPayload(["Tense", "dark", "tense"])).toEqual({
      ok: true,
      value: ["dark", "tense"],
    });
    expect(parseMoodsPayload([])).toEqual({ ok: true, value: [] });
    expect(parseMoodsPayload(null)).toEqual({ ok: true, value: [] });
    expect(parseMoodsPayload(["dark", "bogus"])).toMatchObject({ ok: false });
    expect(parseMoodsPayload("dark")).toMatchObject({ ok: false });
    expect(parseMoodsPayload(["dark", 99])).toMatchObject({ ok: false });
  });

  it("filters items by pace and AND-combined moods", () => {
    const book = {
      moods: ["dark", "mysterious", "reflective"],
      pace: "slow",
    };

    expect(matchesMoodsAndPaceFilter(book, [], "")).toBe(true);
    expect(matchesMoodsAndPaceFilter(book, [], "slow")).toBe(true);
    expect(matchesMoodsAndPaceFilter(book, [], "fast")).toBe(false);
    expect(matchesMoodsAndPaceFilter(book, ["dark", "reflective"], "slow")).toBe(
      true,
    );
    expect(matchesMoodsAndPaceFilter(book, ["dark", "funny"], "slow")).toBe(
      false,
    );
    expect(matchesMoodsAndPaceFilter({ moods: [], pace: null }, ["dark"], "")).toBe(
      false,
    );
  });

  it("computes soft mood, pace, and length scores matching Python parity vectors", () => {
    expect(VALID_MOOD_STRICTNESS).toEqual(["flexible", "balanced", "exact"]);
    expect(DEFAULT_MOOD_STRICTNESS).toBe("flexible");
    expect(MOOD_STRICTNESS_OPTIONS).toHaveLength(3);
    expect(normalizeMoodStrictness("Balanced")).toBe("balanced");
    expect(normalizeMoodStrictness("fuzzy")).toBe("flexible");
    expect(moodStrictnessToSliderValue("flexible")).toBe(0);
    expect(moodStrictnessToSliderValue("balanced")).toBe(1);
    expect(moodStrictnessToSliderValue("exact")).toBe(2);
    expect(sliderValueToMoodStrictness(0)).toBe("flexible");
    expect(sliderValueToMoodStrictness(1)).toBe("balanced");
    expect(sliderValueToMoodStrictness(2)).toBe("exact");

    // No active criteria -> neutral score 1.0
    const neutral = scoreMoodPaceLength(
      {
        moods: [],
        pace: null,
        page_count: null,
      },
      {},
    );
    expect(neutral.score).toBeCloseTo(1.0, 12);
    expect(neutral.passesBalanced).toBe(true);
    expect(neutral.exactMatch).toBe(true);

    // Full match across mood + pace + length
    const full = scoreMoodPaceLength(
      { moods: ["dark", "mysterious", "tense"], pace: "slow", page_count: 250 },
      { moods: ["dark", "tense"], pace: "slow", length: "short" },
    );
    expect(full.score).toBeCloseTo(1.0, 12);
    expect(full.matchedMoods).toEqual(["dark", "tense"]);
    expect(full.passesBalanced).toBe(true);
    expect(full.exactMatch).toBe(true);

    // Partial mood overlap (1 of 2), adjacent pace (slow vs medium = 0.5), near-boundary length (305 vs short = 100/106)
    const partial = scoreMoodPaceLength(
      { moods: ["dark"], pace: "medium", page_count: 305 },
      { moods: ["dark", "tense"], pace: "slow", length: "short" },
    );
    const expectedLength = 100 / 106;
    const expectedPartial = 0.5 * 0.5 + 0.25 * 0.5 + 0.25 * expectedLength;
    expect(partial.score).toBeCloseTo(expectedPartial, 12);
    expect(partial.matchedMoods).toEqual(["dark"]);
    expect(partial.paceScore).toBeCloseTo(0.5, 12);
    expect(partial.lengthScore).toBeCloseTo(expectedLength, 12);
    expect(partial.passesBalanced).toBe(true);
    expect(partial.exactMatch).toBe(false);

    // Distant length (600 pages for short) scores much lower than 305 pages
    const nearShort = scoreMoodPaceLength(
      { moods: [], pace: null, page_count: 305 },
      { length: "short" },
    );
    const farShort = scoreMoodPaceLength(
      { moods: [], pace: null, page_count: 600 },
      { length: "short" },
    );
    expect(nearShort.score).toBeCloseTo(100 / 106, 12);
    expect(farShort.score).toBeCloseTo(100 / 401, 12);
    expect(nearShort.score).toBeGreaterThan(farShort.score);
    expect(nearShort.passesBalanced).toBe(true);
    expect(farShort.passesBalanced).toBe(false);

    // Opposite pace (slow vs fast = 0.0) with no mood match fails balanced
    const mismatch = scoreMoodPaceLength(
      { moods: ["funny"], pace: "fast", page_count: 620 },
      { moods: ["dark", "tense"], pace: "slow", length: "short" },
    );
    expect(mismatch.moodScore).toBeCloseTo(0, 12);
    expect(mismatch.paceScore).toBeCloseTo(0, 12);
    expect(mismatch.passesBalanced).toBe(false);
    expect(mismatch.exactMatch).toBe(false);

    // Missing pace / page_count -> 0.0 for those dimensions
    const missing = scoreMoodPaceLength(
      { moods: ["dark"], pace: null, page_count: null },
      { moods: ["dark"], pace: "medium", length: "medium" },
    );
    expect(missing.score).toBeCloseTo(0.5, 12);
    expect(missing.passesBalanced).toBe(true);
    expect(missing.exactMatch).toBe(false);
  });
});
