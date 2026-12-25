import { describe, expect, it } from "vitest";
import {
  formatComponentProgressLabel,
  normalizeBookComponents,
  parseBookComponentPayload,
  parseBookComponentReorderPayload,
  summarizeBookComponents,
} from "./book-components.js";

describe("book-components helpers", () => {
  it("normalizes and sorts components by position then id", () => {
    const normalized = normalizeBookComponents([
      {
        id: 12,
        candidate_id: null,
        read_id: 5,
        position: 2,
        title: "  Division by Zero  ",
        component_type: "Story",
        is_read: true,
        completed_at: "2026-01-10",
        rating: 4.5,
        note: "  Unforgettable ending. ",
      },
      {
        id: 10,
        candidate_id: null,
        read_id: 5,
        position: 1,
        title: "Tower of Babylon",
        component_type: "novella",
        is_read: false,
        completed_at: "not-a-date",
        rating: 4.3,
        note: "",
      },
      {
        id: 11,
        title: "   ",
      },
    ]);

    expect(normalized).toHaveLength(2);
    expect(normalized[0]).toMatchObject({
      id: 10,
      position: 1,
      title: "Tower of Babylon",
      component_type: "novella",
      is_read: false,
      completed_at: null,
      rating: null,
      note: "",
    });
    expect(normalized[1]).toMatchObject({
      id: 12,
      position: 2,
      title: "Division by Zero",
      component_type: "story",
      is_read: true,
      completed_at: "2026-01-10",
      rating: 4.5,
      note: "Unforgettable ending.",
    });
  });

  it("validates create/update component payloads", () => {
    const ok = parseBookComponentPayload({
      title: "  Story of Your Life  ",
      component_type: "Novella",
      is_read: true,
      completed_at: "2026-02-14",
      rating: "4.75",
      note: "  Linguistic determinism at its best. ",
    });
    expect(ok).toEqual({
      ok: true,
      value: {
        title: "Story of Your Life",
        component_type: "novella",
        is_read: true,
        completed_at: "2026-02-14",
        rating: 4.75,
        note: "Linguistic determinism at its best.",
      },
    });

    expect(parseBookComponentPayload({ title: "   " }).ok).toBe(false);
    expect(
      parseBookComponentPayload({
        title: "Piece",
        component_type: "chapter",
      }).ok,
    ).toBe(false);
    expect(
      parseBookComponentPayload({
        title: "Piece",
        completed_at: "2026-02-30",
      }).ok,
    ).toBe(false);
    expect(
      parseBookComponentPayload({
        title: "Piece",
        rating: 4.1,
      }).ok,
    ).toBe(false);
    expect(
      parseBookComponentPayload({
        title: "Piece",
        is_read: "yes",
      }).ok,
    ).toBe(false);
  });

  it("validates reorder payloads", () => {
    expect(parseBookComponentReorderPayload({ ordered_ids: [3, 1, 2] })).toEqual({
      ok: true,
      value: { ordered_ids: [3, 1, 2] },
    });
    expect(parseBookComponentReorderPayload({ ordered_ids: [1, 1] }).ok).toBe(
      false,
    );
    expect(parseBookComponentReorderPayload({ ordered_ids: [0, 2] }).ok).toBe(
      false,
    );
    expect(parseBookComponentReorderPayload({ ordered_ids: "1,2" }).ok).toBe(
      false,
    );
  });

  it("summarizes and formats component read progress", () => {
    expect(summarizeBookComponents([])).toEqual({ read: 0, total: 0 });
    expect(formatComponentProgressLabel([])).toBe("");

    const sample = [
      { is_read: true },
      { is_read: false },
      { is_read: true },
      { is_read: true },
    ];
    expect(summarizeBookComponents(sample)).toEqual({ read: 3, total: 4 });
    expect(formatComponentProgressLabel(sample)).toBe("3 of 4 read");
  });
});
