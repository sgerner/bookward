import { describe, expect, it } from "vitest";
import type { CustomListSummary } from "./custom-lists.js";
import {
  SEGMENT_ALL_READ,
  SEGMENT_DNF,
  SEGMENT_LIST_PREFIX,
  SEGMENT_OWNED_UNREAD,
  SEGMENT_READ_YEAR_PREFIX,
  SEGMENT_SHORTLIST,
  SEGMENT_TAG_PREFIX,
  buildSegmentComparisonMarkdownFilename,
  buildSegmentOptions,
  compareLibrarySegments,
  formatSegmentComparisonMarkdown,
  getDefaultSegmentPair,
  type SegmentComparisonDnfItem,
  type SegmentComparisonInput,
  type SegmentComparisonReadItem,
  type SegmentComparisonShortlistItem,
} from "./segment-stats-comparison.js";

const readItems: SegmentComparisonReadItem[] = [
  {
    id: 1,
    title: "The Left Hand of Darkness",
    author: "Ursula K. Le Guin",
    rating: 5,
    read_at: "2026-03-14",
    page_count: 304,
    genres: ["Science Fiction", "Classics"],
    book_format: "print",
    owned: true,
    moods: ["reflective", "atmospheric"],
    pace: "slow",
    tags: ["Favorites", "Winter"],
    completions: [
      { id: 101, read_at: "2024-05-01", rating: 4 },
      { id: 102, read_at: "2026-03-14", rating: 5 },
    ],
  },
  {
    id: 2,
    title: "Piranesi",
    author: "Susanna Clarke",
    rating: 4.5,
    read_at: "2026-07-01",
    page_count: 245,
    genres: ["Fantasy", "Mystery"],
    book_format: "ebook",
    owned: false,
    moods: ["mysterious", "atmospheric"],
    pace: "medium",
    tags: ["Favorites"],
  },
  {
    id: 3,
    title: "Project Hail Mary",
    author: "Andy Weir",
    rating: 4,
    read_at: "2025-11-10",
    page_count: 496,
    genres: ["Science Fiction"],
    book_format: "audiobook",
    owned: true,
    moods: ["adventurous", "funny"],
    pace: "fast",
    tags: ["Buddy Read"],
  },
  {
    id: 4,
    title: "Undated Essay",
    author: "Essay Author",
    rating: null,
    read_at: null,
    page_count: null,
    genres: ["Essays"],
    book_format: null,
    owned: false,
    moods: [],
    pace: null,
    tags: ["Winter"],
  },
];

const shortlistBooks: SegmentComparisonShortlistItem[] = [
  {
    id: 10,
    title: "The Way of Kings",
    author: "Brandon Sanderson",
    owned: true,
    book_format: "print",
    page_count: 1007,
    genres: ["Fantasy"],
    moods: ["dark", "adventurous"],
    pace: "slow",
    tags: ["Winter", "Epic"],
  },
  {
    id: 11,
    title: "Gideon the Ninth",
    author: "Tamsyn Muir",
    owned: false,
    book_format: "ebook",
    page_count: 448,
    genres: ["Science Fiction", "Fantasy"],
    moods: ["dark", "funny"],
    pace: "fast",
    tags: ["Buddy Read"],
  },
  {
    id: 12,
    title: "The Priory of the Orange Tree",
    author: "Samantha Shannon",
    owned: true,
    book_format: "print",
    page_count: 848,
    genres: ["Fantasy"],
    moods: ["adventurous"],
    pace: "medium",
    tags: ["Epic"],
  },
];

const dnfDecisions: SegmentComparisonDnfItem[] = [
  {
    id: 20,
    title: "DNF Brick",
    author: "Long Author",
    status: "dnf",
    dnf_reason: "pacing",
    affects_taste: true,
    owned: false,
    book_format: "print",
    page_count: 720,
    genres: ["Historical Fiction"],
    moods: ["dark"],
    pace: "slow",
    tags: ["Winter"],
  },
  {
    id: 21,
    title: "Skipped Non-DNF",
    author: "Other Author",
    status: "rejected",
    page_count: 200,
    genres: ["Thriller"],
  },
];

