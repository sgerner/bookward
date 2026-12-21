import { describe, expect, it } from "vitest";
import {
  MOOD_OPTIONS,
  PACE_OPTIONS,
  VALID_MOODS,
  VALID_PACES,
  formatMoodLabel,
  formatPaceLabel,
  matchesMoodsAndPaceFilter,
  normalizeMoods,
  normalizePace,
  normalizePaceFilter,
  parseMoodsPayload,
  parsePacePayload,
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
});
