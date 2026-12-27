import { describe, expect, it } from "vitest";
import {
  getOpenLibraryAvailabilityBadge,
  isSafeOpenLibraryItemUrl,
  resolveBookCanonicalIsbn,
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
});
