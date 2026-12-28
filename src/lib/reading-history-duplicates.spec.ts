import { describe, expect, it } from "vitest";
import {
  computeCombinedMergePreview,
  type DuplicateGroup,
  type DuplicateReadCandidate,
} from "./reading-history-duplicates.js";

function makeCandidate(
  overrides: Partial<DuplicateReadCandidate> & { id: number },
): DuplicateReadCandidate {
  return {
    title: "Pride and Prejudice",
    author: "Jane Austen",
    additional_authors: "",
    isbn: null,
    rating: null,
    read_at: null,
    source: "manual",
    created_at: null,
    review: "",
    page_count: null,
    tags: [],
    owned: false,
    book_format: null,
    content_warnings: null,
    exclude_from_recommendations: false,
    verified_work_id: null,
    has_verified_metadata: false,
    counts: {
      completions: 1,
      quotes: 0,
      custom_lists: 0,
      loans: 0,
      active_loans: 0,
      challenge_prompts: 0,
      recommendation_outcomes: 0,
    },
    ...overrides,
  };
}

function makeGroup(reads: DuplicateReadCandidate[]): DuplicateGroup {
  return {
    cluster_id: "cluster-1",
    match_reason: "exact_identity",
    match_reasons: ["exact_identity"],
    default_keeper_id: reads[0].id,
    has_active_loan_conflict: false,
    reads,
  };
}

describe("computeCombinedMergePreview", () => {
  it("does not bleed page_count from a different ISBN edition", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        isbn: "9780141439518",
        page_count: null,
      }),
      makeCandidate({
        id: 2,
        isbn: "9780140430721",
        page_count: 450,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBe("9780141439518");
    expect(preview.page_count).toBeNull();
  });

  it("prefers the ISBN-backed absorbed page_count over an un-ISBN'd keeper", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        title: "Dune",
        author: "Frank Herbert",
        isbn: null,
        page_count: 300,
      }),
      makeCandidate({
        id: 2,
        title: "Dune",
        author: "Frank Herbert",
        isbn: "9780441172719",
        page_count: 688,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBe("9780441172719");
    expect(preview.page_count).toBe(688);
  });

  it("keeps an un-ISBN'd keeper page_count when the ISBN-backed absorbed row has no page_count", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        title: "Dune",
        author: "Frank Herbert",
        isbn: null,
        page_count: 300,
      }),
      makeCandidate({
        id: 2,
        title: "Dune",
        author: "Frank Herbert",
        isbn: "9780441172719",
        page_count: null,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBe("9780441172719");
    expect(preview.page_count).toBe(300);
  });

  it("matches equivalent ISBN-10 and ISBN-13 editions for page_count", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        isbn: "9780141439518",
        page_count: null,
      }),
      makeCandidate({
        id: 2,
        isbn: "0-14-143951-3",
        page_count: 432,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBe("9780141439518");
    expect(preview.page_count).toBe(432);
  });

  it("falls back to the first non-null page_count when all rows lack canonical ISBNs", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        isbn: null,
        page_count: null,
      }),
      makeCandidate({
        id: 2,
        isbn: null,
        page_count: 304,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBeNull();
    expect(preview.page_count).toBe(304);
  });

  it("retains the keeper's page_count when both rows share the same canonical ISBN", () => {
    const group = makeGroup([
      makeCandidate({
        id: 1,
        isbn: "9780141439518",
        page_count: 400,
      }),
      makeCandidate({
        id: 2,
        isbn: "0141439513",
        page_count: 432,
      }),
    ]);

    const preview = computeCombinedMergePreview(group, 1);
    expect(preview.isbn).toBe("9780141439518");
    expect(preview.page_count).toBe(400);
  });
});
