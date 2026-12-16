import { describe, expect, it } from "vitest";
import {
  MAX_PERSONAL_TAGS,
  MAX_PERSONAL_TAG_LENGTH,
  PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE,
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_DUPLICATE_VALIDATION_MESSAGE,
  PERSONAL_TAG_EMPTY_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
  addPersonalTag,
  collectUniqueTags,
  hasPersonalTag,
  normalizePersonalTag,
  normalizePersonalTags,
  parsePersonalTagsPayload,
  parseSinglePersonalTagPayload,
  removePersonalTag,
  replacePersonalTagInList,
} from "./personal-tags";
import { matchesReadingHistorySearch } from "./reading-history-metadata";

describe("personal-tags helpers", () => {
  it("normalizes whitespace and deduplicates case-insensitively", () => {
    expect(normalizePersonalTag("  book   club \t ")).toBe("book club");
    expect(
      normalizePersonalTags([
        "  book-club ",
        "Library   Hold",
        "BOOK-CLUB",
        "   ",
        "owned",
      ]),
    ).toEqual(["book-club", "Library Hold", "owned"]);
  });

  it("caps stored tags at 20 tags and 40 characters", () => {
    const longTag = "a".repeat(MAX_PERSONAL_TAG_LENGTH + 10);
    expect(normalizePersonalTags([longTag])).toEqual([
      "a".repeat(MAX_PERSONAL_TAG_LENGTH),
    ]);

    const manyTags = Array.from({ length: MAX_PERSONAL_TAGS + 5 }, (_, i) => `tag-${i}`);
    expect(normalizePersonalTags(manyTags)).toHaveLength(MAX_PERSONAL_TAGS);
  });

  it("validates API payloads strictly", () => {
    expect(parsePersonalTagsPayload("book-club")).toEqual({
      ok: false,
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });
    expect(parsePersonalTagsPayload([123])).toEqual({
      ok: false,
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });
    expect(
      parsePersonalTagsPayload(["x".repeat(MAX_PERSONAL_TAG_LENGTH + 1)]),
    ).toEqual({
      ok: false,
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });
    expect(
      parsePersonalTagsPayload(
        Array.from({ length: MAX_PERSONAL_TAGS + 1 }, (_, i) => `tag-${i}`),
      ),
    ).toEqual({
      ok: false,
      message: PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE,
    });
    expect(
      parsePersonalTagsPayload(["  book-club  ", "BOOK-CLUB", "library   hold"]),
    ).toEqual({
      ok: true,
      value: ["book-club", "library hold"],
    });
  });

  it("adds, removes, collects, and matches personal tags", () => {
    expect(addPersonalTag(["book-club"], "   ")).toEqual({
      ok: false,
      message: PERSONAL_TAG_EMPTY_VALIDATION_MESSAGE,
    });
    expect(addPersonalTag(["book-club"], "BOOK-CLUB")).toEqual({
      ok: false,
      message: PERSONAL_TAG_DUPLICATE_VALIDATION_MESSAGE,
    });
    expect(addPersonalTag(["book-club"], "  library   hold ")).toEqual({
      ok: true,
      tags: ["book-club", "library hold"],
      added: "library hold",
    });

    expect(removePersonalTag(["book-club", "owned"], "BOOK-CLUB")).toEqual([
      "owned",
    ]);

    expect(
      collectUniqueTags([
        { tags: ["owned", "book-club"] },
        { tags: ["BOOK-CLUB", "summer-reads"] },
        {},
      ]),
    ).toEqual(["book-club", "owned", "summer-reads"]);

    expect(hasPersonalTag(["book-club", "owned"], "BOOK-CLUB")).toBe(true);
    expect(hasPersonalTag(["book-club", "owned"], "library-hold")).toBe(false);
  });

  it("matches personal tags in matchesReadingHistorySearch", () => {
    const readItem = {
      title: "The Shadow of the Wind",
      author: "Carlos Ruiz Zafon",
      source: "manual",
      tags: ["book-club", "barcelona-trip"],
    };
    expect(matchesReadingHistorySearch(readItem, "book-club")).toBe(true);
    expect(matchesReadingHistorySearch(readItem, "BARCELONA")).toBe(true);
    expect(matchesReadingHistorySearch(readItem, "library-hold")).toBe(false);
  });

  it("validates single tag payloads and replaces/merges tags in lists", () => {
    expect(parseSinglePersonalTagPayload("  sci-fi  ", "Tag required.")).toEqual({
      ok: true,
      value: "sci-fi",
    });
    expect(parseSinglePersonalTagPayload("   ", "Tag required.")).toEqual({
      ok: false,
      message: "Tag required.",
    });
    expect(
      parseSinglePersonalTagPayload(
        "x".repeat(MAX_PERSONAL_TAG_LENGTH + 1),
        "Tag required.",
      ),
    ).toEqual({
      ok: false,
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });

    expect(
      replacePersonalTagInList(
        ["sci-fi-favorites", "sci-fi", "book-club"],
        "SCI-FI-FAVORITES",
        "sci-fi",
      ),
    ).toEqual(["sci-fi", "book-club"]);
  });
});
