import { describe, expect, it } from "vitest";
import { toPageBook, type Recommendation } from "./recommendations";

function makeRecommendation(overrides: Partial<Recommendation> = {}): Recommendation {
  return {
    id: 42,
    title: "The Left Hand of Darkness",
    author: "Ursula K. Le Guin",
    description: "An envoy visits the winter world of Gethen.",
    cover_url: "https://covers.example/left-hand.jpg",
    source_url: "https://source.example/left-hand",
    release_date: "1969-03-01",
    date_kind: "published",
    genres: ["Science Fiction"],
    score: 94.5,
    explanation: ["Strong thematic match"],
    status: "saved",
    source_name: "Bookward Curated",
    ...overrides,
  };
}

describe("toPageBook saved_at forwarding", () => {
  it("forwards trimmed ISO saved_at timestamps", () => {
    const pageBook = toPageBook(
      makeRecommendation({ saved_at: " 2025-08-14T10:20:30Z " }),
    );
    expect(pageBook.saved_at).toBe("2025-08-14T10:20:30Z");
  });

  it("normalizes null or blank saved_at to null and omits undefined saved_at", () => {
    expect(toPageBook(makeRecommendation()).saved_at).toBeUndefined();
    expect(toPageBook(makeRecommendation({ saved_at: null })).saved_at).toBeNull();
    expect(toPageBook(makeRecommendation({ saved_at: "   " })).saved_at).toBeNull();
  });
});

describe("toPageBook ISBN forwarding", () => {
  it("forwards trimmed isbn13 and isbn10 values", () => {
    const pageBook = toPageBook(
      makeRecommendation({
        isbn13: " 9780441478125 ",
        isbn10: " 0441478123 ",
      }),
    );
    expect(pageBook.isbn13).toBe("9780441478125");
    expect(pageBook.isbn10).toBe("0441478123");
  });

  it("normalizes null or blank ISBNs to null and omits undefined ISBNs", () => {
    const omitted = toPageBook(makeRecommendation());
    expect(omitted.isbn13).toBeUndefined();
    expect(omitted.isbn10).toBeUndefined();

    const blank = toPageBook(
      makeRecommendation({ isbn13: "   ", isbn10: null }),
    );
    expect(blank.isbn13).toBeNull();
    expect(blank.isbn10).toBeNull();
  });
});

describe("toPageBook page_count forwarding", () => {
  it("forwards positive integer page_count and normalizes missing or invalid values to null", () => {
    expect(toPageBook(makeRecommendation({ page_count: 245 })).page_count).toBe(245);
    expect(toPageBook(makeRecommendation({ page_count: null })).page_count).toBeNull();
    expect(toPageBook(makeRecommendation()).page_count).toBeNull();
    expect(toPageBook(makeRecommendation({ page_count: 0 })).page_count).toBeNull();
    expect(toPageBook(makeRecommendation({ page_count: -12 })).page_count).toBeNull();
  });
});
