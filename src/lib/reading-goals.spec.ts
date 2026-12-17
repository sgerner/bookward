import { describe, expect, it } from "vitest";
import {
  isValidReadingGoalYear,
  normalizeReadingGoals,
  validateReadingGoalInput,
} from "./reading-goals.js";

describe("reading-goals", () => {
  it("validates four-digit ASCII calendar years", () => {
    expect(isValidReadingGoalYear("2026")).toBe(true);
    expect(isValidReadingGoalYear("1999")).toBe(true);
    expect(isValidReadingGoalYear("26")).toBe(false);
    expect(isValidReadingGoalYear("0000")).toBe(false);
    expect(isValidReadingGoalYear("20266")).toBe(false);
    expect(isValidReadingGoalYear("abcd")).toBe(false);
    expect(isValidReadingGoalYear("٢٠٢٦")).toBe(false);
    expect(isValidReadingGoalYear(2026)).toBe(false);
  });

  it("normalizes stored reading_goals maps and drops malformed entries", () => {
    expect(normalizeReadingGoals(null)).toEqual({});
    expect(normalizeReadingGoals([])).toEqual({});

    const normalized = normalizeReadingGoals({
      "2024": { books_target: 12 },
      "2026": { books_target: "24", pages_target: 8000 },
      "2025": { books_target: null, pages_target: "6500" },
      "26": { books_target: 10 },
      "2023": { books_target: 0 },
      "2022": { books_target: 5001 },
      "2021": { pages_target: 1_000_001 },
      "2020": { books_target: true },
      "2019": { books_target: null, pages_target: null },
      "2018": "bad",
    });

    expect(normalized).toEqual({
      "2026": { books_target: 24, pages_target: 8000 },
      "2025": { books_target: null, pages_target: 6500 },
      "2024": { books_target: 12, pages_target: null },
    });
  });

  it("validates positive integer bounds and clear operations", () => {
    expect(
      validateReadingGoalInput({
        year: "2026",
        booksTarget: "24",
        pagesTarget: "8000",
      }),
    ).toEqual({
      ok: true,
      year: "2026",
      books_target: 24,
      pages_target: 8000,
      clear: false,
    });

    expect(
      validateReadingGoalInput({
        year: "2026",
        booksTarget: "1",
        pagesTarget: "",
      }),
    ).toEqual({
      ok: true,
      year: "2026",
      books_target: 1,
      pages_target: null,
      clear: false,
    });

    expect(
      validateReadingGoalInput({
        year: "2026",
        booksTarget: "",
        pagesTarget: "1000000",
      }),
    ).toEqual({
      ok: true,
      year: "2026",
      books_target: null,
      pages_target: 1000000,
      clear: false,
    });

    expect(
      validateReadingGoalInput({
        year: "2025",
        booksTarget: "invalid",
        pagesTarget: "-1",
        clear: true,
      }),
    ).toEqual({
      ok: true,
      year: "2025",
      books_target: null,
      pages_target: null,
      clear: true,
    });

    const invalidCases = [
      { year: "26", booksTarget: "10", pagesTarget: "" },
      { year: "2026", booksTarget: "0", pagesTarget: "" },
      { year: "2026", booksTarget: "-3", pagesTarget: "" },
      { year: "2026", booksTarget: "5001", pagesTarget: "" },
      { year: "2026", booksTarget: "12.5", pagesTarget: "" },
      { year: "2026", booksTarget: "abc", pagesTarget: "" },
      { year: "2026", booksTarget: "٢٤", pagesTarget: "" },
      { year: "2026", booksTarget: "", pagesTarget: "0" },
      { year: "2026", booksTarget: "", pagesTarget: "-100" },
      { year: "2026", booksTarget: "", pagesTarget: "1000001" },
      { year: "2026", booksTarget: "", pagesTarget: "pages" },
      { year: "2026", booksTarget: "", pagesTarget: "" },
    ];

    for (const input of invalidCases) {
      const result = validateReadingGoalInput(input);
      expect(result.ok, `Expected invalid for ${JSON.stringify(input)}`).toBe(
        false,
      );
    }
  });
});
