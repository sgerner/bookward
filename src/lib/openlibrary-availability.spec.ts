import { describe, expect, it } from "vitest";
import {
  getOpenLibraryAvailabilityBadge,
  isSafeOpenLibraryItemUrl,
  isSafePreviewUrl,
  resolveBookCanonicalIsbn,
  shouldShowOpeningLine,
} from "./openlibrary-availability.js";

describe("openlibrary-availability helpers", () => {
  it("resolves canonical ISBN-13 from isbn13 or isbn10", () => {
    expect(
      resolveBookCanonicalIsbn({ isbn13: "978-0-14-312774-1", isbn10: null }),
    ).toBe("9780143127741");
    expect(
      resolveBookCanonicalIsbn({ isbn13: null, isbn10: "0143127748" }),
    ).toBe("9780143127741");
    expect(
      resolveBookCanonicalIsbn({ isbn13: "invalid", isbn10: "" }),
    ).toBe("");
  });

  it("accepts only https://openlibrary.org and https://archive.org URLs", () => {
    expect(
      isSafeOpenLibraryItemUrl("https://openlibrary.org/books/OL1M/Piranesi"),
    ).toBe(true);
    expect(
      isSafeOpenLibraryItemUrl("https://archive.org/details/sample?view=theater"),
    ).toBe(true);

    expect(isSafeOpenLibraryItemUrl("http://openlibrary.org/books/OL1M")).toBe(
      false,
    );
    expect(
      isSafeOpenLibraryItemUrl("https://openlibrary.org.evil.com/books/OL1M"),
    ).toBe(false);
    expect(
      isSafeOpenLibraryItemUrl("https://user:pass@archive.org/details/sample"),
    ).toBe(false);
    expect(isSafeOpenLibraryItemUrl("javascript:alert(1)")).toBe(false);
  });

  it("builds badges only for free_to_read and borrowable items with safe URLs", () => {
    expect(
      getOpenLibraryAvailabilityBadge({
        isbn: "9780143127741",
        status: "free_to_read",
        label: "Free to read",
        item_url: "https://openlibrary.org/books/OL1M",
      }),
    ).toEqual({
      status: "free_to_read",
      label: "Free to read",
      href: "https://openlibrary.org/books/OL1M",
    });

    expect(
      getOpenLibraryAvailabilityBadge({
        isbn: "9780143127741",
        status: "borrowable",
        label: "Borrow on Open Library",
        item_url: "https://archive.org/details/sample",
      }),
    ).toEqual({
      status: "borrowable",
      label: "Borrow on Open Library",
      href: "https://archive.org/details/sample",
    });

    expect(
      getOpenLibraryAvailabilityBadge({
        isbn: "9780143127741",
        status: "preview",
        label: "Read preview",
        item_url: "https://archive.org/details/sample-preview",
      }),
    ).toEqual({
      status: "preview",
      label: "Read preview",
      href: "https://archive.org/details/sample-preview",
    });

    expect(
      getOpenLibraryAvailabilityBadge({
        isbn: "9780143127741",
        status: "unavailable",
        label: "",
        item_url: "",
      }),
    ).toBeNull();

    expect(
      getOpenLibraryAvailabilityBadge({
        isbn: "9780143127741",
        status: "free_to_read",
        label: "Free to read",
        item_url: "https://evil.example/books/OL1M",
      }),
    ).toBeNull();
  });

  it("validates preview URLs strictly on https openlibrary.org, archive.org, and books.google.com", () => {
    expect(
      isSafePreviewUrl("https://books.google.com/books?id=gb123&printsec=frontcover"),
    ).toBe(true);
    expect(
      isSafePreviewUrl("https://openlibrary.org/books/OL1M/Piranesi"),
    ).toBe(true);
    expect(
      isSafePreviewUrl("https://archive.org/details/sample"),
    ).toBe(true);

    expect(
      isSafePreviewUrl("http://books.google.com/books?id=gb123"),
    ).toBe(false);
    expect(
      isSafePreviewUrl("https://books.google.com.evil.com/books?id=gb123"),
    ).toBe(false);
    expect(
      isSafePreviewUrl("https://books.google.com:8443/books?id=gb123"),
    ).toBe(false);
    expect(
      isSafePreviewUrl("https://user:pass@books.google.com/books?id=gb123"),
    ).toBe(false);
    expect(isSafePreviewUrl("javascript:alert(1)")).toBe(false);
  });

  it("suppresses duplicate opening lines when they match the synopsis", () => {
    expect(
      shouldShowOpeningLine(
        "When the Moon rose in the Third Northern Hall.",
        "Piranesi's house is no ordinary building.",
      ),
    ).toBe(true);
    expect(
      shouldShowOpeningLine(
        "When the Moon rose in the Third Northern Hall.",
        "",
      ),
    ).toBe(true);
    expect(
      shouldShowOpeningLine(
        "When the Moon rose in the Third Northern Hall.",
        "When the Moon rose in the Third Northern Hall.",
      ),
    ).toBe(false);
    expect(
      shouldShowOpeningLine(
        "“When the Moon rose in the Third Northern Hall.”",
        "When the Moon rose in the Third Northern Hall.",
      ),
    ).toBe(false);
    expect(shouldShowOpeningLine("", "Some synopsis.")).toBe(false);
    expect(shouldShowOpeningLine(null, "Some synopsis.")).toBe(false);
  });
});
