import { describe, expect, it } from "vitest";
import {
  formatSavedWaitTime,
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
