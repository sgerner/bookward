import { describe, expect, it } from "vitest";
import {
  MISSING_METADATA_FIELDS,
  computeMetadataCompletenessSummary,
  getMissingMetadataFields,
  isMetadataFieldMissing,
  matchesMissingMetadataFilter,
  type MetadataCompletenessSourceItem,
} from "./metadata-completeness.js";

const COMPLETE_PRINT_BOOK: MetadataCompletenessSourceItem = {
  page_count: 340,
  audio_minutes: null,
  book_format: "print",
  cover_url: "https://covers.example/piranesi.jpg",
  isbn: "9781635575637",
  genres: ["Fantasy", "Literary Fiction"],
  original_language: "English",
  country: "United Kingdom",
  moods: ["mysterious", "reflective"],
  pace: "medium",
};

describe("metadata-completeness", () => {
  it("reports zero missing fields for a complete print book without audio_minutes", () => {
    expect(getMissingMetadataFields(COMPLETE_PRINT_BOOK)).toEqual([]);
    expect(isMetadataFieldMissing(COMPLETE_PRINT_BOOK, "audio_minutes")).toBe(
      false,
    );
    expect(matchesMissingMetadataFilter(COMPLETE_PRINT_BOOK, "")).toBe(true);
    expect(matchesMissingMetadataFilter(COMPLETE_PRINT_BOOK, "any")).toBe(false);
  });

  it("treats audio_minutes as missing only for audiobook format entries", () => {
    const audiobookMissing: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      book_format: "audiobook",
      audio_minutes: null,
    };
    const audiobookZero: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      book_format: "AUDIOBOOK",
      audio_minutes: 0,
    };
    const audiobookComplete: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      book_format: "audiobook",
      audio_minutes: 540,
    };
    const ebookWithoutAudio: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      book_format: "ebook",
      audio_minutes: null,
    };
    const unspecifiedWithoutAudio: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      book_format: null,
      audio_minutes: null,
    };

    expect(getMissingMetadataFields(audiobookMissing)).toEqual(["audio_minutes"]);
    expect(getMissingMetadataFields(audiobookZero)).toEqual(["audio_minutes"]);
    expect(getMissingMetadataFields(audiobookComplete)).toEqual([]);
    expect(getMissingMetadataFields(ebookWithoutAudio)).toEqual([]);
    expect(getMissingMetadataFields(unspecifiedWithoutAudio)).toEqual([]);
  });

  it("detects missing values across all nine tracked fields including empty and whitespace strings", () => {
    const emptyAudiobook: MetadataCompletenessSourceItem = {
      page_count: 0,
      audio_minutes: null,
      book_format: "audiobook",
      cover_url: "   ",
      isbn: "  ",
      isbn13: "",
      isbn10: "   ",
      genres: [" ", ""],
      original_language: "   ",
      country: "unknown",
      moods: [],
      pace: "  ",
    };

    expect(getMissingMetadataFields(emptyAudiobook)).toEqual([
      ...MISSING_METADATA_FIELDS,
    ]);
    for (const field of MISSING_METADATA_FIELDS) {
      expect(isMetadataFieldMissing(emptyAudiobook, field)).toBe(true);
      expect(matchesMissingMetadataFilter(emptyAudiobook, field)).toBe(true);
    }
    expect(matchesMissingMetadataFilter(emptyAudiobook, "any")).toBe(true);
  });

  it("recognizes shortlist isbn13 and isbn10 fields in addition to read isbn", () => {
    expect(
      isMetadataFieldMissing(
        { ...COMPLETE_PRINT_BOOK, isbn: null, isbn13: "9780143127741" },
        "isbn",
      ),
    ).toBe(false);
    expect(
      isMetadataFieldMissing(
        { ...COMPLETE_PRINT_BOOK, isbn: null, isbn10: "0143127748" },
        "isbn",
      ),
    ).toBe(false);
    expect(
      isMetadataFieldMissing(
        { ...COMPLETE_PRINT_BOOK, isbn: null, isbn13: "  ", isbn10: "" },
        "isbn",
      ),
    ).toBe(true);
  });

  it("ignores invalid page counts, ignored language/country placeholders, and invalid moods/pace", () => {
    const invalidBook: MetadataCompletenessSourceItem = {
      ...COMPLETE_PRINT_BOOK,
      page_count: -12,
      original_language: "n/a",
      country: "none",
      moods: ["not-a-real-mood"],
      pace: "blistering",
    };

    expect(getMissingMetadataFields(invalidBook)).toEqual([
      "page_count",
      "original_language",
      "country",
      "moods",
      "pace",
    ]);
  });

  it("computes per-field and aggregate completeness summaries", () => {
    const items: MetadataCompletenessSourceItem[] = [
      COMPLETE_PRINT_BOOK,
      {
        ...COMPLETE_PRINT_BOOK,
        page_count: null,
        country: null,
      },
      {
        ...COMPLETE_PRINT_BOOK,
        book_format: "audiobook",
        audio_minutes: null,
        cover_url: "",
        original_language: "  ",
        country: "",
      },
    ];

    const summary = computeMetadataCompletenessSummary(items);
    expect(summary).toEqual({
      totalBooks: 3,
      incompleteCount: 2,
      completeCount: 1,
      hasAnyMissing: true,
      counts: {
        page_count: 1,
        audio_minutes: 1,
        cover_url: 1,
        isbn: 0,
        genres: 0,
        original_language: 1,
        country: 2,
        moods: 0,
        pace: 0,
      },
    });
  });

  it("returns an all-complete summary when every book has its applicable metadata", () => {
    const summary = computeMetadataCompletenessSummary([COMPLETE_PRINT_BOOK]);
    expect(summary.incompleteCount).toBe(0);
    expect(summary.completeCount).toBe(1);
    expect(summary.hasAnyMissing).toBe(false);
  });
});
