import { describe, expect, it, vi } from "vitest";
import {
  DELETE_TARGET_VALIDATION_MESSAGE,
  buildReadDeletionFocusTargets,
  formatReadRemovalConfirmation,
  parseReadingHistoryDeleteTarget,
  preserveFocusAfterReadDeletion,
  shouldWarnGoodreadsFeedSync,
} from "./reading-history-delete";

describe("reading-history-delete helpers", () => {
  it("validates target_status and defaults omitted values to discover", () => {
    expect(parseReadingHistoryDeleteTarget(undefined)).toEqual({
      ok: true,
      value: "discover",
    });
    expect(parseReadingHistoryDeleteTarget("discover")).toEqual({
      ok: true,
      value: "discover",
    });
    expect(parseReadingHistoryDeleteTarget(" shortlist ")).toEqual({
      ok: true,
      value: "shortlist",
    });

    for (const bad of [null, "", "   ", "read", "saved", 123, true, {}]) {
      expect(parseReadingHistoryDeleteTarget(bad)).toEqual({
        ok: false,
        message: DELETE_TARGET_VALIDATION_MESSAGE,
      });
    }
  });

  it("detects active Goodreads RSS feed sync URLs", () => {
    expect(shouldWarnGoodreadsFeedSync(undefined)).toBe(false);
    expect(shouldWarnGoodreadsFeedSync(null)).toBe(false);
    expect(shouldWarnGoodreadsFeedSync("")).toBe(false);
    expect(shouldWarnGoodreadsFeedSync("   ")).toBe(false);
    expect(
      shouldWarnGoodreadsFeedSync(
        "https://www.goodreads.com/review/list_rss/12345?shelf=read",
      ),
    ).toBe(true);
  });

  it("formats assistive confirmation announcements for Discover, Shortlist, dormant candidates, and multi-edition suppression", () => {
    expect(
      formatReadRemovalConfirmation({
        title: "Piranesi",
        targetStatus: "discover",
        restoredCandidates: [{ id: 7, status: "recommended" }],
      }),
    ).toBe('Removed "Piranesi" from read history and returned it to Discover.');

    expect(
      formatReadRemovalConfirmation({
        title: "Piranesi",
        targetStatus: "discover",
        restoredCandidates: [{ id: 7, status: "new" }],
      }),
    ).toBe('Removed "Piranesi" from read history.');

    expect(
      formatReadRemovalConfirmation({
        title: "Piranesi",
        targetStatus: "discover",
        restoredCandidates: [],
      }),
    ).toBe('Removed "Piranesi" from read history.');

    expect(
      formatReadRemovalConfirmation({
        title: "Dune",
        targetStatus: "shortlist",
        restoredCandidates: [{ id: 12, status: "saved" }],
      }),
    ).toBe('Removed "Dune" from read history and moved it to your Shortlist.');

    expect(
      formatReadRemovalConfirmation({
        title: "Dune",
        targetStatus: "shortlist",
        restoredCandidates: [{ id: 12, status: "imported" }],
      }),
    ).toBe('Removed "Dune" from read history and moved it to your Shortlist.');

    expect(
      formatReadRemovalConfirmation({
        title: "Unmatched Import",
        targetStatus: "shortlist",
        restoredCandidates: [],
      }),
    ).toBe(
      'Removed "Unmatched Import" from read history. No matching catalog book was found for your Shortlist.',
    );

    expect(
      formatReadRemovalConfirmation({
        title: "The Left Hand of Darkness",
        targetStatus: "discover",
        restoredCandidates: [],
        stillSuppressedByOtherRead: true,
      }),
    ).toBe(
      'Removed "The Left Hand of Darkness" from read history. Another read edition of this book is still in your history, so catalog recommendations remain suppressed.',
    );
  });

  it("builds ordered focus fallback selectors excluding deletedId and skips inert fading cards", () => {
    const historyTargets = buildReadDeletionFocusTargets({
      surface: "history",
      nextFocusId: 42,
      deletedId: 41,
    });
    expect(historyTargets[0]).toBe('[data-remove-read-trigger="history-42"]');
    expect(historyTargets[1]).toBe(
      '[data-remove-read-trigger^="history-"]:not([data-remove-read-trigger="history-41"])',
    );
    expect(historyTargets).toContain("#reading-history-rating-filter");

    const focusSpy = vi.fn();
    const inertFocusSpy = vi.fn();
    const fakeRoot = {
      querySelector: vi.fn((selector: string) => {
        if (selector === '[data-remove-read-trigger="history-42"]') {
          return { focus: inertFocusSpy, inert: true } as unknown as HTMLElement;
        }
        if (
          selector ===
          '[data-remove-read-trigger^="history-"]:not([data-remove-read-trigger="history-41"])'
        ) {
          return { focus: focusSpy } as unknown as HTMLElement;
        }
        return null;
      }),
    } as unknown as ParentNode;

    expect(
      preserveFocusAfterReadDeletion({
        surface: "history",
        nextFocusId: 42,
        deletedId: 41,
        root: fakeRoot,
      }),
    ).toBe(true);
    expect(inertFocusSpy).not.toHaveBeenCalled();
    expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true });

    const fallbackFocusSpy = vi.fn();
    const emptyHistoryRoot = {
      querySelector: vi.fn((selector: string) =>
        selector === "#reading-history-rating-filter"
          ? ({ focus: fallbackFocusSpy } as unknown as HTMLElement)
          : null,
      ),
    } as unknown as ParentNode;

    expect(
      preserveFocusAfterReadDeletion({
        surface: "history",
        nextFocusId: null,
        deletedId: 41,
        root: emptyHistoryRoot,
      }),
    ).toBe(true);
    expect(fallbackFocusSpy).toHaveBeenCalledWith({ preventScroll: true });

    const recentFallbackSpy = vi.fn();
    const emptyRecentRoot = {
      querySelector: vi.fn((selector: string) =>
        selector === "#recent-reads-view-history"
          ? ({ focus: recentFallbackSpy } as unknown as HTMLElement)
          : null,
      ),
    } as unknown as ParentNode;

    expect(
      preserveFocusAfterReadDeletion({
        surface: "recent",
        nextFocusId: null,
        deletedId: 9,
        root: emptyRecentRoot,
      }),
    ).toBe(true);
    expect(recentFallbackSpy).toHaveBeenCalledWith({ preventScroll: true });
  });
});
