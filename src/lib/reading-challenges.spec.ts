import { describe, expect, it } from "vitest";
import {
  buildChallengePromptSearchHref,
  isPromptInCompletedBingoLine,
  matchesShortlistChallengeFilter,
  normalizeCandidateChallengePrompts,
  normalizeChallengeShortlistOptions,
  normalizeReadingChallenges,
  normalizeShortlistChallengeFilter,
  validateChallengeInput,
  validateChallengeLayoutInput,
  validatePromptTitleInput,
} from "./reading-challenges.js";

describe("reading-challenges helpers", () => {
  it("normalizes challenges, prompt ordering, and completion counts", () => {
    const normalized = normalizeReadingChallenges([
      {
        id: 2,
        title: "2026 Bingo",
        year: "2026",
        description: "  Themed prompts  ",
        archived: false,
        prompts: [
          {
            id: 11,
            challenge_id: 2,
            title: "Second prompt",
            position: 1,
            candidate_id: 50,
            read_id: null,
            planned_book: {
              id: 50,
              title: "Piranesi",
              author: "Susanna Clarke",
              status: "saved",
            },
          },
          {
            id: 10,
            challenge_id: 2,
            title: "First prompt",
            position: 0,
            candidate_id: null,
            read_id: 77,
            completed_book: {
              id: 77,
              title: "Exhalation",
              author: "Ted Chiang",
              rating: 5,
              read_at: "2026-01-12",
            },
          },
        ],
      },
    ]);

    expect(normalized).toHaveLength(1);
    expect(normalized[0].total_prompts).toBe(2);
    expect(normalized[0].completed_prompts).toBe(1);
    expect(normalized[0].planned_prompts).toBe(1);
    expect(normalized[0].prompts.map((p) => p.id)).toEqual([10, 11]);
    expect(normalized[0].prompts[0].status).toBe("completed");
    expect(normalized[0].prompts[1].status).toBe("planned");
  });

  it("validates challenge and prompt inputs", () => {
    expect(validateChallengeInput({ title: "  ", year: "2026" })).toEqual({
      ok: false,
      error: "Challenge title is required.",
    });
    expect(validateChallengeInput({ title: "2026 List", year: "26" })).toEqual({
      ok: false,
      error: "Challenge year must be a four-digit year (e.g. 2026).",
    });
    expect(
      validateChallengeInput({
        title: "  2026   Sci-Fi  ",
        year: "2026",
        description: "  Favorites  ",
      }),
    ).toEqual({
      ok: true,
      title: "2026 Sci-Fi",
      year: "2026",
      description: "Favorites",
    });
    expect(validatePromptTitleInput("  ")).toEqual({
      ok: false,
      error: "Prompt title is required.",
    });
    expect(validatePromptTitleInput("  Translated novel  ")).toEqual({
      ok: true,
      title: "Translated novel",
    });
  });

  it("normalizes shortlist options cleanly", () => {
    expect(
      normalizeChallengeShortlistOptions([
        { id: 1, title: "Piranesi", author: "Susanna Clarke", status: "saved" },
        { id: 0, title: "Invalid" },
      ]),
    ).toEqual([
      { id: 1, title: "Piranesi", author: "Susanna Clarke", status: "saved" },
    ]);
  });

  it("normalizes bingo metadata, free space, lines, blackout, and duplicate books", () => {
    const prompts = Array.from({ length: 9 }, (_, pos) => ({
      id: 100 + pos,
      challenge_id: 5,
      title: pos === 4 ? "Free Space" : `Square ${pos + 1}`,
      position: pos,
      is_free_space: pos === 4,
      candidate_id: pos === 3 || pos === 5 ? 40 : null,
      read_id: pos === 0 || pos === 1 || pos === 2 || pos === 8 ? (pos === 8 ? 10 : 10 + pos) : null,
      planned_book:
        pos === 3 || pos === 5
          ? { id: 40, title: "Shared Shortlist", author: "Author", status: "saved" }
          : null,
      completed_book:
        pos === 0 || pos === 1 || pos === 2 || pos === 8
          ? {
              id: pos === 8 ? 10 : 10 + pos,
              title: pos === 8 || pos === 0 ? "Shared Read" : `Read ${pos}`,
              author: "Author",
              rating: 4,
              read_at: "2026-03-01",
            }
          : null,
    }));

    const [bingoChallenge] = normalizeReadingChallenges([
      {
        id: 5,
        title: "2026 Speculative Bingo",
        year: "2026",
        layout_mode: "bingo",
        grid_size: 3,
        free_center: true,
        prompts,
      },
    ]);

    expect(bingoChallenge.layout_mode).toBe("bingo");
    expect(bingoChallenge.grid_size).toBe(3);
    expect(bingoChallenge.free_center).toBe(true);
    expect(bingoChallenge.completed_prompts).toBe(5);
    expect(bingoChallenge.planned_prompts).toBe(2);
    expect(bingoChallenge.duplicate_read_ids).toEqual([10]);
    expect(bingoChallenge.duplicate_candidate_ids).toEqual([40]);
    expect(bingoChallenge.prompts[0].is_duplicate_book).toBe(true);
    expect(bingoChallenge.prompts[8].is_duplicate_book).toBe(true);
    expect(bingoChallenge.prompts[3].is_duplicate_book).toBe(true);
    expect(bingoChallenge.prompts[1].is_duplicate_book).toBe(false);
    expect(bingoChallenge.prompts[4].is_free_space).toBe(true);
    expect(bingoChallenge.prompts[4].completed).toBe(true);
    expect(bingoChallenge.prompts[4].row).toBe(1);
    expect(bingoChallenge.prompts[4].col).toBe(1);
    expect(bingoChallenge.bingo).toEqual({
      grid_size: 3,
      completed_rows: [0],
      completed_cols: [],
      main_diagonal: true,
      anti_diagonal: false,
      total_bingos: 2,
      blackout: false,
    });
    expect(isPromptInCompletedBingoLine(bingoChallenge.prompts[0], bingoChallenge.bingo)).toBe(true);
    expect(isPromptInCompletedBingoLine(bingoChallenge.prompts[4], bingoChallenge.bingo)).toBe(true);
    expect(isPromptInCompletedBingoLine(bingoChallenge.prompts[3], bingoChallenge.bingo)).toBe(false);
  });

  it("validates challenge layout inputs for list and bingo modes", () => {
    expect(validateChallengeLayoutInput({})).toEqual({
      ok: true,
      layout_mode: "list",
      grid_size: null,
      free_center: false,
    });
    expect(
      validateChallengeLayoutInput({
        layoutMode: "bingo",
        gridSize: "5",
        freeCenter: "1",
      }),
    ).toEqual({
      ok: true,
      layout_mode: "bingo",
      grid_size: 5,
      free_center: true,
    });
    expect(
      validateChallengeLayoutInput({
        layoutMode: "bingo",
        gridSize: 4,
        freeCenter: true,
      }),
    ).toEqual({
      ok: true,
      layout_mode: "bingo",
      grid_size: 4,
      free_center: false,
    });
    expect(
      validateChallengeLayoutInput({ layoutMode: "bingo", gridSize: 6 }),
    ).toEqual({
      ok: false,
      error: "Bingo grid size must be 3, 4, or 5.",
    });
    expect(validateChallengeLayoutInput({ layoutMode: "invalid" })).toEqual({
      ok: false,
      error: "Layout mode must be 'list' or 'bingo'.",
    });
  });

  it("normalizes shortlist challenge filters, matches candidate prompts, and builds semantic search links", () => {
    expect(normalizeShortlistChallengeFilter("")).toBe("");
    expect(normalizeShortlistChallengeFilter(" ANY ")).toBe("any");
    expect(normalizeShortlistChallengeFilter("none")).toBe("none");
    expect(normalizeShortlistChallengeFilter(" 42 ")).toBe("42");
    expect(normalizeShortlistChallengeFilter(7)).toBe("7");
    expect(normalizeShortlistChallengeFilter("0")).toBe("");
    expect(normalizeShortlistChallengeFilter("-3")).toBe("");
    expect(normalizeShortlistChallengeFilter("invalid")).toBe("");

    const prompts = normalizeCandidateChallengePrompts([
      {
        challenge_id: 10,
        challenge_title: "2026 Bingo",
        prompt_id: 101,
        prompt_title: "Winter World",
      },
      {
        challenge_id: 12,
        challenge_title: "Summer Reads",
        prompt_id: 201,
        prompt_title: "Short Novel",
      },
      { challenge_id: 0, challenge_title: "", prompt_id: 0, prompt_title: "" },
    ]);
    expect(prompts).toHaveLength(2);

    expect(matchesShortlistChallengeFilter(prompts, "")).toBe(true);
    expect(matchesShortlistChallengeFilter(prompts, "any")).toBe(true);
    expect(matchesShortlistChallengeFilter(prompts, "none")).toBe(false);
    expect(matchesShortlistChallengeFilter(prompts, "10")).toBe(true);
    expect(matchesShortlistChallengeFilter(prompts, "99")).toBe(false);
    expect(matchesShortlistChallengeFilter([], "any")).toBe(false);
    expect(matchesShortlistChallengeFilter([], "none")).toBe(true);
    expect(matchesShortlistChallengeFilter([], "10")).toBe(false);

    expect(buildChallengePromptSearchHref("saved", "  A novel set on an island  ")).toBe(
      "/?view=saved&q=A+novel+set+on+an+island&search_mode=semantic",
    );
    expect(buildChallengePromptSearchHref("discover", "Translated sci-fi")).toBe(
      "/?q=Translated+sci-fi&search_mode=semantic",
    );
  });
});
