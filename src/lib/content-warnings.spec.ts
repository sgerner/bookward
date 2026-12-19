import { describe, expect, it } from "vitest";
import {
  canonicalContentWarningKey,
  extractContentWarningEntry,
  matchedContentWarnings,
  normalizeContentWarningMode,
  parseContentWarningsPayload,
  MAX_CONTENT_WARNINGS_NOTE_LENGTH,
} from "./content-warnings";
import {
  reconcileDiscoverContentWarnings,
  type ReconcilableBook,
} from "./discover-reconciliation";

describe("content-warnings helpers", () => {
  it("normalizes keys, display names, and mode safely", () => {
    expect(canonicalContentWarningKey("  Animal   Harm  ")).toBe("animal harm");
    expect(extractContentWarningEntry("  Medical   Trauma  ")).toEqual({
      key: "medical trauma",
      name: "Medical Trauma",
    });
    expect(extractContentWarningEntry("  ,,,  ")).toBeNull();
    expect(normalizeContentWarningMode("hide")).toBe("hide");
    expect(normalizeContentWarningMode("HIDE")).toBe("hide");
    expect(normalizeContentWarningMode("flag")).toBe("flag");
    expect(normalizeContentWarningMode("unknown")).toBe("flag");
  });

  it("matches personal terms case-insensitively with word boundaries", () => {
    const terms = [
      { key: "war", name: "War" },
      { key: "animal harm", name: "Animal harm" },
      { key: "medical trauma", name: "Medical trauma" },
    ];

    // No substring false positives
    expect(
      matchedContentWarnings(
        {
          synopsis: "An award-winning novel moving forward into a bright future.",
          genres: ["Science Fiction", "Awards"],
          content_warnings: null,
        },
        terms,
      ),
    ).toEqual([]);

    // Matches mixed case and extra whitespace across synopsis, genres, and note
    expect(
      matchedContentWarnings(
        {
          synopsis: "A gripping story about   ANIMAL\n  HARM  during a cold winter.",
          genres: ["Medical Trauma"],
          content_warnings: "Brief war scene in chapter 2.",
        },
        terms,
      ),
    ).toEqual(["War", "Animal harm", "Medical trauma"]);
  });

  it("validates content_warnings note payloads", () => {
    expect(parseContentWarningsPayload(null)).toEqual({ ok: true, value: null });
    expect(parseContentWarningsPayload("   ")).toEqual({ ok: true, value: null });
    expect(parseContentWarningsPayload("  grief\r\nloss  ")).toEqual({
      ok: true,
      value: "grief\nloss",
    });
    expect(parseContentWarningsPayload(123).ok).toBe(false);
    expect(
      parseContentWarningsPayload("x".repeat(MAX_CONTENT_WARNINGS_NOTE_LENGTH + 1)).ok,
    ).toBe(false);
  });
});

