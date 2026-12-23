import { describe, expect, it } from "vitest";
import {
  formatSavedWaitTime,
  groupBooksByReleaseMonth,
  normalizeDiscoverSort,
  normalizeShortlistPosition,
  normalizeShortlistSort,
  parsePublishedDateSortKey,
  parseSavedAtMs,
  pickRandomShortlistBook,
  sortShortlistBooks,
} from "./shortlist-picker";

describe("parseSavedAtMs", () => {
  it("parses UTC ISO strings and SQLite UTC timestamps consistently", () => {
    const iso = parseSavedAtMs("2025-06-01T12:30:00Z");
    const sqlite = parseSavedAtMs("2025-06-01 12:30:00");
    expect(iso).not.toBeNull();
    expect(sqlite).toBe(iso);
    expect(parseSavedAtMs(null)).toBeNull();
    expect(parseSavedAtMs("")).toBeNull();
    expect(parseSavedAtMs("not-a-date")).toBeNull();
  });
});

describe("parsePublishedDateSortKey", () => {
  it("parses full, partial, and year-only publication dates and rejects invalid values", () => {
    expect(parsePublishedDateSortKey("2025-10-14")).toBe(20251014);
    expect(parsePublishedDateSortKey("2024-03")).toBe(20240300);
    expect(parsePublishedDateSortKey("1999")).toBe(19990000);
    expect(parsePublishedDateSortKey("2025-10-14T00:00:00Z")).toBe(20251014);
    expect(parsePublishedDateSortKey(null)).toBeNull();
    expect(parsePublishedDateSortKey("")).toBeNull();
    expect(parsePublishedDateSortKey("unknown")).toBeNull();
    expect(parsePublishedDateSortKey("0999-01-01")).toBeNull();
    expect(parsePublishedDateSortKey("2024-02-30")).toBeNull();
  });
});

