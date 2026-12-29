import { describe, expect, it } from "vitest";
import {
  buildWrapUpMarkdownFilename,
  collectWrapUpYears,
  compareReadingYearWrapUps,
  computeReadingYearWrapUp,
  extractCompletionDatePrecision,
  formatReadingYearWrapUpMarkdown,
  summarizeDnfDecisions,
  type WrapUpDnfDecisionItem,
  type WrapUpSourceItem,
} from "./reading-year-wrap-up.js";

describe("reading-year-wrap-up", () => {
  it("parses day, month, and year-only read_at values and ignores invalid inputs", () => {
    expect(extractCompletionDatePrecision("2026-03-14")).toEqual({
      year: "2026",
      month: 3,
      day: 14,
      precision: "day",
      sortKey: "2026-03-14",
    });
    expect(extractCompletionDatePrecision("2026/07/04")).toEqual({
      year: "2026",
      month: 7,
      day: 4,
      precision: "day",
      sortKey: "2026-07-04",
    });
    expect(extractCompletionDatePrecision("2026-11-02T18:30:00Z")).toEqual({
      year: "2026",
      month: 11,
      day: 2,
      precision: "day",
      sortKey: "2026-11-02",
    });
    expect(extractCompletionDatePrecision("2026-05")).toEqual({
      year: "2026",
      month: 5,
      day: null,
      precision: "month",
      sortKey: "2026-05-00",
    });
    expect(extractCompletionDatePrecision("2026")).toEqual({
      year: "2026",
      month: null,
      day: null,
      precision: "year",
      sortKey: "2026-00-00",
    });

    expect(extractCompletionDatePrecision(null)).toBeNull();
    expect(extractCompletionDatePrecision("")).toBeNull();
    expect(extractCompletionDatePrecision("2026-02-30")).toBeNull();
    expect(extractCompletionDatePrecision("not-a-date")).toBeNull();
  });

  it("collects distinct explicit completion years sorted descending and never falls back to created_at", () => {
    const items: Array<WrapUpSourceItem & { created_at: string }> = [
      {
        id: 1,
        title: "Book A",
        author: "Author A",
        rating: 4,
        read_at: "2024",
        created_at: "2026-02-01T12:00:00Z",
      },
      {
        id: 2,
        title: "Book B",
        author: "Author B",
        rating: 5,
        read_at: null,
        created_at: "2026-06-01T12:00:00Z",
      },
      {
        id: 3,
        title: "Book C",
        author: "Author C",
        rating: 4.5,
        read_at: "2026-03-10",
        created_at: "2026-03-10T12:00:00Z",
        completions: [
          { id: 10, read_at: "2023-08-01", rating: 4 },
          { id: 11, read_at: "2026-03-10", rating: 5 },
        ],
      },
    ];

    expect(collectWrapUpYears(items)).toEqual(["2026", "2024", "2023"]);
  });

  it("buckets monthly completions, keeps YYYY year-only entries separate, and reconciles totals", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "Winter Read",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-01-18",
        page_count: 300,
        genres: ["Science Fiction", "Classics"],
        book_format: "print",
        owned: true,
      },
      {
        id: 2,
        title: "Month Only Read",
        author: "Ted Chiang",
        rating: 4.5,
        read_at: "2026-01",
        page_count: 350,
        genres: ["Science Fiction", "Short Stories"],
        book_format: "ebook",
        owned: false,
      },
      {
        id: 3,
        title: "Year Only Read",
        author: "Susanna Clarke",
        rating: 4,
        read_at: "2026",
        page_count: 250,
        genres: ["Fantasy"],
        book_format: "audiobook",
        owned: false,
      },
      {
        id: 4,
        title: "Unformatted Read",
        author: "Becky Chambers",
        rating: null,
        read_at: "2026-09-12",
        page_count: 160,
        genres: ["Science Fiction"],
        book_format: null,
        owned: true,
      },
      {
        id: 5,
        title: "Prior Year Read",
        author: "Prior Author",
        rating: 5,
        read_at: "2025-12-31",
        page_count: 800,
        genres: ["History"],
        book_format: "print",
        owned: true,
      },
      {
        id: 6,
        title: "Undated Read",
        author: "No Date Author",
        rating: 3,
        read_at: null,
        page_count: 400,
      },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026", {
      goal: { books_target: 10, pages_target: 2000 },
    });

    expect(wrapUp.year).toBe("2026");
    expect(wrapUp.totalCompletions).toBe(4);
    expect(wrapUp.uniqueBooksFinished).toBe(4);
    expect(wrapUp.rereadCompletions).toBe(0);
    expect(wrapUp.yearOnlyCount).toBe(1);

    const monthlySum = wrapUp.months.reduce((sum, bucket) => sum + bucket.count, 0);
    expect(monthlySum).toBe(3);
    expect(monthlySum + wrapUp.yearOnlyCount).toBe(wrapUp.totalCompletions);
    expect(wrapUp.months[0]).toMatchObject({
      month: 1,
      shortLabel: "Jan",
      label: "January",
      count: 2,
      percentage: 100,
    });
    expect(wrapUp.months[8]).toMatchObject({
      month: 9,
      shortLabel: "Sep",
      label: "September",
      count: 1,
      percentage: 50,
    });

    expect(wrapUp.totalPages).toBe(1060);
    expect(wrapUp.completionsWithPageCount).toBe(4);
    expect(wrapUp.averagePages).toBeCloseTo(265, 5);
    expect(wrapUp.ratedCount).toBe(3);
    expect(wrapUp.unratedCount).toBe(1);
    expect(wrapUp.meanRating).toBeCloseTo(4.5, 5);

    expect(wrapUp.goalProgress.hasGoal).toBe(true);
    expect(wrapUp.goalProgress.booksRead).toBe(4);
    expect(wrapUp.goalProgress.booksTarget).toBe(10);
    expect(wrapUp.goalProgress.pagesRead).toBe(1060);
    expect(wrapUp.goalProgress.pagesTarget).toBe(2000);

    expect(wrapUp.formatMix.map((f) => [f.key, f.count, f.percentage])).toEqual([
      ["print", 1, 25],
      ["ebook", 1, 25],
      ["audiobook", 1, 25],
      ["unspecified", 1, 25],
    ]);
    expect(wrapUp.ownership).toEqual({
      ownedCount: 2,
      notOwnedCount: 2,
      ownedPercentage: 50,
      notOwnedPercentage: 50,
    });

    expect(wrapUp.busiestMonth?.label).toBe("January");
    expect(wrapUp.busiestMonth?.count).toBe(2);
    expect(wrapUp.longestBook?.title).toBe("Month Only Read");
    expect(wrapUp.shortestBook?.title).toBe("Unformatted Read");
    expect(wrapUp.highestRatedBooks.map((b) => b.title)).toEqual([
      "Winter Read",
      "Month Only Read",
      "Year Only Read",
    ]);
    expect(wrapUp.topGenres[0]).toMatchObject({
      name: "Science Fiction",
      count: 3,
    });
  });

  it("tracks both same-year and cross-year multi-completion rereads accurately", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "Read Twice in 2026",
        author: "Author One",
        rating: 4,
        read_at: "2026-10-05",
        page_count: 200,
        book_format: "print",
        owned: true,
        completions: [
          { id: 101, read_at: "2026-02-01", rating: 4 },
          { id: 102, read_at: "2026-10-05", rating: 5 },
        ],
      },
      {
        id: 2,
        title: "Reread From 2023",
        author: "Author Two",
        rating: 5,
        read_at: "2026-06-20",
        page_count: 400,
        book_format: "ebook",
        owned: false,
        completions: [
          { id: 201, read_at: "2023-04-10", rating: 4.5 },
          { id: 202, read_at: "2026-06-20", rating: 5 },
        ],
      },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026");

    expect(wrapUp.totalCompletions).toBe(3);
    expect(wrapUp.uniqueBooksFinished).toBe(2);
    expect(wrapUp.rereadCompletions).toBe(2);
    expect(wrapUp.totalPages).toBe(800);
    expect(wrapUp.ratedCount).toBe(3);
    expect(wrapUp.meanRating).toBeCloseTo((4 + 5 + 5) / 3, 5);
    expect(wrapUp.months[1].count).toBe(1);
    expect(wrapUp.months[5].count).toBe(1);
    expect(wrapUp.months[9].count).toBe(1);
    // Format is counted per completion in the year; ownership is counted per unique book finished
    expect(wrapUp.formatMix.find((f) => f.key === "print")?.count).toBe(2);
    expect(wrapUp.formatMix.find((f) => f.key === "ebook")?.count).toBe(1);
    expect(wrapUp.ownership.ownedCount).toBe(1);
    expect(wrapUp.ownership.notOwnedCount).toBe(1);
  });

  it("groups DNF decisions into situational vs taste-affecting reasons and tracks unloaded flag", () => {
    const decisions: WrapUpDnfDecisionItem[] = [
      { id: 1, status: "dnf", dnf_reason: "loan_expired", affects_taste: null },
      { id: 2, status: "dnf", dnf_reason: "wrong_mood", affects_taste: false },
      { id: 3, status: "dnf", dnf_reason: "pacing", affects_taste: true },
      { id: 4, status: "dnf", dnf_reason: "pacing", affects_taste: null },
      { id: 5, status: "dnf", dnf_reason: "writing_style", affects_taste: false },
      { id: 6, status: "dnf", dnf_reason: null, affects_taste: null },
      { id: 7, status: "dismissed", dnf_reason: "pacing", affects_taste: true },
    ];

    const dnf = summarizeDnfDecisions(decisions, true);
    expect(dnf.totalCount).toBe(6);
    expect(dnf.situationalCount).toBe(3);
    expect(dnf.tasteAffectingCount).toBe(3);
    expect(dnf.hasMoreUnloaded).toBe(true);
    expect(dnf.byReason[0]).toEqual({
      key: "pacing:t",
      label: "Pacing",
      count: 2,
      situational: false,
    });
  });

  it("formats a clean UTF-8 Markdown wrap-up document and filename", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-03-12",
        page_count: 304,
        genres: ["Science Fiction"],
        book_format: "print",
        owned: true,
      },
      {
        id: 2,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4.5,
        read_at: "2026",
        page_count: 245,
        genres: ["Fantasy"],
        book_format: "ebook",
        owned: false,
      },
    ];
    const dnfDecisions: WrapUpDnfDecisionItem[] = [
      { id: 10, status: "dnf", dnf_reason: "loan_expired", affects_taste: false },
      { id: 11, status: "dnf", dnf_reason: "pacing", affects_taste: true },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026", {
      goal: { books_target: 12, pages_target: 4000 },
      dnfDecisions,
      decisionsHasMore: true,
    });

    const markdown = formatReadingYearWrapUpMarkdown(wrapUp);
    expect(buildWrapUpMarkdownFilename("2026")).toBe("bookward-2026-reading-wrap-up.md");
    expect(buildWrapUpMarkdownFilename("bad")).toBe("bookward-summary-reading-wrap-up.md");

    expect(markdown).toContain("# 2026 Reading Wrap-Up");
    expect(markdown).toContain("**Total completions:** 2 (2 unique books)");
    expect(markdown).toContain("**Yearly goal:** 2 / 12 books (17%) · 549 / 4,000 pages (14%)");
    expect(markdown).toContain("| March | 1 |");
    expect(markdown).toContain("**Year-only dates (2026):** 1 completion");
    expect(markdown).toContain("- Print: 1 (50%)");
    expect(markdown).toContain("- Ebook: 1 (50%)");
    expect(markdown).toContain("- Owned: 1 (50%)");
    expect(markdown).toContain("**Busiest month:** March (1 completion)");
    expect(markdown).toContain("**Longest book:** The Left Hand of Darkness by Ursula K. Le Guin (304 pages)");
    expect(markdown).toContain("**Shortest book:** Piranesi by Susanna Clarke (245 pages)");
    expect(markdown).toContain("The Left Hand of Darkness by Ursula K. Le Guin (5.0★)");
    expect(markdown).toContain("## Did Not Finish (Library Decisions)");
    expect(markdown).toContain("1 situational / revisit later, 1 taste-affecting");
    expect(markdown).toContain("Additional decisions have not been loaded yet");
  });

  it("computes listening minutes, formatted hours, and longest/shortest audiobook highlights", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "Project Hail Mary",
        author: "Andy Weir",
        rating: 5,
        read_at: "2026-02-15",
        book_format: "audiobook",
        audio_minutes: 970,
        owned: true,
      },
      {
        id: 2,
        title: "All Systems Red",
        author: "Martha Wells",
        rating: 4.5,
        read_at: "2026-03-04",
        book_format: "audiobook",
        audio_minutes: 197,
        owned: false,
      },
      {
        id: 3,
        title: "Print Novel",
        author: "Print Author",
        rating: 4,
        read_at: "2026-04-01",
        book_format: "print",
        page_count: 320,
        owned: true,
      },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026", {
      goal: { books_target: 10, pages_target: null, hours_target: 40 },
    });

    expect(wrapUp.totalListeningMinutes).toBe(1167);
    expect(wrapUp.formattedListeningHours).toBe("19.5");
    expect(wrapUp.completionsWithAudioMinutes).toBe(2);
    expect(wrapUp.longestAudiobook).toEqual({
      id: 1,
      title: "Project Hail Mary",
      author: "Andy Weir",
      rating: 5,
      pageCount: null,
      audioMinutes: 970,
    });
    expect(wrapUp.shortestAudiobook).toEqual({
      id: 2,
      title: "All Systems Red",
      author: "Martha Wells",
      rating: 4.5,
      pageCount: null,
      audioMinutes: 197,
    });

    const markdown = formatReadingYearWrapUpMarkdown(wrapUp);
    expect(markdown).toContain("**Listening time:** 19.5 hours (19h 27m across 2 audiobooks with duration)");
    expect(markdown).toContain("19.5 / 40 listening hours (49%)");
    expect(markdown).toContain("**Longest audiobook:** Project Hail Mary by Andy Weir (16h 10m)");
    expect(markdown).toContain("**Shortest audiobook:** All Systems Red by Martha Wells (3h 17m)");

    // Zero-audiobook year degrades gracefully with no NaN
    const printOnly = computeReadingYearWrapUp([items[2]], "2026");
    expect(printOnly.totalListeningMinutes).toBe(0);
    expect(printOnly.formattedListeningHours).toBe("0");
    expect(printOnly.completionsWithAudioMinutes).toBe(0);
    expect(printOnly.longestAudiobook).toBeNull();
    expect(printOnly.shortestAudiobook).toBeNull();
  });

  it("computes per-dimension meanRating, yearly moods and paces, year-over-year comparison deltas, and comparison Markdown", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-01-15",
        page_count: 304,
        genres: ["Science Fiction", "Classics"],
        book_format: "print",
        moods: ["reflective", "hopeful"],
        pace: "slow",
        owned: true,
      },
      {
        id: 2,
        title: "Project Hail Mary",
        author: "Andy Weir",
        rating: 4.5,
        read_at: "2026-04-10",
        page_count: 496,
        audio_minutes: 960,
        genres: ["Science Fiction"],
        book_format: "audiobook",
        moods: ["adventurous", "hopeful", "funny"],
        pace: "fast",
        owned: true,
      },
      {
        id: 3,
        title: "Unrated Ebook",
        author: "Someone",
        rating: null,
        read_at: "2026-08-20",
        page_count: 200,
        genres: ["Mystery"],
        book_format: "ebook",
        moods: ["mysterious"],
        pace: "medium",
        owned: false,
      },
      {
        id: 4,
        title: "2025 Print Read",
        author: "Ted Chiang",
        rating: 4,
        read_at: "2025-05-12",
        page_count: 350,
        genres: ["Science Fiction"],
        book_format: "print",
        moods: ["reflective"],
        pace: "medium",
        owned: true,
      },
      {
        id: 5,
        title: "2025 Audiobook",
        author: "Martha Wells",
        rating: 4.5,
        read_at: "2025-09-01",
        audio_minutes: 300,
        genres: ["Science Fiction"],
        book_format: "audiobook",
        moods: ["funny"],
        pace: "fast",
        owned: false,
      },
    ];

    const wrapUp2026 = computeReadingYearWrapUp(items, "2026");
    const wrapUp2025 = computeReadingYearWrapUp(items, "2025");

    // Format mix ratings
    expect(wrapUp2026.formatMix.find((f) => f.key === "print")).toMatchObject({
      count: 1,
      ratedCount: 1,
      meanRating: 5,
    });
    expect(wrapUp2026.formatMix.find((f) => f.key === "ebook")).toMatchObject({
      count: 1,
      ratedCount: 0,
      meanRating: null,
    });
    expect(wrapUp2026.formatMix.find((f) => f.key === "audiobook")).toMatchObject({
      count: 1,
      ratedCount: 1,
      meanRating: 4.5,
    });

    // Top genre ratings
    expect(wrapUp2026.topGenres.find((g) => g.key === "science fiction")).toMatchObject({
      count: 2,
      ratedCount: 2,
      meanRating: 4.75,
    });
    expect(wrapUp2026.topGenres.find((g) => g.key === "mystery")).toMatchObject({
      count: 1,
      ratedCount: 0,
      meanRating: null,
    });

    // Yearly moods and paces
    expect(wrapUp2026.moods[0]).toMatchObject({
      key: "hopeful",
      label: "Hopeful",
      count: 2,
      ratedCount: 2,
      meanRating: 4.75,
    });
    expect(wrapUp2026.moods.find((m) => m.key === "mysterious")).toMatchObject({
      count: 1,
      ratedCount: 0,
      meanRating: null,
    });
    expect(wrapUp2026.paces.map((p) => [p.key, p.count, p.meanRating])).toEqual([
      ["slow", 1, 5],
      ["medium", 1, null],
      ["fast", 1, 4.5],
    ]);

    // Year comparison
    const comparison = compareReadingYearWrapUps(wrapUp2026, wrapUp2025);
    expect(comparison.primaryYear).toBe("2026");
    expect(comparison.baselineYear).toBe("2025");
    expect(comparison.completionsDelta).toBe(1);
    expect(comparison.uniqueBooksDelta).toBe(1);
    expect(comparison.totalPagesDelta).toBe(650);
    expect(comparison.listeningMinutesDelta).toBe(660);
    expect(comparison.listeningHoursDelta).toBeCloseTo(11, 5);
    expect(comparison.meanRatingDelta).toBeCloseTo(4.75 - 4.25, 5);

    const hopefulShift = comparison.moodShifts.find((s) => s.key === "hopeful");
    expect(hopefulShift).toMatchObject({
      primaryCount: 2,
      baselineCount: 0,
      countDelta: 2,
      ratingDelta: null,
    });
    const slowShift = comparison.paceShifts.find((s) => s.key === "slow");
    expect(slowShift).toMatchObject({
      primaryCount: 1,
      baselineCount: 0,
      countDelta: 1,
    });

    // Unrated baseline produces null meanRatingDelta
    const unratedYear = computeReadingYearWrapUp(
      [{ id: 9, title: "Only Unrated", author: "Author", rating: null, read_at: "2024-02-01" }],
      "2024",
    );
    expect(compareReadingYearWrapUps(wrapUp2026, unratedYear).meanRatingDelta).toBeNull();

    // Markdown export includes ratings, moods & pace, and comparison deltas
    const markdown = formatReadingYearWrapUpMarkdown(wrapUp2026, comparison);
    expect(markdown).toContain("# 2026 Reading Wrap-Up (vs 2025)");
    expect(markdown).toContain("- Print: 1 (33%) · 5.0★");
    expect(markdown).toContain("- Ebook: 1 (33%) · Unrated");
    expect(markdown).toContain("## Moods & Pace");
    expect(markdown).toContain("- Hopeful: 2 (67%) · 4.8★");
    expect(markdown).toContain("- Slow: 1 (33%) · 5.0★");
    expect(markdown).toContain("- Science Fiction: 2 (67%) · 4.8★");
    expect(markdown).toContain("- Mystery: 1 (33%) · Unrated");
    expect(markdown).toContain("## Year Comparison (2026 vs 2025)");
    expect(markdown).toContain("**Completions:** +1 (+1 unique books)");
    expect(markdown).toContain("**Pages read:** +650 pages");
    expect(markdown).toContain("**Listening time:** +11 hrs");
    expect(markdown).toContain("**Average rating:** +0.50★");
    expect(markdown).toContain("- Hopeful: 2 vs 0 (+2)");
  });

  it("computes year-scoped spending by acquired_at, top sources, and includes them in Markdown export", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 1,
        title: "Book One",
        author: "Author One",
        rating: 5,
        read_at: "2026-03-14",
        acquired_at: "2026-01-20",
        purchase_price: "$18.50",
        acquisition_source: "Powell's",
        owned: true,
      },
      {
        id: 2,
        title: "Book Two",
        author: "Author Two",
        rating: 4.5,
        read_at: "2026-05-01",
        acquired_at: "2026-02",
        purchase_price: "12 EUR",
        acquisition_source: "powell's",
        owned: true,
      },
      {
        id: 3,
        title: "Library Read",
        author: "Author Three",
        rating: 4,
        read_at: "2026-06-10",
        acquired_at: "2026",
        purchase_price: "Free",
        acquisition_source: "Library",
        owned: false,
      },
      {
        id: 4,
        title: "Unparsed Price Read",
        author: "Author Four",
        rating: 4,
        read_at: "2026-08-01",
        acquired_at: "2026-07-01",
        purchase_price: "Gift",
        acquisition_source: "Friend",
        owned: true,
      },
      {
        id: 5,
        title: "Prior Year Purchase",
        author: "Author Five",
        rating: 5,
        read_at: "2026-09-01",
        acquired_at: "2024-10-15",
        purchase_price: "$50.00",
        acquisition_source: "Old Store",
        owned: true,
      },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026");

    expect(wrapUp.spending.hasData).toBe(true);
    expect(wrapUp.spending.acquiredCount).toBe(4);
    expect(wrapUp.spending.pricedCount).toBe(2);
    expect(wrapUp.spending.freeCount).toBe(1);
    expect(wrapUp.spending.unparsedCount).toBe(1);
    expect(
      wrapUp.spending.totalsByCurrency.map((c) => [c.currencyKey, c.amount]),
    ).toEqual([
      ["EUR", 12],
      ["USD", 18.5],
    ]);
    expect(wrapUp.spending.topSources[0]).toMatchObject({
      name: "Powell's",
      count: 2,
    });

    const markdown = formatReadingYearWrapUpMarkdown(wrapUp);
    expect(markdown).toContain("## Spending & Acquisition");
    expect(markdown).toContain("€12.00 (1 book)");
    expect(markdown).toContain("$18.50 (1 book)");
    expect(markdown).toContain("**Free / zero-cost acquisitions:** 1 book");
    expect(markdown).toContain("1 purchase price could not be parsed");
    expect(markdown).toContain("- Powell's: 2");
  });

  it("attributes format mix and listening minutes per completion across years without distorting earlier print reads", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 101,
        title: "The Blade Itself",
        author: "Joe Abercrombie",
        rating: 5,
        read_at: "2026-03-10",
        book_format: "audiobook",
        audio_minutes: 1335,
        page_count: 515,
        completions: [
          {
            id: 2,
            read_at: "2026-03-10",
            rating: 5,
            book_format: "audiobook",
            narrator: "Steven Pacey",
            audio_minutes: 1335,
          },
          {
            id: 1,
            read_at: "2024-06-15",
            rating: 4,
            book_format: "print",
            narrator: null,
            audio_minutes: null,
          },
        ],
      },
    ];

    const wrapUp2024 = computeReadingYearWrapUp(items, "2024");
    expect(wrapUp2024.totalCompletions).toBe(1);
    expect(wrapUp2024.totalListeningMinutes).toBe(0);
    expect(wrapUp2024.completionsWithAudioMinutes).toBe(0);
    expect(wrapUp2024.longestAudiobook).toBeNull();
    expect(wrapUp2024.formatMix.find((b) => b.key === "print")).toMatchObject({
      count: 1,
      percentage: 100,
      meanRating: 4,
    });
    expect(wrapUp2024.formatMix.find((b) => b.key === "audiobook")).toMatchObject({
      count: 0,
      percentage: 0,
    });

    const wrapUp2026 = computeReadingYearWrapUp(items, "2026");
    expect(wrapUp2026.totalCompletions).toBe(1);
    expect(wrapUp2026.totalListeningMinutes).toBe(1335);
    expect(wrapUp2026.completionsWithAudioMinutes).toBe(1);
    expect(wrapUp2026.longestAudiobook?.title).toBe("The Blade Itself");
    expect(wrapUp2026.longestAudiobook?.audioMinutes).toBe(1335);
    expect(wrapUp2026.formatMix.find((b) => b.key === "audiobook")).toMatchObject({
      count: 1,
      percentage: 100,
      meanRating: 5,
    });
    expect(wrapUp2026.formatMix.find((b) => b.key === "print")).toMatchObject({
      count: 0,
      percentage: 0,
    });
  });

  it("counts format stats per completion for same-year multi-format rereads and falls back to parent for legacy null fields", () => {
    const items: WrapUpSourceItem[] = [
      {
        id: 201,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-11-01",
        book_format: "audiobook",
        audio_minutes: 420,
        completions: [
          {
            id: 11,
            read_at: "2026-11-01",
            rating: 5,
            book_format: "audiobook",
            audio_minutes: 420,
          },
          {
            id: 10,
            read_at: "2026-02-01",
            rating: 4.5,
            book_format: "print",
            audio_minutes: null,
          },
        ],
      },
      {
        id: 202,
        title: "Legacy Audio Book",
        author: "Author Legacy",
        rating: 4,
        read_at: "2026-05-01",
        book_format: "audiobook",
        audio_minutes: 300,
        completions: [
          {
            id: 20,
            read_at: "2026-05-01",
            rating: 4,
            book_format: null,
            audio_minutes: null,
          },
        ],
      },
    ];

    const wrapUp = computeReadingYearWrapUp(items, "2026");
    expect(wrapUp.uniqueBooksFinished).toBe(2);
    expect(wrapUp.totalCompletions).toBe(3);
    expect(wrapUp.totalListeningMinutes).toBe(720);
    expect(wrapUp.completionsWithAudioMinutes).toBe(2);
    expect(wrapUp.formatMix.find((b) => b.key === "print")).toMatchObject({
      count: 1,
      meanRating: 4.5,
    });
    expect(wrapUp.formatMix.find((b) => b.key === "audiobook")).toMatchObject({
      count: 2,
      meanRating: 4.5,
    });
    const totalPct = wrapUp.formatMix.reduce((sum, b) => sum + b.percentage, 0);
    expect(totalPct).toBeCloseTo(100, 5);
  });
});
