import { describe, expect, it } from "vitest";
import {
  MAX_COMPARE_BOOKS,
  MIN_COMPARE_BOOKS,
  canCompareBookCount,
  formatBookComparison,
  pruneComparedBookIds,
  resolveComparedBooks,
  type ComparableBook,
} from "./book-compare.js";

function makeBook(overrides: Partial<ComparableBook> = {}): ComparableBook {
  return {
    id: 1,
    title: "Piranesi",
    author: "Susanna Clarke",
    cover_url: "https://example.com/piranesi.jpg",
    score: 91.6,
    explanation: ["Matches your 5-star fantasy reads", "Strong prose affinity"],
    reason: "Fallback reason",
    page_count: 272,
    audio_minutes: 418,
    book_format: "audiobook",
    genres: ["Fantasy", "Mystery", "fantasy"],
    moods: ["mysterious", "reflective"],
    pace: "medium",
    series_label: null,
    series_name: null,
    series_volume: null,
    is_standalone: true,
    series_continuation: false,
    series_context: null,
    content_warnings: "Isolation, memory loss",
    matched_content_warnings: ["Isolation"],
    owned: true,
    active_loan: {
      direction: "borrowed",
      counterparty: "Public Library",
      due_at: "2026-12-23",
    },
    recommended_by: "Alex",
    shortlist_position: 2,
    ...overrides,
  };
}

describe("book-compare bounds and selection helpers", () => {
  it("enforces MIN_COMPARE_BOOKS = 2 and MAX_COMPARE_BOOKS = 4", () => {
    expect(MIN_COMPARE_BOOKS).toBe(2);
    expect(MAX_COMPARE_BOOKS).toBe(4);
    expect(canCompareBookCount(0)).toBe(false);
    expect(canCompareBookCount(1)).toBe(false);
    expect(canCompareBookCount(2)).toBe(true);
    expect(canCompareBookCount(3)).toBe(true);
    expect(canCompareBookCount(4)).toBe(true);
    expect(canCompareBookCount(5)).toBe(false);
    expect(canCompareBookCount(2.5)).toBe(false);
  });

  it("resolves selected books in shortlist order, deduplicates, and caps at 4", () => {
    const shortlist = [
      makeBook({ id: 10, title: "First" }),
      makeBook({ id: 20, title: "Second" }),
      makeBook({ id: 30, title: "Third" }),
      makeBook({ id: 40, title: "Fourth" }),
      makeBook({ id: 50, title: "Fifth" }),
    ];

    const resolvedFromArray = resolveComparedBooks(shortlist, [
      50, 30, 10, 30, 999, 20, 40,
    ]);
    expect(resolvedFromArray.map((book) => book.id)).toEqual([10, 20, 30, 40]);

    const resolvedFromSet = resolveComparedBooks(
      shortlist,
      new Set([40, 20]),
    );
    expect(resolvedFromSet.map((book) => book.id)).toEqual([20, 40]);
  });

  it("prunes compared book IDs when books leave the shortlist", () => {
    const shortlist = [
      makeBook({ id: 10 }),
      makeBook({ id: 30 }),
    ];
    expect(pruneComparedBookIds([30, 20, 10], shortlist)).toEqual([10, 30]);
    expect(pruneComparedBookIds([20, 40], shortlist)).toEqual([]);
  });
});

