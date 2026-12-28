import { describe, expect, it } from "vitest";
import {
  canonicalIsbn,
  formatReadContributors,
  looksLikeIsbnQuery,
  matchesIsbnSearch,
  matchesReadingHistorySearch,
  normalizeIsbnIdentifier,
} from "./reading-history-metadata.js";

describe("reading-history-metadata", () => {
  it("normalizes and canonicalizes ISBN-10 and ISBN-13 identifiers mirroring engine/afterword_engine/isbn.py", () => {
    expect(normalizeIsbnIdentifier("978-0-306-40615-7")).toBe("9780306406157");
    expect(normalizeIsbnIdentifier("0-8044-2957-x")).toBe("080442957X");

    // Valid ISBN-10 -> canonical 978 ISBN-13
    expect(canonicalIsbn("0-306-40615-2")).toBe("9780306406157");
    expect(canonicalIsbn("0306406152")).toBe("9780306406157");
    // Valid ISBN-10 with X check digit -> canonical 978 ISBN-13
    expect(canonicalIsbn("0-8044-2957-X")).toBe("9780804429573");
    expect(canonicalIsbn("080442957x")).toBe("9780804429573");

    // Valid ISBN-13 -> unchanged digits
    expect(canonicalIsbn("978-0-06-085398-3")).toBe("9780060853983");
    expect(canonicalIsbn("9780060853983")).toBe("9780060853983");

    // Invalid checksums or lengths -> empty string
    expect(canonicalIsbn("0-306-40615-3")).toBe("");
    expect(canonicalIsbn("978-0-06-085398-4")).toBe("");
    expect(canonicalIsbn("12345")).toBe("");
    expect(canonicalIsbn(null)).toBe("");
  });

  it("formats primary and additional contributors while preserving suffixes and deduplicating", () => {
    expect(formatReadContributors("Emily St. John Mandel", "")).toBe(
      "Emily St. John Mandel",
    );
    expect(formatReadContributors("Emily St. John Mandel", null)).toBe(
      "Emily St. John Mandel",
    );
    expect(
      formatReadContributors("Terry Pratchett", "Neil Gaiman"),
    ).toBe("Terry Pratchett, Neil Gaiman");
    expect(
      formatReadContributors(
        "Amal El-Mohtar",
        "Max Gladstone, Amal El-Mohtar",
      ),
    ).toBe("Amal El-Mohtar, Max Gladstone");
    expect(
      formatReadContributors(
        "Martin Luther King, Jr.",
        "Coretta Scott King, Robert Downey, III",
      ),
    ).toBe("Martin Luther King, Jr., Coretta Scott King, Robert Downey, III");
  });

  it("matches raw or hyphenated ISBN-10 and ISBN-13 queries without false positives on text words", () => {
    // Stored ISBN-13 matched by hyphenated/raw ISBN-10 and ISBN-13
    expect(matchesIsbnSearch("9780060853983", "0-06-085398-0")).toBe(true);
    expect(matchesIsbnSearch("9780060853983", "0060853980")).toBe(true);
    expect(matchesIsbnSearch("9780060853983", "978-0-06-085398-3")).toBe(true);
    expect(matchesIsbnSearch("9780060853983", "ISBN 0-06-085398-0")).toBe(true);

    // Stored ISBN-13 whose ISBN-10 ends in X matched by lowercase/hyphenated ISBN-10
    expect(matchesIsbnSearch("9780804429573", "0-8044-2957-x")).toBe(true);
    // Stored ISBN-10 matched by canonical ISBN-13
    expect(matchesIsbnSearch("080442957X", "978-0-8044-2957-3")).toBe(true);

    // Non-ISBN word containing 'x' must not match an X-check ISBN
    expect(matchesIsbnSearch("9780804429573", "Xenogenesis")).toBe(false);
    expect(matchesIsbnSearch(null, "9780060853983")).toBe(false);
  });

  it("matches Reading History search across title, primary author, co-authors, ISBNs, and formatted source labels", () => {
    const item = {
      title: "Good Omens",
      author: "Terry Pratchett",
      additional_authors: "Neil Gaiman",
      isbn: "9780060853983",
      source: "goodreads_csv",
    };

    expect(matchesReadingHistorySearch(item, "")).toBe(true);
    expect(matchesReadingHistorySearch(item, "Good Omens")).toBe(true);
    expect(matchesReadingHistorySearch(item, "Pratchett")).toBe(true);
    expect(matchesReadingHistorySearch(item, "Neil Gaiman")).toBe(true);
    expect(matchesReadingHistorySearch(item, "0-06-085398-0")).toBe(true);
    expect(matchesReadingHistorySearch(item, "978-0-06-085398-3")).toBe(true);
    expect(matchesReadingHistorySearch(item, "Goodreads CSV")).toBe(true);
    expect(matchesReadingHistorySearch(item, "goodreads_csv")).toBe(true);
    expect(matchesReadingHistorySearch(item, "Xenogenesis")).toBe(false);

    const historicalManual = {
      title: "This Is How You Lose the Time War",
      author: "Amal El-Mohtar",
      additional_authors: "Max Gladstone",
      isbn: null,
      source: "manual_history",
    };
    expect(
      matchesReadingHistorySearch(historicalManual, "Past read added in Bookward"),
    ).toBe(true);
    expect(matchesReadingHistorySearch(historicalManual, "Max Gladstone")).toBe(
      true,
    );

    const translatedAudiobook = {
      title: "The Three-Body Problem",
      author: "Cixin Liu",
      narrator: "Luke Daniels",
      translator: "Ken Liu",
      isbn: null,
      source: "storygraph_csv",
    };
    expect(matchesReadingHistorySearch(translatedAudiobook, "luke daniels")).toBe(
      true,
    );
    expect(matchesReadingHistorySearch(translatedAudiobook, "KEN LIU")).toBe(
      true,
    );
    expect(matchesReadingHistorySearch(translatedAudiobook, "Moira Quirk")).toBe(
      false,
    );

    const reviewedRead = {
      title: "Piranesi",
      author: "Susanna Clarke",
      isbn: null,
      review: "Captures quiet solitude inside the endless House of statues.",
      source: "manual_history",
    };
    expect(matchesReadingHistorySearch(reviewedRead, "solitude")).toBe(true);
    expect(matchesReadingHistorySearch(reviewedRead, "ENDLESS HOUSE")).toBe(true);
    expect(matchesReadingHistorySearch(reviewedRead, "nonexistent phrase")).toBe(
      false,
    );
  });

  it("identifies ISBN-like search queries without false positives on numeric titles", () => {
    expect(looksLikeIsbnQuery("9780441172719")).toBe(true);
    expect(looksLikeIsbnQuery("978-0-441-17271-0")).toBe(true);
    expect(looksLikeIsbnQuery("0441172710")).toBe(true);
    expect(looksLikeIsbnQuery("ISBN 12345")).toBe(true);
    expect(looksLikeIsbnQuery("ISBN: 978-0-441-17271-0")).toBe(true);

    expect(looksLikeIsbnQuery("1984")).toBe(false);
    expect(looksLikeIsbnQuery("2001")).toBe(false);
    expect(looksLikeIsbnQuery("Dune Messiah")).toBe(false);
    expect(looksLikeIsbnQuery("ISBN Handbook")).toBe(false);
    expect(looksLikeIsbnQuery("")).toBe(false);
  });
});
