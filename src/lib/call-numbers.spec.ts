import { describe, expect, it } from "vitest";
import {
  compareCallNumberValues,
  compareDdcValues,
  compareLccValues,
  computeDeweyBreakdown,
  extractDeweyMainClass,
  normalizeCallNumber,
  normalizeDdc,
  normalizeLcc,
  parseCallNumberPayload,
  parseDdcPayload,
  parseLccPayload,
  resolveEffectiveClassification,
} from "./call-numbers.js";
import { sortReadingHistory } from "./page-state.js";
import { computeReadingYearWrapUp } from "./reading-year-wrap-up.js";
import { sortShortlistBooks } from "./shortlist-picker.js";

describe("call-numbers normalization and parsing", () => {
  it("normalizes whitespace and rejects overly long inputs", () => {
    expect(normalizeDdc("  813.54  ")).toBe("813.54");
    expect(normalizeLcc("  PS3562 .E42  ")).toBe("PS3562 .E42");
    expect(normalizeCallNumber("  FIC   LEG  ")).toBe("FIC LEG");
    expect(normalizeDdc("   ")).toBeNull();

    expect(parseDdcPayload("813.54")).toEqual({ ok: true, value: "813.54" });
    expect(parseDdcPayload("")).toEqual({ ok: true, value: null });
    expect(parseDdcPayload("x".repeat(41)).ok).toBe(false);
    expect(parseLccPayload("x".repeat(61)).ok).toBe(false);
    expect(parseCallNumberPayload("x".repeat(81)).ok).toBe(false);
  });

  it("resolves effective classification with copy override precedence over work defaults", () => {
    expect(resolveEffectiveClassification([], "813.54", "PS3562.E42")).toEqual({
      work_ddc: "813.54",
      work_lcc: "PS3562.E42",
      ddc: "813.54",
      lcc: "PS3562.E42",
      call_number: null,
    });

    expect(
      resolveEffectiveClassification(
        [
          { is_primary: false, ddc: "999", lcc: "ZZ99", call_number: "SEC" },
          { is_primary: true, ddc: "823.92", lcc: null, call_number: "FIC CLA" },
        ],
        "813.54",
        "PS3562.E42",
      ),
    ).toEqual({
      work_ddc: "813.54",
      work_lcc: "PS3562.E42",
      ddc: "823.92",
      lcc: "PS3562.E42",
      call_number: "FIC CLA",
    });
  });
});

describe("call-number comparators and sorting", () => {
  it("compares DDC, LCC, and Call numbers naturally with unclassified last", () => {
    expect(compareDdcValues("005.133", "813.54")).toBeLessThan(0);
    expect(compareDdcValues("813.54", null)).toBeLessThan(0);
    expect(compareDdcValues(null, "813.54")).toBeGreaterThan(0);

    expect(compareLccValues("PR6000", "PS3562")).toBeLessThan(0);
    expect(compareLccValues("QA76", "QA100")).toBeLessThan(0);
    expect(compareLccValues("QA76", null)).toBeLessThan(0);

    expect(compareCallNumberValues("FIC 2", "FIC 10")).toBeLessThan(0);
    expect(compareCallNumberValues("FIC 2", null)).toBeLessThan(0);
  });

  it("sorts Reading History by effective DDC, LCC, and Call number with unclassified last", () => {
    const items = [
      {
        id: 1,
        title: "Unclassified",
        author: "Alpha",
        rating: 4,
        read_at: "2025-01-01",
        created_at: "2025-01-01",
        algorithm_score: null,
      },
      {
        id: 2,
        title: "Literature Work",
        author: "Beta",
        rating: 5,
        read_at: "2025-01-02",
        created_at: "2025-01-02",
        algorithm_score: null,
        work_ddc: "813.54",
        work_lcc: "PS3562.E42",
      },
      {
        id: 3,
        title: "Science Override",
        author: "Gamma",
        rating: 5,
        read_at: "2025-01-03",
        created_at: "2025-01-03",
        algorithm_score: null,
        work_ddc: "900.1",
        work_lcc: "QA76.73",
        copies: [
          {
            is_primary: true,
            ddc: "523.1",
            lcc: "QB981",
            call_number: "ASTRO 1",
          },
        ],
      },
    ];

    expect(sortReadingHistory(items, "ddc").map((i) => i.id)).toEqual([3, 2, 1]);
    expect(sortReadingHistory(items, "lcc").map((i) => i.id)).toEqual([2, 3, 1]);
    expect(sortReadingHistory(items, "call_number").map((i) => i.id)).toEqual([
      2, 3, 1,
    ]);
  });

  it("sorts Shortlist by effective DDC, LCC, and Call number with unclassified last", () => {
    const books = [
      { id: 1, title: "No Class", author: "A", score: 90 },
      {
        id: 2,
        title: "History",
        author: "B",
        score: 80,
        work_ddc: "940.53",
        work_lcc: "D743",
        call_number: "HIST 940",
      },
      {
        id: 3,
        title: "CS",
        author: "C",
        score: 70,
        work_ddc: "005.1",
        work_lcc: "QA76.6",
        call_number: "CS 005",
      },
    ];

    expect(sortShortlistBooks(books, "ddc").map((b) => b.id)).toEqual([3, 2, 1]);
    expect(sortShortlistBooks(books, "lcc").map((b) => b.id)).toEqual([2, 3, 1]);
    expect(sortShortlistBooks(books, "call_number").map((b) => b.id)).toEqual([
      3, 2, 1,
    ]);
  });
});

describe("Dewey 000–999 breakdown and Reading Wrap-Up integration", () => {
  it("maps DDC codes to the 10 main classes and counts unclassified books", () => {
    expect(extractDeweyMainClass("005.133")).toBe("000");
    expect(extractDeweyMainClass("813.54")).toBe("800");
    expect(extractDeweyMainClass("940.53")).toBe("900");
    expect(extractDeweyMainClass("FIC")).toBeNull();

    const breakdown = computeDeweyBreakdown([
      { work_ddc: "813.54" },
      {
        work_ddc: "813.54",
        copies: [{ is_primary: true, ddc: "523.1", lcc: null, call_number: null }],
      },
      { work_ddc: null },
    ]);

    expect(breakdown.classifiedCount).toBe(2);
    expect(breakdown.unclassifiedCount).toBe(1);
    expect(breakdown.classes.length).toBe(10);
    expect(breakdown.classes.find((c) => c.code === "800")?.count).toBe(1);
    expect(breakdown.classes.find((c) => c.code === "500")?.count).toBe(1);
  });

  it("includes deweyBreakdown in computeReadingYearWrapUp", () => {
    const wrapUp = computeReadingYearWrapUp(
      [
        {
          id: 1,
          title: "Book One",
          author: "Author A",
          read_at: "2025-03-10",
          rating: 5,
          genres: ["Fiction"],
          work_ddc: "813.54",
        },
        {
          id: 2,
          title: "Book Two",
          author: "Author B",
          read_at: "2025-06-15",
          rating: 4,
          genres: ["History"],
        },
      ],
      "2025",
    );

    expect(wrapUp.deweyBreakdown.classifiedCount).toBe(1);
    expect(wrapUp.deweyBreakdown.unclassifiedCount).toBe(1);
    expect(wrapUp.deweyBreakdown.classes.find((c) => c.code === "800")?.count).toBe(1);
  });
});