describe("sortShortlistBooks", () => {
  const sample = [
    { id: 1, title: "Station Eleven", author: "Emily St. John Mandel", score: 88, saved_at: "2026-03-01T00:00:00Z" },
    { id: 2, title: "The Left Hand of Darkness", author: "Ursula K. Le Guin", score: 91, saved_at: "2025-11-01T00:00:00Z" },
    { id: 3, title: "Piranesi", author: "Susanna Clarke", score: 95, saved_at: null },
    { id: 4, title: "A Memory Called Empire", author: "Arkady Martine", score: 91, saved_at: "2025-11-01T00:00:00Z" },
    { id: 5, title: "Ancillary Justice", author: "Ann Leckie", score: 95, saved_at: undefined },
    { id: 6, title: "Project Hail Mary", author: "Andy Weir", score: 97, saved_at: "2025-11-01T00:00:00Z" },
  ];

  it("sorts oldest_saved first, places missing timestamps last, and breaks ties by score desc then title asc", () => {
    const sorted = sortShortlistBooks(sample, "oldest_saved");
    expect(sorted.map((b) => b.title)).toEqual([
      "Project Hail Mary", // 2025-11-01, score 97
      "A Memory Called Empire", // 2025-11-01, score 91, title A...
      "The Left Hand of Darkness", // 2025-11-01, score 91, title T...
      "Station Eleven", // 2026-03-01
      "Ancillary Justice", // missing saved_at, score 95, title A...
      "Piranesi", // missing saved_at, score 95, title P...
    ]);
  });

  it("sorts newest_saved first, places missing timestamps last, and breaks ties by score desc then title asc", () => {
    const sorted = sortShortlistBooks(sample, "newest_saved");
    expect(sorted.map((b) => b.title)).toEqual([
      "Station Eleven", // 2026-03-01
      "Project Hail Mary", // 2025-11-01, score 97
      "A Memory Called Empire", // 2025-11-01, score 91, title A...
      "The Left Hand of Darkness", // 2025-11-01, score 91, title T...
      "Ancillary Justice", // missing saved_at
      "Piranesi", // missing saved_at
    ]);
  });

  it("preserves score, title, and author sort modes", () => {
    expect(sortShortlistBooks(sample, "score").map((b) => b.id)).toEqual([6, 5, 3, 4, 2, 1]);
    expect(sortShortlistBooks(sample, "title").map((b) => b.id)).toEqual([4, 5, 3, 6, 1, 2]);
    expect(sortShortlistBooks(sample, "author").map((b) => b.id)).toEqual([6, 5, 4, 1, 3, 2]);
  });

  it("sorts published_newest and published_oldest accurately with undated books last and score/title tie-breaking", () => {
    const datedSample = [
      { id: 1, title: "Winter Cartography", author: "Julian Mercer", score: 85, published_on: "2021-06-02" },
      { id: 2, title: "The Quiet Meridian", author: "Elena Vance", score: 88, published_on: "2025-10-14" },
      { id: 3, title: "Undated High Score", author: "Anon", score: 99, published_on: null },
      { id: 4, title: "Alpha Same Date", author: "A", score: 90, published_on: "2024-03-18" },
      { id: 5, title: "Beta Same Date", author: "B", score: 90, published_on: "2024-03-18" },
      { id: 6, title: "Top Score Same Date", author: "C", score: 96, published_on: "2024-03-18" },
      { id: 7, title: "Undated Low Score", author: "Anon", score: 70, published_on: "" },
      { id: 8, title: "Year Only Classic", author: "Classic", score: 80, published_on: "1985" },
    ];

    expect(
      sortShortlistBooks(datedSample, "published_newest").map((b) => b.title),
    ).toEqual([
      "The Quiet Meridian",
      "Top Score Same Date",
      "Alpha Same Date",
      "Beta Same Date",
      "Winter Cartography",
      "Year Only Classic",
      "Undated High Score",
      "Undated Low Score",
    ]);

    expect(
      sortShortlistBooks(datedSample, "published_oldest").map((b) => b.title),
    ).toEqual([
      "Year Only Classic",
      "Winter Cartography",
      "Top Score Same Date",
      "Alpha Same Date",
      "Beta Same Date",
      "The Quiet Meridian",
      "Undated High Score",
      "Undated Low Score",
    ]);
  });

  it("sorts shortest first, places null/missing page counts last, and breaks ties by score desc then title asc", () => {
    const withPages = [
      { id: 1, title: "Dune", author: "Frank Herbert", score: 92, page_count: 688 },
      { id: 2, title: "Piranesi", author: "Susanna Clarke", score: 95, page_count: 245 },
      { id: 3, title: "A Psalm for the Wild-Built", author: "Becky Chambers", score: 90, page_count: 160 },
      { id: 4, title: "All Systems Red", author: "Martha Wells", score: 90, page_count: 160 },
      { id: 5, title: "Elder Race", author: "Adrian Tchaikovsky", score: 96, page_count: 160 },
      { id: 6, title: "Mystery Null High", author: "Author A", score: 99, page_count: null },
      { id: 7, title: "Alpha Unknown", author: "Author B", score: 85, page_count: undefined },
      { id: 8, title: "Zero Pages", author: "Author C", score: 85, page_count: 0 },
    ];
    expect(sortShortlistBooks(withPages, "shortest").map((b) => b.title)).toEqual([
      "Elder Race", // 160 pages, score 96
      "A Psalm for the Wild-Built", // 160 pages, score 90, title A P...
      "All Systems Red", // 160 pages, score 90, title Al...
      "Piranesi", // 245 pages
      "Dune", // 688 pages
      "Mystery Null High", // null, score 99
      "Alpha Unknown", // undefined, score 85, title A...
      "Zero Pages", // non-positive treated as unknown, score 85, title Z...
    ]);
  });

  it("sorts longest first, places null/missing page counts last, and breaks ties by score desc then title asc", () => {
    const withPages = [
      { id: 1, title: "Dune", author: "Frank Herbert", score: 92, page_count: 688 },
      { id: 2, title: "The Way of Kings", author: "Brandon Sanderson", score: 89, page_count: 688 },
      { id: 3, title: "Piranesi", author: "Susanna Clarke", score: 95, page_count: 245 },
      { id: 4, title: "Unknown High", author: "Author A", score: 99, page_count: null },
      { id: 5, title: "Unknown Low", author: "Author B", score: 70, page_count: undefined },
    ];
    expect(sortShortlistBooks(withPages, "longest").map((b) => b.title)).toEqual([
      "Dune", // 688 pages, score 92
      "The Way of Kings", // 688 pages, score 89
      "Piranesi", // 245 pages
      "Unknown High", // null, score 99
      "Unknown Low", // undefined, score 70
    ]);
  });

  it("sorts custom order with ranked books ascending first, then unranked by score desc and title asc", () => {
    expect(normalizeShortlistSort("custom")).toBe("custom");
    expect(normalizeShortlistSort(" CUSTOM ")).toBe("custom");
    expect(normalizeShortlistPosition(1)).toBe(1);
    expect(normalizeShortlistPosition(0)).toBeNull();
    expect(normalizeShortlistPosition(-2)).toBeNull();
    expect(normalizeShortlistPosition(1.5)).toBeNull();
    expect(normalizeShortlistPosition(null)).toBeNull();

    const rankedSample = [
      { id: 1, title: "Unranked Alpha", author: "A", score: 92, shortlist_position: null },
      { id: 2, title: "Unranked Beta", author: "B", score: 92, shortlist_position: undefined },
      { id: 3, title: "Ranked Third", author: "C", score: 70, shortlist_position: 3 },
      { id: 4, title: "Ranked First", author: "D", score: 75, shortlist_position: 1 },
      { id: 5, title: "Unranked Top Score", author: "E", score: 99, shortlist_position: 0 },
      { id: 6, title: "Ranked Second", author: "F", score: 80, shortlist_position: 2 },
    ];

    expect(
      sortShortlistBooks(rankedSample, "custom").map((b) => b.title),
    ).toEqual([
      "Ranked First",
      "Ranked Second",
      "Ranked Third",
      "Unranked Top Score",
      "Unranked Alpha",
      "Unranked Beta",
    ]);
  });
});

