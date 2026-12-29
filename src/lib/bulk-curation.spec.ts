import { describe, expect, it } from "vitest";
import {
  MAX_BULK_CURATION_IDS,
  normalizeBulkCandidateEditResponse,
  parseBulkCandidateRestoreItems,
  parseBulkPositiveIds,
  parseBulkTagInput,
  pruneBulkSelectionToVisible,
} from "./bulk-curation.js";

describe("pruneBulkSelectionToVisible", () => {
  it("returns null when the current selection is empty", () => {
    const selected = new Set<number>();
    const visible = [{ id: 301 }, { id: 302 }];

    expect(pruneBulkSelectionToVisible(selected, visible)).toBeNull();
  });

  it("returns null when every selected id is still visible", () => {
    const selected = new Set<number>([302, 301]);
    const visible = [{ id: 301 }, { id: 302 }, { id: 303 }];

    expect(pruneBulkSelectionToVisible(selected, visible)).toBeNull();
  });

  it("returns a pruned Set in visible item order when at least one selected id is hidden", () => {
    const selected = new Set<number>([303, 302, 301]);
    const visible = [{ id: 301 }, { id: 303 }];

    const pruned = pruneBulkSelectionToVisible(selected, visible);
    expect(pruned).not.toBeNull();
    expect([...pruned!]).toEqual([301, 303]);
    expect([...selected]).toEqual([303, 302, 301]);
  });

  it("returns an empty Set when no selected ids remain visible", () => {
    const selected = new Set<number>([501, 502]);

    const prunedWithOtherItems = pruneBulkSelectionToVisible(selected, [{ id: 503 }]);
    expect(prunedWithOtherItems).not.toBeNull();
    expect(prunedWithOtherItems!.size).toBe(0);

    const prunedWithEmptyVisible = pruneBulkSelectionToVisible(selected, []);
    expect(prunedWithEmptyVisible).not.toBeNull();
    expect(prunedWithEmptyVisible!.size).toBe(0);
  });

  it("deduplicates repeated ids in the visible list before comparing set sizes", () => {
    const selected = new Set<number>([301, 302]);
    const visible = [{ id: 301 }, { id: 301 }];

    const pruned = pruneBulkSelectionToVisible(selected, visible);
    expect(pruned).not.toBeNull();
    expect([...pruned!]).toEqual([301]);
  });
});

describe("candidate bulk curation helpers", () => {
  it("parses and deduplicates bulk tag input and positive IDs", () => {
    expect(parseBulkTagInput("  priority, PRIORITY, sci-fi \n")).toEqual({
      ok: true,
      tags: ["priority", "sci-fi"],
    });
    expect(parseBulkTagInput(" ,  ")).toEqual({
      ok: false,
      message: "Enter at least one tag.",
    });
    expect(parseBulkPositiveIds([3, 1, 3, 2])).toEqual({
      ok: true,
      value: [3, 1, 2],
    });
    expect(parseBulkPositiveIds([])).toMatchObject({ ok: false });
    expect(
      parseBulkPositiveIds(
        Array.from({ length: MAX_BULK_CURATION_IDS + 1 }, (_, i) => i + 1),
      ),
    ).toMatchObject({ ok: false });
  });

  it("parses candidate restore_items including tags, owned, book_format, and remove_from_list_id", () => {
    const parsed = parseBulkCandidateRestoreItems([
      {
        id: 10,
        tags: ["fantasy", "FANTASY"],
        owned: false,
        book_format: "Print",
        remove_from_list_id: 5,
      },
      {
        id: 11,
        book_format: null,
      },
      {
        id: 10,
        owned: true,
      },
    ]);
    expect(parsed).toEqual({
      ok: true,
      value: [
        {
          id: 10,
          tags: ["fantasy"],
          owned: false,
          book_format: "print",
          remove_from_list_id: 5,
        },
        {
          id: 11,
          book_format: null,
        },
      ],
    });

    expect(parseBulkCandidateRestoreItems([])).toMatchObject({ ok: false });
    expect(parseBulkCandidateRestoreItems([{ id: 0 }])).toMatchObject({ ok: false });
    expect(parseBulkCandidateRestoreItems([{ id: 1, owned: "yes" }])).toMatchObject({
      ok: false,
    });
    expect(
      parseBulkCandidateRestoreItems([{ id: 1, book_format: "vinyl" }]),
    ).toMatchObject({ ok: false });
    expect(
      parseBulkCandidateRestoreItems([{ id: 1, remove_from_list_id: -1 }]),
    ).toMatchObject({ ok: false });
  });

  it("normalizes candidate bulk edit responses", () => {
    const normalized = normalizeBulkCandidateEditResponse({
      updated: 1,
      skipped: 0,
      capped_count: 0,
      list_added_count: 1,
      list_skipped_existing_count: 0,
      list_removed_count: 0,
      items: [
        {
          id: 10,
          status: "saved",
          tags: ["  Priority "],
          previous_tags: [],
          owned: true,
          previous_owned: false,
          book_format: "audiobook",
          previous_book_format: null,
          added_to_list_id: 7,
          removed_from_list_id: null,
          changed: true,
          capped_tags: [],
        },
      ],
      job_id: null,
    });
    expect(normalized.items[0].tags).toEqual(["Priority"]);
    expect(normalized.items[0].book_format).toBe("audiobook");
    expect(normalized.items[0].added_to_list_id).toBe(7);
    expect(normalized.job_id).toBeNull();
  });
});
