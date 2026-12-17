import { describe, expect, it } from "vitest";
import {
  BOOK_FORMAT_VALIDATION_MESSAGE,
  formatBookFormatLabel,
  normalizeBookFormat,
  normalizeBookFormatFilter,
  parseBookFormatPayload,
  parseOwnedFlagQuery,
} from "./book-format.js";
import {
  buildActiveWorkspaceReloadUrl,
  buildViewUrl,
  readUrlViewState,
} from "./page-state.js";

describe("book-format helpers", () => {
  it("normalizes strictly to print, ebook, audiobook, or null", () => {
    expect(normalizeBookFormat("print")).toBe("print");
    expect(normalizeBookFormat("  EBOOK ")).toBe("ebook");
    expect(normalizeBookFormat("Audiobook")).toBe("audiobook");
    expect(normalizeBookFormat("hardcover")).toBeNull();
    expect(normalizeBookFormat("")).toBeNull();
    expect(normalizeBookFormat(null)).toBeNull();
    expect(normalizeBookFormat(123)).toBeNull();
  });

  it("normalizes filter values and labels", () => {
    expect(normalizeBookFormatFilter("ebook")).toBe("ebook");
    expect(normalizeBookFormatFilter("unknown")).toBe("");
    expect(formatBookFormatLabel("print")).toBe("Print");
    expect(formatBookFormatLabel("ebook")).toBe("Ebook");
    expect(formatBookFormatLabel("audiobook")).toBe("Audiobook");
    expect(formatBookFormatLabel(null)).toBe("");
  });

  it("validates API book_format payloads", () => {
    expect(parseBookFormatPayload(null)).toEqual({ ok: true, value: null });
    expect(parseBookFormatPayload("")).toEqual({ ok: true, value: null });
    expect(parseBookFormatPayload("  Print ")).toEqual({
      ok: true,
      value: "print",
    });
    expect(parseBookFormatPayload("scroll")).toEqual({
      ok: false,
      message: BOOK_FORMAT_VALIDATION_MESSAGE,
    });
    expect(parseBookFormatPayload(42)).toEqual({
      ok: false,
      message: BOOK_FORMAT_VALIDATION_MESSAGE,
    });
  });

  it("parses owned_only query strings", () => {
    expect(parseOwnedFlagQuery("1")).toBe(true);
    expect(parseOwnedFlagQuery("true")).toBe(true);
    expect(parseOwnedFlagQuery("yes")).toBe(true);
    expect(parseOwnedFlagQuery("0")).toBe(false);
    expect(parseOwnedFlagQuery(null)).toBe(false);
  });

  it("round-trips owned_only and book_format in shortlist URL state", () => {
    const base = new URL("http://bookward.test/?view=saved");
    const built = buildActiveWorkspaceReloadUrl({
      baseUrl: base,
      activeView: "saved",
      decisionFilter: "all",
      digestMode: false,
      ownedOnly: true,
      bookFormat: "ebook",
    });
    expect(built.searchParams.get("owned_only")).toBe("1");
    expect(built.searchParams.get("book_format")).toBe("ebook");

    const parsed = readUrlViewState(built, false);
    expect(parsed.ownedOnly).toBe(true);
    expect(parsed.bookFormat).toBe("ebook");

    const discoverUrl = buildViewUrl(built, {
      view: "discover",
      ownedOnly: true,
      bookFormat: "print",
    });
    expect(discoverUrl.searchParams.has("owned_only")).toBe(false);
    expect(discoverUrl.searchParams.has("book_format")).toBe(false);
  });
});
