import { describe, expect, it } from "vitest";
import { formatSourcePreviewSummary } from "./source-preview";

describe("formatSourcePreviewSummary", () => {
  it("separates confirmed matches from untagged books queued for catalog audits", () => {
    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 4,
        untaggedCount: 4,
        includeGenres: "Science fiction",
      }),
    ).toBe(
      "Preview matched 0 of 4 books directly; 4 untagged books will be verified in catalog audits.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 1,
        untaggedCount: 1,
        includeGenres: "Science fiction",
      }),
    ).toBe(
      "Preview matched 0 of 1 book directly; 1 untagged book will be verified in catalog audits.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 1,
        rawCount: 2,
        untaggedCount: 1,
        includeGenres: "Science fiction",
      }),
    ).toBe(
      "Preview matched 1 of 2 books (1 untagged queued for catalog verification).",
    );
  });

  it("reports standard match counts when includeGenres is blank or no untagged items remain", () => {
    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 6,
        untaggedCount: 3,
        includeGenres: " ",
      }),
    ).toBe(
      "Preview matched 0 of 6 books. Saving zero-match filters will keep existing candidates.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 3,
        rawCount: 5,
        untaggedCount: 0,
        includeGenres: "",
      }),
    ).toBe("Preview matched 3 of 5 books.");
  });
});
