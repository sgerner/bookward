import { describe, expect, it } from "vitest";
import {
  MAX_READ_REVIEW_LENGTH,
  REVIEW_LENGTH_VALIDATION_MESSAGE,
  REVIEW_TYPE_VALIDATION_MESSAGE,
  normalizeReadReview,
  parseReadReviewFormValue,
  parseReadReviewPayload,
} from "./reading-history-reviews";
import { applyReadHistoryDelta } from "./page-state";

describe("reading-history-reviews", () => {
  it("normalizes line endings and trims whitespace", () => {
    expect(normalizeReadReview("  Line one\r\nLine two\rLine three  ")).toBe(
      "Line one\nLine two\nLine three",
    );
  });

  it("parses JSON PUT review payloads and enforces the 10,000-character limit", () => {
    expect(parseReadReviewPayload("  Great book!  ")).toEqual({
      ok: true,
      value: "Great book!",
    });
    expect(parseReadReviewPayload("")).toEqual({ ok: true, value: "" });
    expect(parseReadReviewPayload(null)).toEqual({ ok: true, value: "" });
    expect(parseReadReviewPayload(123)).toEqual({
      ok: false,
      message: REVIEW_TYPE_VALIDATION_MESSAGE,
    });
    expect(
      parseReadReviewPayload("x".repeat(MAX_READ_REVIEW_LENGTH + 1)),
    ).toEqual({
      ok: false,
      message: REVIEW_LENGTH_VALIDATION_MESSAGE,
    });
  });

  it("parses FormData review values for markRead", () => {
    expect(parseReadReviewFormValue(null)).toEqual({
      ok: true,
      value: undefined,
    });
    expect(parseReadReviewFormValue("   ")).toEqual({
      ok: true,
      value: undefined,
    });
    expect(parseReadReviewFormValue("  Loved it. ")).toEqual({
      ok: true,
      value: "Loved it.",
    });
    expect(
      parseReadReviewFormValue("y".repeat(MAX_READ_REVIEW_LENGTH + 1)),
    ).toEqual({
      ok: false,
      message: REVIEW_LENGTH_VALIDATION_MESSAGE,
    });
  });

  it("propagates review in applyReadHistoryDelta", () => {
    const result = applyReadHistoryDelta({
      history: [],
      readCount: 0,
      delta: {
        id: 42,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2024-11-18",
        review: "Haunting, quiet labyrinth story.",
      },
    });
    expect(result.readCount).toBe(1);
    expect(result.history[0]).toMatchObject({
      id: 42,
      review: "Haunting, quiet labyrinth story.",
    });
  });
});
