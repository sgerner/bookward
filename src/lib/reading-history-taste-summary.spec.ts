import { describe, expect, it } from "vitest";
import { QUARTER_STAR_RATINGS } from "./reading-history-ratings.js";
import {
  classifyBookLength,
  classifyRatingBand,
  computeReadingHistoryTasteSummary,
  computeYearlyReadingGoalMetadataGaps,
  computeYearlyReadingGoalProgress,
  extractCompletionYear,
  matchesAuthorFilter,
  matchesGenreFilter,
  matchesLengthFilter,
  matchesRatingFilter,
  matchesYearFilter,
  NEGATIVE_RATING_MAX,
  normalizeGenreKey,
  POSITIVE_RATING_MIN,
  type TasteSummarySourceItem,
} from "./reading-history-taste-summary.js";

describe("reading-history-taste-summary", () => {
  it("buckets all 20 quarter-star ratings into the five star bands aligned with read_profile tiers", () => {
    const expectedByRating: Record<number, string> = {
      0.25: "1",
      0.5: "1",
      0.75: "1",
      1: "1",
      1.25: "1",
      1.5: "2",
      1.75: "2",
      2: "2",
      2.25: "2",
      2.5: "2",
      2.75: "3",
      3: "3",
      3.25: "3",
      3.5: "4",
      3.75: "4",
      4: "4",
      4.25: "4",
      4.5: "5",
      4.75: "5",
      5: "5",
    };

    for (const rating of QUARTER_STAR_RATINGS) {
      expect(classifyRatingBand(rating)).toBe(expectedByRating[rating]);
      if (rating >= POSITIVE_RATING_MIN) {
        expect(["4", "5"]).toContain(classifyRatingBand(rating));
      }
      if (rating <= NEGATIVE_RATING_MAX) {
        expect(["1", "2"]).toContain(classifyRatingBand(rating));
      }
    }

    expect(classifyRatingBand(null)).toBe("unrated");
    expect(classifyRatingBand(undefined)).toBe("unrated");
    expect(classifyRatingBand(0)).toBe("unrated");
    expect(classifyRatingBand(-1)).toBe("unrated");
    expect(classifyRatingBand(Number.NaN)).toBe("unrated");
  });

  it("returns zeroed summary metrics for an empty library", () => {
    const summary = computeReadingHistoryTasteSummary([]);
    expect(summary.totalBooks).toBe(0);
    expect(summary.ratedCount).toBe(0);
    expect(summary.unratedCount).toBe(0);
    expect(summary.meanRating).toBeNull();
    expect(summary.positiveCount).toBe(0);
    expect(summary.positiveShare).toBeNull();
    expect(summary.topAuthors).toEqual([]);
    expect(summary.topRecommenders).toEqual([]);
    expect(summary.years).toEqual([]);
    expect(summary.undatedCount).toBe(0);
    expect(summary.undatedPercentage).toBe(0);
    expect(summary.ratingBands.map((band) => [band.key, band.count, band.percentage])).toEqual([
      ["5", 0, 0],
      ["4", 0, 0],
      ["3", 0, 0],
      ["2", 0, 0],
      ["1", 0, 0],
      ["unrated", 0, 0],
    ]);
  });

  it("computes mean rating, positive share, and rating band percentages accurately", () => {
    const items: TasteSummarySourceItem[] = [
      { author: "Author A", rating: 5, read_at: "2026-01-10" },
      { author: "Author A", rating: 4.5, read_at: "2025-12-01" },
      { author: "Author B", rating: 3.5, read_at: "2025-06-15" },
      { author: "Author C", rating: 3, read_at: "2024-03" },
      { author: "Author D", rating: 2.25, read_at: "2024" },
      { author: "Author E", rating: 1, read_at: null },
      { author: "Author F", rating: null, read_at: null },
    ];

    const summary = computeReadingHistoryTasteSummary(items);
    expect(summary.totalBooks).toBe(7);
    expect(summary.ratedCount).toBe(6);
    expect(summary.unratedCount).toBe(1);
    expect(summary.meanRating).toBeCloseTo((5 + 4.5 + 3.5 + 3 + 2.25 + 1) / 6, 5);
    expect(summary.positiveCount).toBe(3);
    expect(summary.positiveShare).toBeCloseTo(3 / 6, 5);

    const byKey = Object.fromEntries(
      summary.ratingBands.map((band) => [band.key, band]),
    );
    expect(byKey["5"].count).toBe(2);
    expect(byKey["5"].percentage).toBeCloseTo((2 / 7) * 100, 5);
    expect(byKey["4"].count).toBe(1);
    expect(byKey["3"].count).toBe(1);
    expect(byKey["2"].count).toBe(1);
    expect(byKey["1"].count).toBe(1);
    expect(byKey["unrated"].count).toBe(1);
  });

  it("splits contributors, preserves author suffixes, deduplicates within a book, and returns top 5 authors", () => {
    const items: TasteSummarySourceItem[] = [
      {
        author: "Ursula K. Le Guin",
        additional_authors: "Ursula K. Le Guin, Brian Attebery",
        rating: 5,
        read_at: "2026-02-01",
      },
      {
        author: "ursula k. le guin",
        rating: 4.5,
        read_at: "2025-11-01",
      },
      {
        author: "Neil Gaiman & Terry Pratchett",
        rating: 4.25,
        read_at: "2025-09-01",
      },
      {
        author: "Terry Pratchett",
        rating: 4.75,
        read_at: "2025-08-01",
      },
      {
        author: "Walter M. Miller, Jr.",
        rating: 4,
        read_at: "2024-05-01",
      },
      {
        author: "Walter M. Miller, Jr.",
        rating: null,
        read_at: "2024-06-01",
      },
      {
        author: "Ted Chiang",
        rating: 5,
        read_at: "2025-01-15",
      },
      {
        author: "Becky Chambers",
        rating: 4,
        read_at: "2025-02-15",
      },
      {
        author: "Susanna Clarke",
        rating: 4.5,
        read_at: "2025-03-15",
      },
    ];

    const summary = computeReadingHistoryTasteSummary(items);
    expect(summary.topAuthors).toHaveLength(5);
    expect(summary.topAuthors[0]).toMatchObject({
      name: "Ursula K. Le Guin",
      bookCount: 2,
      ratedCount: 2,
      meanRating: 4.75,
    });
    expect(summary.topAuthors[1]).toMatchObject({
      name: "Terry Pratchett",
      bookCount: 2,
      ratedCount: 2,
      meanRating: 4.5,
    });
    expect(summary.topAuthors[2]).toMatchObject({
      name: "Walter M. Miller, Jr.",
      bookCount: 2,
      ratedCount: 1,
      meanRating: 4,
    });
    expect(summary.topAuthors[3]).toMatchObject({
      name: "Brian Attebery",
      bookCount: 1,
      meanRating: 5,
    });
    expect(summary.topAuthors[4]).toMatchObject({
      name: "Ted Chiang",
      bookCount: 1,
      meanRating: 5,
    });
  });

  it("parses YYYY, YYYY-MM, YYYY-MM-DD, and ISO read_at values, sorts newest first, and tracks undated counts without using created_at", () => {
    expect(extractCompletionYear("2025")).toBe("2025");
    expect(extractCompletionYear("2024-07")).toBe("2024");
    expect(extractCompletionYear("2024/07")).toBe("2024");
    expect(extractCompletionYear("2026-02-14")).toBe("2026");
    expect(extractCompletionYear("2023/11/09")).toBe("2023");
    expect(extractCompletionYear("2022-05-01T14:30:00Z")).toBe("2022");
    expect(extractCompletionYear(null)).toBeNull();
    expect(extractCompletionYear("")).toBeNull();
    expect(extractCompletionYear("2024-02-30")).toBeNull();
    expect(extractCompletionYear("not-a-date")).toBeNull();

    const items = [
      { author: "A", rating: 5, read_at: "2024", created_at: "2026-01-01T00:00:00Z" },
      { author: "B", rating: 4, read_at: "2026-01-12", created_at: "2026-01-12T00:00:00Z" },
      { author: "C", rating: 4, read_at: "2025-08", created_at: "2026-01-01T00:00:00Z" },
      { author: "D", rating: 3, read_at: "2025-03-19", created_at: "2026-01-01T00:00:00Z" },
      { author: "E", rating: null, read_at: null, created_at: "2026-02-01T00:00:00Z" },
    ];

    const summary = computeReadingHistoryTasteSummary(items);
    expect(summary.years.map((entry) => [entry.year, entry.count])).toEqual([
      ["2026", 1],
      ["2025", 2],
      ["2024", 1],
    ]);
    expect(summary.years[1].percentage).toBe(100);
    expect(summary.years[0].percentage).toBe(50);
    expect(summary.undatedCount).toBe(1);
    expect(summary.undatedPercentage).toBe(50);
  });

  it("filters items consistently by star band, author key, and completion year", () => {
    const item: TasteSummarySourceItem = {
      author: "Neil Gaiman & Terry Pratchett",
      additional_authors: "Brian Attebery",
      rating: 4.75,
      read_at: "2025-06",
    };
    const undatedUnrated: TasteSummarySourceItem = {
      author: "Susanna Clarke",
      rating: null,
      read_at: null,
    };

    expect(matchesRatingFilter(item, "all")).toBe(true);
    expect(matchesRatingFilter(item, "rated")).toBe(true);
    expect(matchesRatingFilter(item, "5")).toBe(true);
    expect(matchesRatingFilter(item, "4")).toBe(false);
    expect(matchesRatingFilter(item, "unrated")).toBe(false);
    expect(matchesRatingFilter(undatedUnrated, "unrated")).toBe(true);
    expect(matchesRatingFilter(undatedUnrated, "rated")).toBe(false);

    expect(matchesAuthorFilter(item, "terry pratchett")).toBe(true);
    expect(matchesAuthorFilter(item, "brian attebery")).toBe(true);
    expect(matchesAuthorFilter(item, "ursula k. le guin")).toBe(false);
    expect(matchesAuthorFilter(item, null)).toBe(true);

    expect(matchesYearFilter(item, "all")).toBe(true);
    expect(matchesYearFilter(item, "2025")).toBe(true);
    expect(matchesYearFilter(item, "2024")).toBe(false);
    expect(matchesYearFilter(item, "undated")).toBe(false);
    expect(matchesYearFilter(undatedUnrated, "undated")).toBe(true);
  });

  it("counts each completion and includes mixed dated books in the undated filter", () => {
    const mixedCompletionBook: TasteSummarySourceItem = {
      author: "Gene Wolfe",
      rating: 4.5,
      read_at: "2024-06-08",
      completions: [{ read_at: "2024-06-08" }, { read_at: null }],
    };
    const undatedOnlyBook: TasteSummarySourceItem = {
      author: "Ursula K. Le Guin",
      rating: 5,
      read_at: null,
      completions: [{ read_at: null }],
    };

    const summary = computeReadingHistoryTasteSummary([
      mixedCompletionBook,
      undatedOnlyBook,
    ]);

    expect(summary.years.map(({ year, count }) => [year, count])).toEqual([
      ["2024", 1],
    ]);
    expect(summary.undatedCount).toBe(2);
    expect(matchesYearFilter(mixedCompletionBook, "2024")).toBe(true);
    expect(matchesYearFilter(mixedCompletionBook, "undated")).toBe(true);
    expect(matchesYearFilter(undatedOnlyBook, "undated")).toBe(true);
  });

  it("computes total pages, average pages, length buckets, and top genres while ignoring zero/missing pages and deduplicating per-book genres", () => {
    expect(classifyBookLength(299)).toBe("short");
    expect(classifyBookLength(300)).toBe("medium");
    expect(classifyBookLength(499)).toBe("medium");
    expect(classifyBookLength(500)).toBe("long");
    expect(classifyBookLength(0)).toBe("unknown");
    expect(classifyBookLength(-42)).toBe("unknown");
    expect(classifyBookLength(null)).toBe("unknown");
    expect(classifyBookLength(undefined)).toBe("unknown");
    expect(normalizeGenreKey("  Science   Fiction ")).toBe("science fiction");

    const items: TasteSummarySourceItem[] = [
      {
        author: "Author A",
        rating: 5,
        read_at: "2025-01-10",
        page_count: 240,
        genres: ["Science Fiction", "science fiction", "Literary Fiction"],
      },
      {
        author: "Author B",
        rating: 4,
        read_at: "2025-02-15",
        page_count: 350,
        genres: ["Science Fiction", "History"],
      },
      {
        author: "Author C",
        rating: 4.5,
        read_at: "2025-03-20",
        page_count: 499,
        genres: ["Literary Fiction", "Mystery"],
      },
      {
        author: "Author D",
        rating: 4,
        read_at: "2025-04-05",
        page_count: 620,
        genres: ["Science Fiction", "Essays"],
      },
      {
        author: "Author E",
        rating: 3,
        read_at: "2025-05-01",
        page_count: 0,
        genres: ["Biography"],
      },
      {
        author: "Author F",
        rating: null,
        read_at: null,
        page_count: null,
        genres: [],
      },
    ];

    const summary = computeReadingHistoryTasteSummary(items);
    expect(summary.totalPages).toBe(240 + 350 + 499 + 620);
    expect(summary.booksWithPageCount).toBe(4);
    expect(summary.averagePages).toBeCloseTo((240 + 350 + 499 + 620) / 4, 5);

    expect(
      summary.lengthBuckets.map((bucket) => [bucket.key, bucket.count]),
    ).toEqual([
      ["short", 1],
      ["medium", 2],
      ["long", 1],
      ["unknown", 2],
    ]);
    expect(summary.lengthBuckets[1].percentage).toBeCloseTo((2 / 6) * 100, 5);

    // Top 5 genres ordered by count descending, then name ascending
    expect(summary.topGenres.map((genre) => [genre.name, genre.count])).toEqual([
      ["Science Fiction", 3],
      ["Literary Fiction", 2],
      ["Biography", 1],
      ["Essays", 1],
      ["History", 1],
    ]);
    expect(summary.topGenres[0].percentage).toBeCloseTo((3 / 6) * 100, 5);

    expect(matchesLengthFilter(items[0], "all")).toBe(true);
    expect(matchesLengthFilter(items[0], "short")).toBe(true);
    expect(matchesLengthFilter(items[0], "medium")).toBe(false);
    expect(matchesLengthFilter(items[4], "unknown")).toBe(true);
    expect(matchesLengthFilter(items[5], "unknown")).toBe(true);

    expect(matchesGenreFilter(items[0], null)).toBe(true);
    expect(matchesGenreFilter(items[0], "science fiction")).toBe(true);
    expect(matchesGenreFilter(items[0], "history")).toBe(false);
    expect(matchesGenreFilter(items[5], "science fiction")).toBe(false);
  });

  it("handles empty library and missing metadata gracefully", () => {
    const empty = computeReadingHistoryTasteSummary([]);
    expect(empty.totalPages).toBe(0);
    expect(empty.booksWithPageCount).toBe(0);
    expect(empty.averagePages).toBeNull();
    expect(empty.topGenres).toEqual([]);
    expect(
      empty.lengthBuckets.map((bucket) => [
        bucket.key,
        bucket.count,
        bucket.percentage,
      ]),
    ).toEqual([
      ["short", 0, 0],
      ["medium", 0, 0],
      ["long", 0, 0],
      ["unknown", 0, 0],
    ]);

    const noMeta = computeReadingHistoryTasteSummary([
      { author: "Author X", rating: 4, read_at: "2025-01-01" },
    ]);
    expect(noMeta.totalPages).toBe(0);
    expect(noMeta.booksWithPageCount).toBe(0);
    expect(noMeta.averagePages).toBeNull();
    expect(noMeta.topGenres).toEqual([]);
    expect(
      noMeta.lengthBuckets.find((b) => b.key === "unknown")?.count,
    ).toBe(1);
  });

  it("counts every completion year in Books by year and matches any completion year while keeping book-level totals and ratings per book", () => {
    const rereadBook: TasteSummarySourceItem = {
      author: "Susanna Clarke",
      rating: 5,
      read_at: "2026-02-14",
      completions: [
        { read_at: "2026-02-14" },
        { read_at: "2024-06-08" },
        { read_at: "2021-10-03" },
      ],
    };
    const sameYearRereadBook: TasteSummarySourceItem = {
      author: "Ursula K. Le Guin",
      rating: 4.5,
      read_at: "2024-11-20",
      completions: [
        { read_at: "2024-11-20" },
        { read_at: "2024-01-15" },
      ],
    };
    const undatedOnlyBook: TasteSummarySourceItem = {
      author: "Gene Wolfe",
      rating: null,
      read_at: null,
      completions: [
        { read_at: null },
      ],
    };

    const summary = computeReadingHistoryTasteSummary([
      rereadBook,
      sameYearRereadBook,
      undatedOnlyBook,
    ]);

    expect(summary.totalBooks).toBe(3);
    expect(summary.ratedCount).toBe(2);
    expect(summary.unratedCount).toBe(1);
    expect(summary.meanRating).toBeCloseTo(4.75, 5);
    expect(summary.topAuthors.map((entry) => [entry.name, entry.bookCount])).toEqual([
      ["Susanna Clarke", 1],
      ["Ursula K. Le Guin", 1],
      ["Gene Wolfe", 1],
    ]);
    expect(summary.years.map((entry) => [entry.year, entry.count])).toEqual([
      ["2026", 1],
      ["2024", 3],
      ["2021", 1],
    ]);
    expect(summary.undatedCount).toBe(1);

    expect(matchesYearFilter(rereadBook, "2026")).toBe(true);
    expect(matchesYearFilter(rereadBook, "2024")).toBe(true);
    expect(matchesYearFilter(rereadBook, "2021")).toBe(true);
    expect(matchesYearFilter(rereadBook, "2023")).toBe(false);
    expect(matchesYearFilter(rereadBook, "undated")).toBe(false);
    expect(matchesYearFilter(undatedOnlyBook, "undated")).toBe(true);
  });

  it("computes yearly books and pages goal progress across rereads and missing page counts", () => {
    const items: TasteSummarySourceItem[] = [
      {
        author: "W.G. Sebald",
        rating: 5,
        read_at: "2026-03-14",
        page_count: 300,
      },
      {
        author: "Ursula K. Le Guin",
        rating: 4.5,
        read_at: "2026-02-28",
        page_count: 400,
        completions: [
          { read_at: "2026-02-28" },
          { read_at: "2026-08-01" },
          { read_at: "2025-11-10" },
        ],
      },
      {
        author: "Susanna Clarke",
        rating: 4,
        read_at: "2026-01-10",
        page_count: null,
      },
      {
        author: "Ted Chiang",
        rating: 5,
        read_at: "2025-05-01",
        page_count: 350,
      },
    ];

    const progress2026 = computeYearlyReadingGoalProgress(items, "2026", {
      books_target: 8,
      pages_target: 2000,
    });
    expect(progress2026.year).toBe("2026");
    expect(progress2026.booksRead).toBe(4);
    expect(progress2026.pagesRead).toBe(1100);
    expect(progress2026.booksWithPageCount).toBe(3);
    expect(progress2026.booksTarget).toBe(8);
    expect(progress2026.pagesTarget).toBe(2000);
    expect(progress2026.booksPercent).toBeCloseTo(50, 5);
    expect(progress2026.pagesPercent).toBeCloseTo(55, 5);
    expect(progress2026.hasGoal).toBe(true);

    const capped = computeYearlyReadingGoalProgress(items, "2026", {
      books_target: 2,
      pages_target: null,
    });
    expect(capped.booksPercent).toBe(100);
    expect(capped.pagesPercent).toBeNull();
    expect(capped.hasGoal).toBe(true);

    const noGoal = computeYearlyReadingGoalProgress(items, "2025", null);
    expect(noGoal).toEqual({
      year: "2025",
      booksRead: 2,
      pagesRead: 750,
      booksWithPageCount: 2,
      listeningMinutes: 0,
      listeningHours: 0,
      booksWithAudioMinutes: 0,
      booksTarget: null,
      pagesTarget: null,
      hoursTarget: null,
      booksPercent: null,
      pagesPercent: null,
      hoursPercent: null,
      hasGoal: false,
    });
  });

  it("computes yearly listening hours progress across audiobooks and hours-only goals", () => {
    const items = [
      {
        id: 1,
        title: "Audio One",
        author: "Narrated Author",
        rating: 5,
        status: "read",
        book_format: "audiobook",
        audio_minutes: 750,
        read_at: "2026-02-10",
      },
      {
        id: 2,
        title: "Audio Two",
        author: "Narrated Author",
        rating: 4,
        status: "read",
        book_format: "audiobook",
        audio_minutes: 450,
        read_at: "2026-04-12",
      },
      {
        id: 3,
        title: "Audio Missing Duration",
        author: "Narrated Author",
        rating: null,
        status: "read",
        book_format: "audiobook",
        audio_minutes: null,
        read_at: "2026-05-01",
      },
      {
        id: 4,
        title: "Print Book",
        author: "Print Author",
        rating: 4,
        status: "read",
        book_format: "print",
        page_count: 300,
        read_at: "2026-06-01",
      },
      {
        id: 5,
        title: "Last Year Audio",
        author: "Narrated Author",
        rating: 5,
        status: "read",
        book_format: "audiobook",
        audio_minutes: 600,
        read_at: "2025-11-10",
      },
    ];

    const progress = computeYearlyReadingGoalProgress(items, "2026", {
      books_target: null,
      pages_target: null,
      hours_target: 40,
    });
    expect(progress.listeningMinutes).toBe(1200);
    expect(progress.listeningHours).toBe(20);
    expect(progress.booksWithAudioMinutes).toBe(2);
    expect(progress.hoursTarget).toBe(40);
    expect(progress.hoursPercent).toBeCloseTo(50, 5);
    expect(progress.booksPercent).toBeNull();
    expect(progress.pagesPercent).toBeNull();
    expect(progress.hasGoal).toBe(true);
  });

  it("computes topRecommenders with case-insensitive grouping, mean rating, hit rate, and unrated handling", () => {
    const items: TasteSummarySourceItem[] = [
      { author: "Author 1", rating: 5, read_at: null, recommended_by: "Alice" },
      { author: "Author 2", rating: 4, read_at: null, recommended_by: " alice " },
      { author: "Author 3", rating: 2.5, read_at: null, recommended_by: "ALICE" },
      { author: "Author 4", rating: null, read_at: null, recommended_by: "Alice" },
      { author: "Author 5", rating: 4.5, read_at: null, recommended_by: "Book Club" },
      { author: "Author 6", rating: 3.5, read_at: null, recommended_by: "Book Club" },
      { author: "Author 7", rating: null, read_at: null, recommended_by: "Unrated Friend" },
      { author: "Author 8", rating: null, read_at: null, recommended_by: "unrated friend" },
      { author: "Author 9", rating: 5, read_at: null, recommended_by: "Carol" },
      { author: "Author 10", rating: 3, read_at: null, recommended_by: "Dave" },
      { author: "Author 11", rating: 4, read_at: null, recommended_by: "Eve" },
      { author: "Author 12", rating: 5, read_at: null, recommended_by: "   " },
      { author: "Author 13", rating: 5, read_at: null, recommended_by: null },
    ];

    const summary = computeReadingHistoryTasteSummary(items);
    expect(summary.topRecommenders).toHaveLength(5);

    expect(summary.topRecommenders[0]).toMatchObject({
      key: "alice",
      name: "Alice",
      bookCount: 4,
      ratedCount: 3,
      positiveCount: 2,
      percentage: 100,
    });
    expect(summary.topRecommenders[0].meanRating).toBeCloseTo((5 + 4 + 2.5) / 3, 5);
    expect(summary.topRecommenders[0].hitRate).toBeCloseTo(2 / 3, 5);

    expect(summary.topRecommenders[1]).toMatchObject({
      key: "book club",
      name: "Book Club",
      bookCount: 2,
      ratedCount: 2,
      positiveCount: 2,
      meanRating: 4,
      hitRate: 1,
      percentage: 50,
    });

    // Unrated recommender has 2 books, null meanRating and null hitRate
    expect(summary.topRecommenders[2]).toMatchObject({
      key: "unrated friend",
      name: "Unrated Friend",
      bookCount: 2,
      ratedCount: 0,
      positiveCount: 0,
      meanRating: null,
      hitRate: null,
      percentage: 50,
    });

    // Remaining single-book recommenders sorted by meanRating desc
    expect(summary.topRecommenders[3].name).toBe("Carol");
    expect(summary.topRecommenders[4].name).toBe("Eve");
  });

  it("computes ratedCount and meanRating for topGenres, moods, paces, and formats without NaN on unrated buckets", () => {
    const items: TasteSummarySourceItem[] = [
      {
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-01-10",
        genres: ["Science Fiction", "Classics"],
        book_format: "print",
        moods: ["reflective", "hopeful", "REFLECTIVE", "not-a-mood"],
        pace: "slow",
      },
      {
        author: "Ted Chiang",
        rating: 4,
        read_at: "2026-02-15",
        genres: ["Science Fiction"],
        book_format: "ebook",
        moods: ["reflective", "informative"],
        pace: "medium",
      },
      {
        author: "Becky Chambers",
        rating: null,
        read_at: "2026-03-01",
        genres: ["Science Fiction", "Cozy"],
        book_format: "audiobook",
        moods: ["hopeful", "relaxing"],
        pace: "slow",
      },
      {
        author: "Unrated Author",
        rating: null,
        read_at: null,
        genres: ["Cozy"],
        book_format: null,
        moods: ["relaxing"],
        pace: null,
      },
    ];

    const summary = computeReadingHistoryTasteSummary(items);

    const sciFi = summary.topGenres.find((g) => g.key === "science fiction");
    expect(sciFi).toMatchObject({
      name: "Science Fiction",
      count: 3,
      ratedCount: 2,
      meanRating: 4.5,
      percentage: 75,
    });
    const cozy = summary.topGenres.find((g) => g.key === "cozy");
    expect(cozy).toMatchObject({
      name: "Cozy",
      count: 2,
      ratedCount: 0,
      meanRating: null,
      percentage: 50,
    });

    // Moods sorted by count desc, then meanRating desc, then label asc
    expect(summary.moods.map((m) => [m.key, m.label, m.count, m.ratedCount, m.meanRating])).toEqual([
      ["hopeful", "Hopeful", 2, 1, 5],
      ["reflective", "Reflective", 2, 2, 4.5],
      ["relaxing", "Relaxing", 2, 0, null],
      ["informative", "Informative", 1, 1, 4],
    ]);

    // Paces in canonical order; fast has 0 count and null meanRating
    expect(summary.paces.map((p) => [p.key, p.label, p.count, p.ratedCount, p.meanRating])).toEqual([
      ["slow", "Slow", 2, 1, 5],
      ["medium", "Medium", 1, 1, 4],
      ["fast", "Fast", 0, 0, null],
    ]);

    // Formats in canonical order + unspecified
    expect(summary.formats.map((f) => [f.key, f.count, f.ratedCount, f.meanRating])).toEqual([
      ["print", 1, 1, 5],
      ["ebook", 1, 1, 4],
      ["audiobook", 1, 0, null],
      ["unspecified", 1, 0, null],
    ]);

    // Empty library returns empty moods and zeroed paces/formats with null ratings
    const empty = computeReadingHistoryTasteSummary([]);
    expect(empty.moods).toEqual([]);
    expect(empty.paces.every((p) => p.count === 0 && p.meanRating === null)).toBe(true);
    expect(empty.formats.every((f) => f.count === 0 && f.meanRating === null)).toBe(true);
  });

  it("counts yearly goal metadata gaps for missing page counts and audiobook-only missing durations", () => {
    const items: TasteSummarySourceItem[] = [
      {
        author: "Author A",
        rating: 5,
        read_at: "2026-02-01",
        book_format: "print",
        page_count: null,
        audio_minutes: null,
      },
      {
        author: "Author B",
        rating: 4,
        read_at: "2026-03-01",
        book_format: "audiobook",
        page_count: 320,
        audio_minutes: null,
      },
      {
        author: "Author C",
        rating: 4,
        read_at: "2026-04-01",
        book_format: "audiobook",
        page_count: 410,
        audio_minutes: 600,
      },
      {
        author: "Author D",
        rating: 5,
        read_at: "2025-11-10",
        book_format: "audiobook",
        page_count: null,
        audio_minutes: null,
      },
    ];

    expect(computeYearlyReadingGoalMetadataGaps(items, "2026")).toEqual({
      missingPageCount: 1,
      missingAudioMinutes: 1,
    });
    expect(computeYearlyReadingGoalMetadataGaps(items, "2025")).toEqual({
      missingPageCount: 1,
      missingAudioMinutes: 1,
    });
    expect(computeYearlyReadingGoalMetadataGaps(items, "2024")).toEqual({
      missingPageCount: 0,
      missingAudioMinutes: 0,
    });
  });

  it("attributes yearly listening-hour goal progress per completion with parent fallback for legacy nulls", () => {
    const items: TasteSummarySourceItem[] = [
      {
        author: "Joe Abercrombie",
        rating: 5,
        read_at: "2026-03-10",
        book_format: "audiobook",
        audio_minutes: 720,
        page_count: 500,
        completions: [
          {
            read_at: "2026-03-10",
            book_format: "audiobook",
            audio_minutes: 720,
          },
          {
            read_at: "2024-06-15",
            book_format: "print",
            audio_minutes: null,
          },
        ],
      },
      {
        author: "Legacy Narrator Author",
        rating: 4,
        read_at: "2024-08-01",
        book_format: "audiobook",
        audio_minutes: 180,
        completions: [
          {
            read_at: "2024-08-01",
            book_format: null,
            audio_minutes: null,
          },
        ],
      },
    ];

    const goal = { year: "2026", books_target: 10, pages_target: null, hours_target: 24 };
    const progress2024 = computeYearlyReadingGoalProgress(items, "2024", goal);
    expect(progress2024.booksRead).toBe(2);
    expect(progress2024.listeningMinutes).toBe(180);
    expect(progress2024.listeningHours).toBe(3);
    expect(progress2024.booksWithAudioMinutes).toBe(1);

    const progress2026 = computeYearlyReadingGoalProgress(items, "2026", goal);
    expect(progress2026.booksRead).toBe(1);
    expect(progress2026.listeningMinutes).toBe(720);
    expect(progress2026.listeningHours).toBe(12);
    expect(progress2026.booksWithAudioMinutes).toBe(1);
    expect(progress2026.hoursPercent).toBe(50);
  });

});
