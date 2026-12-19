import { describe, expect, it } from "vitest";
import {
  normalizeChallengeShortlistOptions,
  normalizeReadingChallenges,
  validateChallengeInput,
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
});