const customLists: CustomListSummary[] = [
  {
    id: 50,
    name: "Winter Picks",
    description: "Cozy and epic winter reads",
    item_count: 3,
    members: [
      { id: 1, read_id: 1, candidate_id: null, position: 1, note: "" },
      { id: 2, read_id: null, candidate_id: 10, position: 2, note: "" },
      { id: 3, read_id: null, candidate_id: 999, position: 3, note: "" },
    ],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: 51,
    name: "Sci-Fi Vault",
    description: "",
    item_count: 2,
    members: [
      { id: 4, read_id: 3, candidate_id: null, position: 1, note: "" },
      { id: 5, read_id: null, candidate_id: 11, position: 2, note: "" },
    ],
    created_at: "2026-01-02T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
  },
];

const baseInput: SegmentComparisonInput = {
  readItems,
  shortlistBooks,
  shortlistCount: shortlistBooks.length,
  shortlistLoaded: true,
  dnfDecisions,
  decisionsHasMore: false,
  customLists,
};

describe("segment-stats-comparison", () => {
  it("builds grouped segment options for library, read years, personal lists, and tags", () => {
    const options = buildSegmentOptions(baseInput);
    const ids = options.map((opt) => opt.id);

    expect(ids).toContain(SEGMENT_ALL_READ);
    expect(ids).toContain(SEGMENT_SHORTLIST);
    expect(ids).toContain(SEGMENT_OWNED_UNREAD);
    expect(ids).toContain(SEGMENT_DNF);
    expect(ids).toContain(`${SEGMENT_READ_YEAR_PREFIX}2026`);
    expect(ids).toContain(`${SEGMENT_READ_YEAR_PREFIX}2025`);
    expect(ids).toContain(`${SEGMENT_READ_YEAR_PREFIX}2024`);
    expect(ids).toContain(`${SEGMENT_LIST_PREFIX}50`);
    expect(ids).toContain(`${SEGMENT_LIST_PREFIX}51`);
    expect(ids).toContain(`${SEGMENT_TAG_PREFIX}favorites`);
    expect(ids).toContain(`${SEGMENT_TAG_PREFIX}winter`);
    expect(ids).toContain(`${SEGMENT_TAG_PREFIX}epic`);
    expect(ids).toContain(`${SEGMENT_TAG_PREFIX}buddy read`);

    expect(getDefaultSegmentPair(options)).toEqual([
      SEGMENT_SHORTLIST,
      SEGMENT_ALL_READ,
    ]);
  });

  it("compares Shortlist against All Read with signed percentage-point deltas sorted by largest absolute share gap", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      SEGMENT_SHORTLIST,
      SEGMENT_ALL_READ,
    );

    expect(comparison.segmentA.bookCount).toBe(3);
    expect(comparison.segmentB.bookCount).toBe(4);
    expect(comparison.bookCountDelta).toBe(-1);

    // Average pages: Shortlist = (1007 + 448 + 848) / 3 = 767.67; All Read = (304 + 245 + 496) / 3 = 348.33
    expect(comparison.segmentA.averagePages).toBeCloseTo(767.67, 1);
    expect(comparison.segmentB.averagePages).toBeCloseTo(348.33, 1);
    expect(comparison.averagePagesDelta).toBeCloseTo(419.33, 1);

    // Shortlist is unrated, All Read has 3 rated books (5, 4.5, 4 => 4.5)
    expect(comparison.segmentA.meanRating).toBeNull();
    expect(comparison.segmentB.meanRating).toBeCloseTo(4.5, 2);
    expect(comparison.meanRatingDelta).toBeNull();

    // Fantasy: 100% in Shortlist (3/3) vs 25% in All Read (1/4) => +75.0 pp (largest genre share gap)
    expect(comparison.genreShifts[0]).toMatchObject({
      key: "fantasy",
      label: "Fantasy",
      segmentACount: 3,
      segmentBCount: 1,
      countDelta: 2,
      segmentAPercentage: 100,
      segmentBPercentage: 25,
      percentageDelta: 75,
    });

    // Verify descending sort by |percentageDelta|
    for (let i = 1; i < comparison.genreShifts.length; i += 1) {
      expect(
        Math.abs(comparison.genreShifts[i - 1].percentageDelta),
      ).toBeGreaterThanOrEqual(
        Math.abs(comparison.genreShifts[i].percentageDelta),
      );
    }

    // Length buckets: Long (500p+) is 66.7% in Shortlist (2/3) vs 0% in All Read => +66.7 pp
    expect(comparison.lengthShifts[0]).toMatchObject({
      key: "long",
      segmentACount: 2,
      segmentBCount: 0,
      percentageDelta: 66.7,
    });

    // Mood: dark is 66.7% in Shortlist (2/3) vs 0% in All Read => +66.7 pp
    expect(comparison.moodShifts[0]).toMatchObject({
      key: "dark",
      segmentACount: 2,
      segmentBCount: 0,
      percentageDelta: 66.7,
    });

    // Format: print is 66.7% in Shortlist (2/3) vs 25% in All Read (1/4) => +41.7 pp
    expect(comparison.formatShifts[0]).toMatchObject({
      key: "print",
      segmentACount: 2,
      segmentBCount: 1,
      percentageDelta: 41.7,
    });
  });

  it("compares two Read Years with completion-specific ratings and signed rating deltas", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      `${SEGMENT_READ_YEAR_PREFIX}2026`,
      `${SEGMENT_READ_YEAR_PREFIX}2024`,
    );

    // 2026: LHD (5) + Piranesi (4.5) => 4.75
    // 2024: LHD completion (4) => 4.00
    expect(comparison.segmentA.bookCount).toBe(2);
    expect(comparison.segmentB.bookCount).toBe(1);
    expect(comparison.segmentA.meanRating).toBeCloseTo(4.75, 2);
    expect(comparison.segmentB.meanRating).toBeCloseTo(4.0, 2);
    expect(comparison.meanRatingDelta).toBeCloseTo(0.75, 2);
  });

  it("resolves Owned Unread and DNF segments accurately", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      SEGMENT_OWNED_UNREAD,
      SEGMENT_DNF,
    );

    // Owned unread: Way of Kings + Priory (2 books, both long, both print)
    expect(comparison.segmentA.bookCount).toBe(2);
    // DNF: only status === "dnf" (1 book, ignores status === "rejected")
    expect(comparison.segmentB.bookCount).toBe(1);
    expect(comparison.bookCountDelta).toBe(1);
  });

  it("resolves Personal Lists client-side and notes unloaded member counts", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      `${SEGMENT_LIST_PREFIX}50`,
      `${SEGMENT_LIST_PREFIX}51`,
    );

    // List 50 has 3 members: read 1, candidate 10, and unloaded candidate 999
    expect(comparison.segmentA.bookCount).toBe(2);
    expect(comparison.segmentA.isPartial).toBe(true);
    expect(comparison.segmentA.unloadedCount).toBe(1);
    expect(comparison.segmentA.coverageNotice).toContain("1 of 3");

    // List 51 has 2 members: read 3 (4★) and candidate 11 (unrated) => both loaded
    expect(comparison.segmentB.bookCount).toBe(2);
    expect(comparison.segmentB.isPartial).toBe(false);
    expect(comparison.segmentB.coverageNotice).toBeNull();

    // Both lists have 1 rated read book: List 50 has 5.0★, List 51 has 4.0★ => +1.00★
    expect(comparison.segmentA.meanRating).toBeCloseTo(5.0, 2);
    expect(comparison.segmentB.meanRating).toBeCloseTo(4.0, 2);
    expect(comparison.meanRatingDelta).toBeCloseTo(1.0, 2);
  });

  it("compares two Tags across Read, Shortlist, and DNF with mean ratings when both have rated books", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      `${SEGMENT_TAG_PREFIX}favorites`,
      `${SEGMENT_TAG_PREFIX}winter`,
    );

    // Favorites: read 1 (5★), read 2 (4.5★) => 2 books, avg 4.75★
    expect(comparison.segmentA.bookCount).toBe(2);
    expect(comparison.segmentA.meanRating).toBeCloseTo(4.75, 2);

    // Winter: read 1 (5★), read 4 (unrated), shortlist 10, dnf 20 => 4 books, avg 5.00★
    expect(comparison.segmentB.bookCount).toBe(4);
    expect(comparison.segmentB.meanRating).toBeCloseTo(5.0, 2);
    expect(comparison.meanRatingDelta).toBeCloseTo(-0.25, 2);
  });

  it("handles empty segments cleanly without NaN or crashes", () => {
    const emptyInput: SegmentComparisonInput = {
      readItems: [],
      shortlistBooks: [],
      shortlistCount: 0,
      shortlistLoaded: true,
      dnfDecisions: [],
      decisionsHasMore: false,
      customLists: [],
    };

    const comparison = compareLibrarySegments(
      emptyInput,
      SEGMENT_SHORTLIST,
      SEGMENT_ALL_READ,
    );

    expect(comparison.segmentA.bookCount).toBe(0);
    expect(comparison.segmentB.bookCount).toBe(0);
    expect(comparison.segmentA.averagePages).toBeNull();
    expect(comparison.segmentA.meanRating).toBeNull();
    expect(comparison.averagePagesDelta).toBeNull();
    expect(comparison.meanRatingDelta).toBeNull();
    expect(comparison.genreShifts).toEqual([]);
    expect(comparison.lengthShifts).toEqual([]);
    expect(comparison.formatShifts).toEqual([]);
    expect(comparison.moodShifts).toEqual([]);
    expect(comparison.paceShifts).toEqual([]);
  });

  it("emits clear partial-data notices when shortlistLoaded is false or decisionsHasMore is true", () => {
    const partialInput: SegmentComparisonInput = {
      readItems,
      shortlistBooks: [],
      shortlistCount: 14,
      shortlistLoaded: false,
      dnfDecisions,
      decisionsHasMore: true,
      customLists,
    };

    const shortlistVsDnf = compareLibrarySegments(
      partialInput,
      SEGMENT_SHORTLIST,
      SEGMENT_DNF,
    );
    expect(shortlistVsDnf.segmentA.isPartial).toBe(true);
    expect(shortlistVsDnf.segmentA.coverageNotice).toContain("14 saved books");
    expect(shortlistVsDnf.segmentA.coverageNotice).toContain("Open Saved");
    expect(shortlistVsDnf.segmentB.isPartial).toBe(true);
    expect(shortlistVsDnf.segmentB.coverageNotice).toContain(
      "Additional decisions are not loaded yet",
    );

    const ownedVsTag = compareLibrarySegments(
      partialInput,
      SEGMENT_OWNED_UNREAD,
      `${SEGMENT_TAG_PREFIX}winter`,
    );
    expect(ownedVsTag.segmentA.isPartial).toBe(true);
    expect(ownedVsTag.segmentA.coverageNotice).toContain("Owned Unread");
    expect(ownedVsTag.segmentB.isPartial).toBe(true);
    expect(ownedVsTag.segmentB.coverageNotice).toContain("Shortlist");
    expect(ownedVsTag.segmentB.coverageNotice).toContain("additional Decisions");
  });

  it("formats Markdown export and safe filename for active segment comparison", () => {
    const comparison = compareLibrarySegments(
      baseInput,
      SEGMENT_SHORTLIST,
      SEGMENT_ALL_READ,
    );
    const filename = buildSegmentComparisonMarkdownFilename(
      comparison.segmentA.label,
      comparison.segmentB.label,
    );
    expect(filename).toBe(
      "bookward-segment-comparison-shortlist-vs-all-read.md",
    );

    const markdown = formatSegmentComparisonMarkdown(comparison);
    expect(markdown).toContain("# Segment Comparison: Shortlist vs All Read");
    expect(markdown).toContain("- **Books:** 3 vs 4 (-1)");
    expect(markdown).toContain("## Genre");
    expect(markdown).toContain("| Fantasy | 3 (100.0%) | 1 (25.0%) | +75.0 pp | +2 |");
    expect(markdown).toContain("## Length bucket");
    expect(markdown).toContain("## Format");
    expect(markdown).toContain("## Mood");
    expect(markdown).toContain("## Pace");
  });
});
