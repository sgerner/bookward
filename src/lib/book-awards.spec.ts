import { describe, expect, it } from "vitest";
import {
  formatAwardBadgeText,
  matchesBookAwardFilter,
  normalizeAwardYear,
  normalizeBookAward,
  normalizeBookAwards,
  normalizeHonorLevel,
  parseBookAwardPayload,
  type BookAward,
} from "./book-awards.js";

describe("book-awards helpers", () => {
  it("normalizes honor levels case-insensitively and rejects unknown values", () => {
    expect(normalizeHonorLevel(" Winner ")).toBe("winner");
    expect(normalizeHonorLevel("SHORTLIST")).toBe("shortlist");
    expect(normalizeHonorLevel("honor")).toBe("honor");
    expect(normalizeHonorLevel("gold")).toBeNull();
    expect(normalizeHonorLevel(42)).toBeNull();
  });

  it("validates optional 4-digit award years strictly", () => {
    expect(normalizeAwardYear(null)).toEqual({ ok: true, value: null });
    expect(normalizeAwardYear("")).toEqual({ ok: true, value: null });
    expect(normalizeAwardYear(2024)).toEqual({ ok: true, value: 2024 });
    expect(normalizeAwardYear("1998")).toEqual({ ok: true, value: 1998 });
    expect(normalizeAwardYear(999).ok).toBe(false);
    expect(normalizeAwardYear("24").ok).toBe(false);
    expect(normalizeAwardYear("٢٠٢٤").ok).toBe(false);
    expect(normalizeAwardYear(true).ok).toBe(false);
  });

  it("parses and validates award payloads", () => {
    const valid = parseBookAwardPayload({
      award_name: "  Booker   Prize ",
      award_year: "2024",
      honor_level: "Shortlist",
      category: "  Fiction ",
    });
    expect(valid).toEqual({
      ok: true,
      value: {
        award_name: "Booker Prize",
        award_year: 2024,
        honor_level: "shortlist",
        category: "Fiction",
      },
    });

    expect(
      parseBookAwardPayload({ award_name: "   ", honor_level: "winner" }).ok,
    ).toBe(false);
    expect(
      parseBookAwardPayload({
        award_name: "Hugo Award",
        award_year: "202",
        honor_level: "winner",
      }).ok,
    ).toBe(false);
    expect(
      parseBookAwardPayload({
        award_name: "Hugo Award",
        honor_level: "medal",
      }).ok,
    ).toBe(false);
  });

  it("formats compact badge text and normalizes arrays", () => {
    const award = normalizeBookAward({
      id: 7,
      candidate_id: 12,
      read_id: null,
      award_name: "Hugo Award",
      award_year: 2023,
      honor_level: "winner",
      category: "Best Novel",
    });
    expect(award).not.toBeNull();
    expect(formatAwardBadgeText(award as BookAward)).toBe(
      "Hugo Award (2023, Winner, Best Novel)",
    );
    expect(
      formatAwardBadgeText({
        award_name: "Pulitzer Prize",
        award_year: null,
        honor_level: "finalist",
        category: "",
      }),
    ).toBe("Pulitzer Prize (Finalist)");
    expect(
      normalizeBookAwards([award, { award_name: "", honor_level: "winner" }]),
    ).toHaveLength(1);
  });

  it("matches award and honor level filters against the same award entry", () => {
    const awards: BookAward[] = [
      {
        id: 1,
        candidate_id: 5,
        read_id: null,
        award_name: "Hugo Award",
        award_year: 2024,
        honor_level: "winner",
        category: "Best Novel",
      },
      {
        id: 2,
        candidate_id: 5,
        read_id: null,
        award_name: "Nebula Award",
        award_year: 2024,
        honor_level: "finalist",
        category: "Novel",
      },
    ];

    expect(matchesBookAwardFilter(awards, {})).toBe(true);
    expect(matchesBookAwardFilter(awards, { award: "hugo" })).toBe(true);
    expect(
      matchesBookAwardFilter(awards, { award: "hugo", honorLevel: "winner" }),
    ).toBe(true);
    expect(
      matchesBookAwardFilter(awards, { award: "hugo", honorLevel: "finalist" }),
    ).toBe(false);
    expect(
      matchesBookAwardFilter(awards, { award: "nebula", honorLevel: "finalist" }),
    ).toBe(true);
    expect(matchesBookAwardFilter([], { honorLevel: "winner" })).toBe(false);
  });
});
