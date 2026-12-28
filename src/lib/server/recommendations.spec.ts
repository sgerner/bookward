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

describe("toPageBook first_publication_year forwarding", () => {
  it("preserves valid integer first_publication_year and normalizes invalid or missing values to null", () => {
    expect(
      toPageBook(makeRecommendation({ first_publication_year: 1965 }))
        .first_publication_year,
    ).toBe(1965);
    expect(
      toPageBook(makeRecommendation({ first_publication_year: 1813 }))
        .first_publication_year,
    ).toBe(1813);
    expect(
      toPageBook(makeRecommendation({ first_publication_year: null }))
        .first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(makeRecommendation()).first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(makeRecommendation({ first_publication_year: 999 }))
        .first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(makeRecommendation({ first_publication_year: 2101 }))
        .first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(makeRecommendation({ first_publication_year: 1965.5 }))
        .first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(
        makeRecommendation({
          first_publication_year: "1965" as unknown as number,
        }),
      ).first_publication_year,
    ).toBeNull();
    expect(
      toPageBook(makeRecommendation({ first_publication_year: Number.NaN }))
        .first_publication_year,
    ).toBeNull();
  });
});

describe("toPageBook structured series metadata", () => {
  it("preserves the optional starter decision from the engine", () => {
    expect(toPageBook(makeRecommendation({ is_series_starter: false })).is_series_starter).toBe(false);
    expect(toPageBook(makeRecommendation({ is_series_starter: true })).is_series_starter).toBe(true);
    expect(toPageBook(makeRecommendation()).is_series_starter).toBeUndefined();
  });
  it("forwards structured series fields and continuity badge context from the engine", () => {
    const pageBook = toPageBook(
      makeRecommendation({
        title: "Dune Messiah (Dune, #2)",
        author: "Frank Herbert",
        series_label: "Dune #2",
        series_name: "Dune",
        series_volume: "2",
        is_standalone: false,
        series_continuation: true,
        series_context: "Continues Dune (read #1)",
        known_author: true,
      }),
    );

    expect(pageBook.series_label).toBe("Dune #2");
    expect(pageBook.series_name).toBe("Dune");
    expect(pageBook.series_volume).toBe("2");
    expect(pageBook.is_standalone).toBe(false);
    expect(pageBook.series_continuation).toBe(true);
    expect(pageBook.series_context).toBe("Continues Dune (read #1)");
    expect(pageBook.known_author).toBe(true);
  });

  it("derives series_name, series_volume, and is_standalone when engine omits structured fields", () => {
    const fromTitle = toPageBook(
      makeRecommendation({
        title: "Caliban's War (The Expanse, #2)",
        genres: ["Science Fiction"],
      }),
    );
    expect(fromTitle.series_label).toBe("The Expanse #2");
    expect(fromTitle.series_name).toBe("The Expanse");
    expect(fromTitle.series_volume).toBe("2");
    expect(fromTitle.is_standalone).toBe(false);
    expect(fromTitle.series_continuation).toBe(false);
    expect(fromTitle.series_context).toBeNull();
    expect(fromTitle.known_author).toBe(false);

    const standalone = toPageBook(
      makeRecommendation({
        title: "Piranesi",
        genres: ["Fantasy"],
      }),
    );
    expect(standalone.series_label).toBeNull();
    expect(standalone.series_name).toBeNull();
    expect(standalone.series_volume).toBeNull();
    expect(standalone.is_standalone).toBe(true);
    expect(standalone.series_continuation).toBe(false);
    expect(standalone.series_context).toBeNull();
  });
});