describe("formatSavedWaitTime", () => {
  const now = Date.parse("2026-06-15T12:00:00Z");

  it("formats relative wait durations clearly", () => {
    expect(formatSavedWaitTime("2026-06-15T06:00:00Z", now)).toBe("Saved today");
    expect(formatSavedWaitTime("2026-06-14T10:00:00Z", now)).toBe("Saved yesterday");
    expect(formatSavedWaitTime("2026-06-10T10:00:00Z", now)).toBe("Saved 5 days ago");
    expect(formatSavedWaitTime("2026-05-20T10:00:00Z", now)).toBe("Saved 3 weeks ago");
    expect(formatSavedWaitTime("2026-01-10T10:00:00Z", now)).toBe("Saved 5 months ago");
    expect(formatSavedWaitTime("2025-01-10T10:00:00Z", now)).toBe("Saved 1 year ago");
    expect(formatSavedWaitTime(null, now)).toBeNull();
  });
});

describe("pickRandomShortlistBook", () => {
  const books = [{ id: 10 }, { id: 20 }, { id: 30 }];

  it("returns null for empty lists and the sole item for single-book lists", () => {
    expect(pickRandomShortlistBook([], new Set())).toEqual({
      book: null,
      nextSeenIds: new Set(),
    });
    const single = pickRandomShortlistBook([{ id: 7 }], new Set([7]), 7);
    expect(single.book?.id).toBe(7);
    expect([...single.nextSeenIds]).toEqual([7]);
  });

  it("avoids repeating books across draws until exhausted, then avoids immediate repeat on reset", () => {
    const fixedZero = () => 0;
    const first = pickRandomShortlistBook(books, new Set(), null, fixedZero);
    expect(first.book?.id).toBe(10);

    const second = pickRandomShortlistBook(books, first.nextSeenIds, first.book!.id, fixedZero);
    expect(second.book?.id).toBe(20);

    const third = pickRandomShortlistBook(books, second.nextSeenIds, second.book!.id, fixedZero);
    expect(third.book?.id).toBe(30);

    // All three seen; next draw resets seen set and must NOT immediately repeat 30
    const fourth = pickRandomShortlistBook(books, third.nextSeenIds, third.book!.id, fixedZero);
    expect(fourth.book?.id).not.toBe(30);
    expect(fourth.book?.id).toBe(10);
    expect([...fourth.nextSeenIds]).toEqual([10]);
  });

  it("works with default crypto.getRandomValues without throwing", () => {
    const result = pickRandomShortlistBook(books, new Set());
    expect(result.book).not.toBeNull();
    expect([10, 20, 30]).toContain(result.book!.id);
  });
});

