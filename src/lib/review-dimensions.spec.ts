import { describe, expect, it } from "vitest";
import {
  REVIEW_DIMENSIONS,
  areReviewDimensionsEqual,
  countReviewDimensions,
  formatReviewDimensionScore,
  hasReviewDimensions,
  normalizeReviewDimensions,
  parseReviewDimensionsFormValue,
  parseReviewDimensionsPayload,
} from "./review-dimensions";

describe("review-dimensions helpers", () => {
  it("normalizes canonical keys in fixed order and ignores invalid entries", () => {
    expect(REVIEW_DIMENSIONS).toEqual([
      "plot",
      "characters",
      "writing",
      "atmosphere",
    ]);

    expect(
      normalizeReviewDimensions({
        Atmosphere: 5,
        plot: 4.5,
        writing: "3.75",
        characters: null,
        unknown: 4,
      }),
    ).toEqual({
      plot: 4.5,
      writing: 3.75,
      atmosphere: 5,
    });

    expect(Object.keys(normalizeReviewDimensions({ atmosphere: 4, plot: 3 }))).toEqual([
      "plot",
      "atmosphere",
    ]);
    expect(normalizeReviewDimensions(null)).toEqual({});
    expect(normalizeReviewDimensions(["plot"])).toEqual({});
  });

  it("strictly validates API payloads and clears on null or empty object", () => {
    expect(parseReviewDimensionsPayload(null)).toEqual({ ok: true, value: {} });
    expect(parseReviewDimensionsPayload({})).toEqual({ ok: true, value: {} });
    expect(
      parseReviewDimensionsPayload({
        plot: 4.25,
        characters: null,
        writing: 5,
        atmosphere: 0.25,
      }),
    ).toEqual({
      ok: true,
      value: { plot: 4.25, writing: 5, atmosphere: 0.25 },
    });

    for (const invalid of [
      ["plot"],
      "plot",
      123,
      { pacing: 4 },
      { plot: 0 },
      { plot: -1 },
      { plot: 5.25 },
      { plot: 3.33 },
      { plot: true },
      { plot: "" },
      { plot: "abc" },
      { plot: 4, Plot: 3 },
    ]) {
      expect(parseReviewDimensionsPayload(invalid).ok).toBe(false);
    }
  });

  it("parses serialized form data values cleanly", () => {
    expect(parseReviewDimensionsFormValue(null)).toEqual({
      ok: true,
      value: undefined,
    });
    expect(parseReviewDimensionsFormValue("")).toEqual({
      ok: true,
      value: undefined,
    });
    expect(
      parseReviewDimensionsFormValue('{"atmosphere":4.5,"plot":3.25}'),
    ).toEqual({
      ok: true,
      value: { plot: 3.25, atmosphere: 4.5 },
    });
    expect(parseReviewDimensionsFormValue("{bad json")).toMatchObject({
      ok: false,
    });
    expect(parseReviewDimensionsFormValue('{"pacing":4}')).toMatchObject({
      ok: false,
    });
  });

  it("computes counts, formatting, and equality", () => {
    expect(hasReviewDimensions({})).toBe(false);
    expect(hasReviewDimensions({ plot: 4.5 })).toBe(true);
    expect(countReviewDimensions({ plot: 4.5, writing: 5 })).toBe(2);
    expect(formatReviewDimensionScore(4)).toBe("4");
    expect(formatReviewDimensionScore(4.25)).toBe("4.25");
    expect(
      areReviewDimensionsEqual({ plot: 4, writing: 5 }, { writing: 5, plot: 4 }),
    ).toBe(true);
    expect(
      areReviewDimensionsEqual({ plot: 4 }, { plot: 4.25 }),
    ).toBe(false);
  });
});