describe("formatBookComparison", () => {
  it("formats populated metadata using Bookward formatters", () => {
    const entry = formatBookComparison(makeBook(), {
      shortlistPosition: 2,
      today: "2026-12-21",
    });

    expect(entry.fitScoreValue).toBe(92);
    expect(entry.fitScoreLabel).toBe("92 / 100");
    expect(entry.explanationItems).toEqual([
      "Matches your 5-star fantasy reads",
      "Strong prose affinity",
    ]);
    expect(entry.explanationFallback).toBeNull();
    expect(entry.pageCountLabel).toBe("272 pages");
    expect(entry.audioDurationLabel).toBe("6h 58m audio");
    expect(entry.formatLabel).toBe("Audiobook");
    expect(entry.lengthFallback).toBeNull();
    expect(entry.moodLabels).toEqual(["Mysterious", "Reflective"]);
    expect(entry.paceLabel).toBe("Medium");
    expect(entry.moodPaceFallback).toBeNull();
    expect(entry.genres).toEqual(["Fantasy", "Mystery"]);
    expect(entry.genresFallback).toBeNull();
    expect(entry.matchedContentWarnings).toEqual(["Isolation"]);
    expect(entry.contentWarningsText).toBe("Isolation, memory loss");
    expect(entry.contentWarningsFallback).toBeNull();
    expect(entry.seriesStatusLabel).toBe("Standalone");
    expect(entry.ownershipLabel).toBe("Owned");
    expect(entry.loanBadgeText).toBe("Borrowed · Public Library");
    expect(entry.loanDueText).toBe("Due in 2d (2026-12-23)");
    expect(entry.loanUrgency).toBe("due_soon");
    expect(entry.recommenderLabel).toBe("Alex");
    expect(entry.hasRecommender).toBe(true);
    expect(entry.shortlistPosition).toBe(2);
    expect(entry.isPinnedFirst).toBe(false);
  });

  it("provides clear fallback labels when optional metadata is missing", () => {
    const sparse = makeBook({
      id: 2,
      title: "Sparse Book",
      author: "Unknown Author",
      cover_url: "",
      score: null,
      explanation: [],
      reason: "",
      page_count: null,
      audio_minutes: null,
      book_format: null,
      genres: [],
      moods: [],
      pace: null,
      series_label: null,
      series_name: null,
      series_volume: null,
      is_standalone: false,
      series_continuation: false,
      series_context: null,
      content_warnings: null,
      matched_content_warnings: [],
      owned: false,
      active_loan: null,
      recommended_by: null,
      shortlist_position: null,
    });

    const entry = formatBookComparison(sparse);

    expect(entry.fitScoreLabel).toBe("Not scored");
    expect(entry.explanationItems).toEqual([]);
    expect(entry.explanationFallback).toBe("No match notes yet");
    expect(entry.pageCountLabel).toBeNull();
    expect(entry.audioDurationLabel).toBeNull();
    expect(entry.formatLabel).toBeNull();
    expect(entry.lengthFallback).toBe("Length and format not listed");
    expect(entry.moodLabels).toEqual([]);
    expect(entry.paceLabel).toBeNull();
    expect(entry.moodPaceFallback).toBe("Moods and pace not set");
    expect(entry.genres).toEqual([]);
    expect(entry.genresFallback).toBe("No genres listed");
    expect(entry.matchedContentWarnings).toEqual([]);
    expect(entry.contentWarningsText).toBeNull();
    expect(entry.contentWarningsFallback).toBe("None listed");
    expect(entry.seriesStatusLabel).toBe("Standalone / not in a series");
    expect(entry.ownershipLabel).toBe("Not owned");
    expect(entry.loanBadgeText).toBeNull();
    expect(entry.loanDueText).toBeNull();
    expect(entry.recommenderLabel).toBe("Not specified");
    expect(entry.hasRecommender).toBe(false);
    expect(entry.shortlistPosition).toBeNull();
    expect(entry.isPinnedFirst).toBe(false);
  });

  it("formats series name + volume, continuation context, reason fallback, and pinned #1 state", () => {
    const book = makeBook({
      id: 3,
      explanation: [],
      reason: "Next in a series you rated 5 stars",
      series_label: null,
      series_name: "The Locked Tomb",
      series_volume: "4",
      is_standalone: false,
      series_continuation: true,
      series_context: "You read #1–#3",
      shortlist_position: 1,
      active_loan: {
        direction: "lent",
        counterparty: "Sam",
        due_at: "2026-12-19",
      },
    });

    const entry = formatBookComparison(book, {
      shortlistPosition: 1,
      today: "2026-12-21",
    });

    expect(entry.explanationItems).toEqual(["Next in a series you rated 5 stars"]);
    expect(entry.seriesStatusLabel).toBe("The Locked Tomb #4");
    expect(entry.seriesContext).toBe("You read #1–#3");
    expect(entry.isSeriesContinuation).toBe(true);
    expect(entry.isPinnedFirst).toBe(true);
    expect(entry.loanBadgeText).toBe("Lent · Sam");
    expect(entry.loanDueText).toBe("Overdue 2d (2026-12-19)");
    expect(entry.loanUrgency).toBe("overdue");
  });

  it("renders personalized reading and listening finish estimates alongside raw counts", () => {
    const defaultEntry = formatBookComparison(makeBook());
    // Raw counts preserved
    expect(defaultEntry.pageCountLabel).toBe("272 pages");
    expect(defaultEntry.audioDurationLabel).toBe("6h 58m audio");
    // Default speeds: 272p @ 40 pph = 408m (6h 48m); 418m @ 1.0x = 6h 58m
    expect(defaultEntry.estimatedReadTimeLabel).toBe("~6h 48m read");
    expect(defaultEntry.estimatedListenTimeLabel).toBe("~6h 58m at 1.0x");
    expect(defaultEntry.estimatedFinishMinutes).toBe(418);

    const fasterEntry = formatBookComparison(makeBook(), {
      speedPreferences: { pagesPerHour: 60, audioPlaybackSpeed: 1.5 },
    });
    // Raw counts still preserved
    expect(fasterEntry.pageCountLabel).toBe("272 pages");
    expect(fasterEntry.audioDurationLabel).toBe("6h 58m audio");
    // 272p @ 60 pph = 272m (4h 32m); 418m @ 1.5x = 279m (4h 39m)
    expect(fasterEntry.estimatedReadTimeLabel).toBe("~4h 32m read");
    expect(fasterEntry.estimatedListenTimeLabel).toBe("~4h 39m at 1.5x");
    expect(fasterEntry.estimatedFinishMinutes).toBe(279);
  });
});