describe("release_asc sorting and month grouping", () => {
  it("normalizes Discover and Shortlist sort options including release_asc", () => {
    expect(normalizeDiscoverSort("release_asc")).toBe("release_asc");
    expect(normalizeDiscoverSort("score")).toBe("score");
    expect(normalizeDiscoverSort("oldest_saved")).toBe("score");
    expect(normalizeDiscoverSort(null)).toBe("score");
    expect(normalizeShortlistSort("release_asc")).toBe("release_asc");
  });

  it("orders day before month-only within the same month, year-only at year end, and source/undated last", () => {
    const books = [
      { id: 1, title: "Undated Book", author: "A", score: 99, published_on: null, published_kind: null },
      { id: 2, title: "Source Dated", author: "B", score: 98, published_on: "2026-05-01", published_kind: "source" },
      { id: 3, title: "Year Only 2026", author: "C", score: 97, published_on: "2026", published_kind: "year" },
      { id: 4, title: "May Month Only", author: "D", score: 96, published_on: "2026-05", published_kind: "month" },
      { id: 5, title: "May 12 Low Score", author: "E", score: 80, published_on: "2026-05-12", published_kind: "day" },
      { id: 6, title: "May 12 Alpha Tie", author: "F", score: 90, published_on: "2026-05-12", published_kind: "day" },
      { id: 7, title: "May 12 Beta Tie", author: "G", score: 90, published_on: "2026-05-12", published_kind: "day" },
      { id: 8, title: "June 3 Exact", author: "H", score: 85, published_on: "2026-06-03", published_kind: "day" },
      { id: 9, title: "Year Only 2027", author: "I", score: 92, published_on: "2027-01-01", published_kind: "year" },
    ];

    expect(
      sortShortlistBooks(books, "release_asc").map((b) => b.title),
    ).toEqual([
      "May 12 Alpha Tie",
      "May 12 Beta Tie",
      "May 12 Low Score",
      "May Month Only",
      "June 3 Exact",
      "Year Only 2026",
      "Year Only 2027",
      "Undated Book",
      "Source Dated",
    ]);
  });

  it("groups sorted books into chronological month and year headers without fabricating day numbers", () => {
    const sorted = sortShortlistBooks(
      [
        { id: 1, title: "May Exact", author: "A", score: 90, published_on: "2026-05-12", published_kind: "day" },
        { id: 2, title: "May Month", author: "B", score: 85, published_on: "2026-05", published_kind: "month" },
        { id: 3, title: "June Exact", author: "C", score: 88, published_on: "2026-06-02", published_kind: "day" },
        { id: 4, title: "Year 2026", author: "D", score: 82, published_on: "2026", published_kind: "year" },
        { id: 5, title: "Source Only", author: "E", score: 95, published_on: "2026-05-01", published_kind: "source" },
      ],
      "release_asc",
    );

    const groups = groupBooksByReleaseMonth(sorted);
    expect(
      groups.map((g) => ({
        key: g.key,
        label: g.label,
        titles: g.books.map((b) => b.title),
      })),
    ).toEqual([
      { key: "2026-05", label: "May 2026", titles: ["May Exact", "May Month"] },
      { key: "2026-06", label: "June 2026", titles: ["June Exact"] },
      { key: "2026-year", label: "2026", titles: ["Year 2026"] },
      { key: "undated", label: "Date TBD", titles: ["Source Only"] },
    ]);
  });
});

describe("estimated finish-time sorting", () => {
  const mixedBooks = [
    // 320p print: 480m (8h) at 40 pph; 240m (4h) at 80 pph
    { id: 1, title: "Print Novel", author: "A", score: 90, page_count: 320, book_format: "print" as const },
    // 600m audiobook without page_count: 600m (10h) at 1.0x; 300m (5h) at 2.0x
    { id: 2, title: "Audio Only", author: "B", score: 88, page_count: null, audio_minutes: 600, book_format: "audiobook" as const },
    // 240p print: 360m (6h) at 40 pph; 180m (3h) at 80 pph
    { id: 3, title: "Short Print", author: "C", score: 85, page_count: 240, book_format: "print" as const },
    // Unknown length
    { id: 4, title: "Unknown Length", author: "D", score: 99, page_count: null, audio_minutes: null, book_format: null },
  ];

  it("normalizes quickest_finish and longest_finish sort keys", () => {
    expect(normalizeShortlistSort("quickest_finish")).toBe("quickest_finish");
    expect(normalizeShortlistSort("longest_finish")).toBe("longest_finish");
  });

  it("sorts by quickest_finish and longest_finish using active speed preferences with unknowns last", () => {
    // Default (40 pph, 1.0x): Short Print (360m) < Print Novel (480m) < Audio Only (600m) < Unknown
    expect(
      sortShortlistBooks(mixedBooks, "quickest_finish").map((b) => b.title),
    ).toEqual(["Short Print", "Print Novel", "Audio Only", "Unknown Length"]);

    expect(
      sortShortlistBooks(mixedBooks, "longest_finish").map((b) => b.title),
    ).toEqual(["Audio Only", "Print Novel", "Short Print", "Unknown Length"]);

    // Fast audio (40 pph, 2.0x): Audio Only (300m) < Short Print (360m) < Print Novel (480m) < Unknown
    expect(
      sortShortlistBooks(mixedBooks, "quickest_finish", {
        speedPreferences: { pagesPerHour: 40, audioPlaybackSpeed: 2.0 },
      }).map((b) => b.title),
    ).toEqual(["Audio Only", "Short Print", "Print Novel", "Unknown Length"]);

    // Fast reading (80 pph, 1.0x): Short Print (180m) < Print Novel (240m) < Audio Only (600m) < Unknown
    expect(
      sortShortlistBooks(mixedBooks, "longest_finish", {
        speedPreferences: { pagesPerHour: 80, audioPlaybackSpeed: 1.0 },
      }).map((b) => b.title),
    ).toEqual(["Audio Only", "Print Novel", "Short Print", "Unknown Length"]);
  });
});
