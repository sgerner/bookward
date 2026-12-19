import { describe, expect, it } from "vitest";
import {
  MAX_BOOK_QUOTE_NOTE_LENGTH,
  MAX_BOOK_QUOTE_TEXT_LENGTH,
  formatQuoteLocationBadge,
  formatQuoteTimestamp,
  normalizeBookQuoteText,
  parseBookQuoteLocation,
  parseBookQuoteNote,
  parseBookQuoteText,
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
});
