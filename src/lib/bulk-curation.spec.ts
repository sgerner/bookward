import { describe, expect, it } from "vitest";
import { pruneBulkSelectionToVisible } from "./bulk-curation.js";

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