describe("reconcileDiscoverContentWarnings", () => {
  const makeBook = (
    id: number,
    overrides: Partial<ReconcilableBook> = {},
  ): ReconcilableBook => ({
    id,
    status: "recommended",
    synopsis: `Synopsis for book ${id}`,
    genres: ["Science Fiction"],
    content_warnings: null,
    ...overrides,
  });

  it("is a no-op in flag mode or when content warning terms are empty", () => {
    const books = [
      makeBook(1, { synopsis: "A brutal war story." }),
      makeBook(2, { synopsis: "A cozy mystery." }),
    ];

    const flagResult = reconcileDiscoverContentWarnings({
      workspaceDiscoverBooks: books,
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: books,
      workspaceDigestBooks: books,
      unfilteredDiscoverOffset: 2,
      filteredDiscoverOffset: 2,
      filteredDiscoverLoadedKey: "sf",
      contentWarningTerms: [{ key: "war", name: "War" }],
      contentWarningMode: "flag",
    });
    expect(flagResult.didPrune).toBe(false);
    expect(flagResult.workspaceDiscoverBooks).toHaveLength(2);
    expect(flagResult.filteredDiscoverBooks).toHaveLength(2);
    expect(flagResult.workspaceDigestBooks).toHaveLength(2);
    expect(flagResult.unfilteredDiscoverOffset).toBe(2);
    expect(flagResult.filteredDiscoverOffset).toBe(2);

    const emptyTermsResult = reconcileDiscoverContentWarnings({
      workspaceDiscoverBooks: books,
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: books,
      unfilteredDiscoverOffset: 2,
      filteredDiscoverOffset: 2,
      filteredDiscoverLoadedKey: "sf",
      contentWarningTerms: [],
      contentWarningMode: "hide",
    });
    expect(emptyTermsResult.didPrune).toBe(false);
    expect(emptyTermsResult.workspaceDiscoverBooks).toHaveLength(2);
  });

  it("prunes matching recommended books across all slices, deduplicates unfiltered IDs, and preserves non-recommended statuses", () => {
    const matchingWorkspace = makeBook(1, { synopsis: "A story of war." });
    const matchingDuplicate = makeBook(1, { synopsis: "A story of war." });
    const matchingAdditional = makeBook(2, { genres: ["War Fiction"] });
    const unhidden = makeBook(3, { synopsis: "A peaceful journey." });
    const savedMatching = makeBook(4, {
      status: "saved",
      synopsis: "Saved book about war.",
    });
    const rejectedMatching = makeBook(5, {
      status: "rejected",
      content_warnings: "war",
    });
    const digestMatching = makeBook(6, { content_warnings: "Depicts war." });

    const result = reconcileDiscoverContentWarnings({
      workspaceDiscoverBooks: [
        matchingWorkspace,
        unhidden,
        savedMatching,
        rejectedMatching,
      ],
      additionalDiscoverBooks: [matchingDuplicate, matchingAdditional],
      filteredDiscoverBooks: [matchingWorkspace, unhidden, savedMatching],
      workspaceDigestBooks: [digestMatching, unhidden, savedMatching],
      unfilteredDiscoverOffset: 5,
      filteredDiscoverOffset: 3,
      filteredDiscoverLoadedKey: "genre:sf",
      contentWarningTerms: [{ key: "war", name: "War" }],
      contentWarningMode: "hide",
    });

    expect(result.didPrune).toBe(true);
    expect(result.workspaceDiscoverBooks.map((b) => b.id)).toEqual([3, 4, 5]);
    expect(result.additionalDiscoverBooks).toEqual([]);
    expect(result.filteredDiscoverBooks.map((b) => b.id)).toEqual([3, 4]);
    expect(result.workspaceDigestBooks?.map((b) => b.id)).toEqual([3, 4]);
    // Unique removed unfiltered IDs: {1, 2} => 2 (not 3 despite duplicate ID 1)
    expect(result.removedUnfilteredCount).toBe(2);
    expect(result.unfilteredDiscoverOffset).toBe(3);
    expect(result.removedFilteredCount).toBe(1);
    expect(result.filteredDiscoverOffset).toBe(2);
    expect(result.removedDigestCount).toBe(1);
  });

  it("respects bookContentWarningsOverrides, clamps offsets at zero, and preserves unloaded filtered offset", () => {
    const cleanBook = makeBook(10, { synopsis: "Quiet pastoral story." });
    const clearedNoteBook = makeBook(11, {
      synopsis: "Quiet pastoral story.",
      content_warnings: "Contains war",
    });

    const result = reconcileDiscoverContentWarnings({
      workspaceDiscoverBooks: [cleanBook, clearedNoteBook],
      additionalDiscoverBooks: [],
      filteredDiscoverBooks: [cleanBook, clearedNoteBook],
      unfilteredDiscoverOffset: 0,
      filteredDiscoverOffset: 4,
      filteredDiscoverLoadedKey: "",
      contentWarningTerms: [{ key: "war", name: "War" }],
      contentWarningMode: "hide",
      bookContentWarningsOverrides: {
        10: "Includes war themes",
        11: null,
      },
    });

    expect(result.didPrune).toBe(true);
    expect(result.workspaceDiscoverBooks.map((b) => b.id)).toEqual([11]);
    expect(result.filteredDiscoverBooks.map((b) => b.id)).toEqual([11]);
    expect(result.removedUnfilteredCount).toBe(1);
    expect(result.unfilteredDiscoverOffset).toBe(0);
    expect(result.removedFilteredCount).toBe(1);
    // Unloaded filtered slice key ("") preserves filteredDiscoverOffset
    expect(result.filteredDiscoverOffset).toBe(4);
  });
});
