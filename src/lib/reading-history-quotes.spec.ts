import { describe, expect, it } from "vitest";
import {
  MAX_BOOK_QUOTE_NOTE_LENGTH,
  MAX_BOOK_QUOTE_TAG_LENGTH,
  MAX_BOOK_QUOTE_TAGS,
  MAX_BOOK_QUOTE_TEXT_LENGTH,
  MAX_ENTITY_NOTE_LENGTH,
  formatQuoteLocationBadge,
  formatQuoteTimestamp,
  normalizeBookQuoteTag,
  normalizeBookQuoteText,
  parseBookQuoteLocation,
  parseBookQuoteNote,
  parseBookQuoteTagInput,
  parseBookQuoteTags,
  parseBookQuoteText,
  parseEntityNote,
  parseEntityNoteType,
} from "./reading-history-quotes";

describe("reading-history-quotes helpers", () => {
  it("normalizes line endings and validates quote text bounds", () => {
    expect(normalizeBookQuoteText("  Line 1\r\nLine 2\r  ")).toBe(
      "Line 1\nLine 2",
    );
    expect(parseBookQuoteText("  A quiet passage.  ")).toEqual({
      ok: true,
      value: "A quiet passage.",
    });
    expect(parseBookQuoteText("   ").ok).toBe(false);
    expect(parseBookQuoteText(123).ok).toBe(false);
    expect(parseBookQuoteText("x".repeat(MAX_BOOK_QUOTE_TEXT_LENGTH + 1)).ok).toBe(
      false,
    );
  });

  it("validates optional reflection notes", () => {
    expect(parseBookQuoteNote(null)).toEqual({ ok: true, value: "" });
    expect(parseBookQuoteNote("  Good thought \r\n")).toEqual({
      ok: true,
      value: "Good thought",
    });
    expect(parseBookQuoteNote(42).ok).toBe(false);
    expect(parseBookQuoteNote("n".repeat(MAX_BOOK_QUOTE_NOTE_LENGTH + 1)).ok).toBe(
      false,
    );
  });

  it("validates page, chapter, and percent locations", () => {
    expect(parseBookQuoteLocation(null, null)).toEqual({
      ok: true,
      location_type: null,
      location_value: null,
    });
    expect(parseBookQuoteLocation("page", "42")).toEqual({
      ok: true,
      location_type: "page",
      location_value: "42",
    });
    expect(parseBookQuoteLocation("page", "42 – 45")).toEqual({
      ok: true,
      location_type: "page",
      location_value: "42-45",
    });
    expect(parseBookQuoteLocation("chapter", "Prologue")).toEqual({
      ok: true,
      location_type: "chapter",
      location_value: "Prologue",
    });
    expect(parseBookQuoteLocation("percent", "64.5%")).toEqual({
      ok: true,
      location_type: "percent",
      location_value: "64.5",
    });

    expect(parseBookQuoteLocation("page", "45-42").ok).toBe(false);
    expect(parseBookQuoteLocation("page", "abc").ok).toBe(false);
    expect(parseBookQuoteLocation("percent", "105").ok).toBe(false);
    expect(parseBookQuoteLocation("section", "2").ok).toBe(false);
    expect(parseBookQuoteLocation(null, "42").ok).toBe(false);
    expect(parseBookQuoteLocation("page", "").ok).toBe(false);
  });

  it("formats location badges and timestamps", () => {
    expect(formatQuoteLocationBadge("page", "19")).toBe("p. 19");
    expect(formatQuoteLocationBadge("page", "19-21")).toBe("pp. 19-21");
    expect(formatQuoteLocationBadge("chapter", "3")).toBe("Ch. 3");
    expect(formatQuoteLocationBadge("percent", "45")).toBe("45%");
    expect(formatQuoteLocationBadge(null, null)).toBe("");
    expect(formatQuoteTimestamp("2026-04-12 10:15:00")).toBe("2026-04-12");
  });

  it("normalizes, deduplicates, and validates quote theme tags", () => {
    expect(normalizeBookQuoteTag("  Found   Family ")).toBe("found family");
    expect(parseBookQuoteTags(null)).toEqual({ ok: true, value: [] });
    expect(parseBookQuoteTags([" Craft ", "GRIEF", "craft", "  "])).toEqual({
      ok: true,
      value: ["craft", "grief"],
    });
    expect(parseBookQuoteTagInput(" Craft, grief,  CRAFT ,  ")).toEqual({
      ok: true,
      value: ["craft", "grief"],
    });

    expect(parseBookQuoteTags("craft").ok).toBe(false);
    expect(parseBookQuoteTags([123]).ok).toBe(false);
    expect(
      parseBookQuoteTags(["x".repeat(MAX_BOOK_QUOTE_TAG_LENGTH + 1)]).ok,
    ).toBe(false);
    expect(
      parseBookQuoteTags(
        Array.from({ length: MAX_BOOK_QUOTE_TAGS + 1 }, (_, i) => `tag-${i}`),
      ).ok,
    ).toBe(false);
  });

  it("validates entity note types and bounds", () => {
    expect(parseEntityNoteType("Author")).toEqual({ ok: true, value: "author" });
    expect(parseEntityNoteType("  SERIES ")).toEqual({
      ok: true,
      value: "series",
    });
    expect(parseEntityNoteType("publisher").ok).toBe(false);
    expect(parseEntityNoteType(123).ok).toBe(false);

    expect(parseEntityNote(null)).toEqual({ ok: true, value: "" });
    expect(parseEntityNote("  Line 1\r\nLine 2  ")).toEqual({
      ok: true,
      value: "Line 1\nLine 2",
    });
    expect(parseEntityNote(42).ok).toBe(false);
    expect(
      parseEntityNote("n".repeat(MAX_ENTITY_NOTE_LENGTH + 1)).ok,
    ).toBe(false);
  });
});
