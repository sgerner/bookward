import { describe, expect, it, vi } from "vitest";
import {
  HISTORY_ID_VALIDATION_MESSAGE,
  QUARTER_STAR_RATINGS,
  RATING_VALIDATION_MESSAGE,
  applyRatingOverrides,
  createReadingHistoryRatingController,
  effectiveBookRating,
  formatRatingConfirmation,
  isQuarterStarRating,
  parseQuarterStarRating,
  parseReadingHistoryId,
  parseStarRating,
  parseWholeStarRating,
  preserveRatingFocusAfterUpdate,
  starButtonLabel,
  type FocusDocumentLike,
  type FocusableElementLike,
} from "./reading-history-ratings";
import {
  getOrCreateReadingHistoryCacheEntry,
  markCachedReadingHistoryDate,
  markCachedReadingHistoryRating,
  markCachedReadingHistoryReview,
  markCachedReadingHistorySource,
  subscribeCachedReadingHistoryItems,
} from "./components/reader/shared-rating-session";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("reading history rating helpers", () => {
  it("accepts quarter-star increments 0.25 through 5.0 and explicit null for unrated", () => {
    expect(QUARTER_STAR_RATINGS).toHaveLength(20);
    expect(QUARTER_STAR_RATINGS[0]).toBe(0.25);
    expect(QUARTER_STAR_RATINGS[19]).toBe(5);
    for (const rating of QUARTER_STAR_RATINGS) {
      expect(isQuarterStarRating(rating)).toBe(true);
      expect(parseStarRating(rating)).toEqual({ ok: true, value: rating });
      expect(parseWholeStarRating(String(rating))).toEqual({ ok: true, value: rating });
      expect(parseQuarterStarRating(` ${rating.toFixed(2)} `)).toEqual({ ok: true, value: rating });
    }
    expect(isQuarterStarRating(3.33)).toBe(false);
    expect(isQuarterStarRating(0)).toBe(false);
    expect(parseStarRating(null)).toEqual({ ok: true, value: null });
  });

  it("rejects missing (undefined), empty strings, out-of-range, non-quarter fractional, boolean, and malformed rating values", () => {
    for (const invalid of [
      undefined,
      "",
      "   ",
      0,
      0.1,
      0.24,
      -0.25,
      -1,
      5.25,
      6,
      3.3,
      3.125,
      Number.NaN,
      Number.POSITIVE_INFINITY,
      true,
      false,
      "0",
      "0.0",
      "6",
      "3.3",
      "1e0",
      "five",
      {},
      [],
    ]) {
      expect(parseWholeStarRating(invalid)).toEqual({
        ok: false,
        message: RATING_VALIDATION_MESSAGE,
      });
    }
  });

  it("validates positive integer reading history IDs", () => {
    expect(parseReadingHistoryId(1)).toEqual({ ok: true, value: 1 });
    expect(parseReadingHistoryId("42")).toEqual({ ok: true, value: 42 });
    for (const invalid of [0, -5, 1.5, true, null, undefined, "", "0", "abc", {}]) {
      expect(parseReadingHistoryId(invalid)).toEqual({
        ok: false,
        message: HISTORY_ID_VALIDATION_MESSAGE,
      });
    }
  });

  it("synchronizes rating overrides across History and Recent reads including null unrated", () => {
    const historyItems = [
      { id: 10, title: "Piranesi", rating: 4 },
      { id: 11, title: "Station Eleven", rating: null },
    ];
    const recentReads = [
      { id: 10, title: "Piranesi", rating: 4 },
      { id: 11, title: "Station Eleven", rating: null },
    ];
    const overrides: Record<number, number | null> = {
      10: null,
      11: 5,
    };

    expect(effectiveBookRating(10, 4, overrides)).toBeNull();
    expect(effectiveBookRating(11, null, overrides)).toBe(5);
    expect(effectiveBookRating(99, 3, overrides)).toBe(3);

    expect(applyRatingOverrides(historyItems, overrides)).toEqual([
      { id: 10, title: "Piranesi", rating: null },
      { id: 11, title: "Station Eleven", rating: 5 },
    ]);
    expect(applyRatingOverrides(recentReads, overrides)).toEqual([
      { id: 10, title: "Piranesi", rating: null },
      { id: 11, title: "Station Eleven", rating: 5 },
    ]);
  });

  it("formats accessible star button labels and confirmations", () => {
    expect(starButtonLabel(1)).toBe("1 star");
    expect(starButtonLabel(5)).toBe("5 stars");
    expect(formatRatingConfirmation("Piranesi", 5)).toBe('Rated "Piranesi" 5 stars.');
    expect(formatRatingConfirmation("Piranesi", 1)).toBe('Rated "Piranesi" 1 star.');
    expect(formatRatingConfirmation("Piranesi", null)).toBe(
      'Cleared rating for "Piranesi". Marked as unrated.',
    );
  });
});

describe("reading history rating controller — per-id serialization & rollback", () => {
  it("serializes rapid edits per book id and coalesces intermediate ratings so stale PUTs never overwrite newer ones", async () => {
    const firstPut = deferred<number | null>();
    const secondPut = deferred<number | null>();
    const serverAppliedOrder: Array<{ id: number; rating: number | null }> = [];
    const saveCalls: Array<{ id: number; rating: number | null }> = [];
    const successes: Array<{ id: number; title: string; rating: number | null }> = [];
    let historyRowRating: number | null = null;

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn((id, rating) => {
        saveCalls.push({ id, rating });
        if (saveCalls.length === 1) {
          return firstPut.promise.then((res) => {
            serverAppliedOrder.push({ id, rating: res });
            return res;
          });
        }
        return secondPut.promise.then((res) => {
          serverAppliedOrder.push({ id, rating: res });
          return res;
        });
      }),
      onItemRatingChange: (_id, rating) => {
        historyRowRating = rating;
      },
      onCommittedSuccess: (res) => successes.push(res),
      doc: null,
    });

    const book = { id: 10, title: "Piranesi", rating: null };
    const p1 = controller.update(book, 2);
    const p2 = controller.update(book, 4);
    const p3 = controller.update(book, 5);

    // Optimistic UI immediately reflects latest value (5), while ONLY the first PUT (2) is in flight
    expect(historyRowRating).toBe(5);
    expect(controller.getState().overrides[10]).toBe(5);
    expect(controller.getState().pendingIds.has(10)).toBe(true);
    expect(saveCalls).toEqual([{ id: 10, rating: 2 }]);

    // Even when PUT(2) finishes slowly, PUT(5) only starts AFTER PUT(2) resolves, skipping superseded 4
    firstPut.resolve(2);
    await Promise.resolve();
    await Promise.resolve();

    expect(saveCalls).toEqual([
      { id: 10, rating: 2 },
      { id: 10, rating: 5 },
    ]);
    expect(controller.getState().overrides[10]).toBe(5);
    expect(controller.getState().pendingIds.has(10)).toBe(true);
    expect(successes).toHaveLength(0);

    secondPut.resolve(5);
    await Promise.all([p1, p2, p3]);

    expect(serverAppliedOrder).toEqual([
      { id: 10, rating: 2 },
      { id: 10, rating: 5 },
    ]);
    expect(historyRowRating).toBe(5);
    expect(controller.getState().overrides[10]).toBe(5);
    expect(controller.getState().committed[10]).toBe(5);
    expect(controller.getState().pendingIds.size).toBe(0);
    expect(successes).toEqual([{ id: 10, title: "Piranesi", rating: 5 }]);
  });

  it("allows concurrent edits on distinct book IDs without blocking each other", async () => {
    const putA = deferred<number | null>();
    const putB = deferred<number | null>();
    const inFlightCalls: Array<{ id: number; rating: number | null }> = [];

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn((id, rating) => {
        inFlightCalls.push({ id, rating });
        return id === 10 ? putA.promise : putB.promise;
      }),
      doc: null,
    });

    const pA = controller.update({ id: 10, title: "Book A", rating: null }, 5);
    const pB = controller.update({ id: 11, title: "Book B", rating: 3 }, null);

    expect(inFlightCalls).toEqual([
      { id: 10, rating: 5 },
      { id: 11, rating: null },
    ]);
    expect([...controller.getState().pendingIds]).toEqual([10, 11]);

    putB.resolve(null);
    await pB;
    expect(controller.getState().pendingIds.has(11)).toBe(false);
    expect(controller.getState().pendingIds.has(10)).toBe(true);

    putA.resolve(5);
    await pA;
    expect(controller.getState().pendingIds.size).toBe(0);
  });

  it("rolls optimistic rating changes back to the last server-confirmed rating on error", async () => {
    const rollbacks: Array<{
      id: number;
      revertedRating: number | null;
      serverMutatedBeforeFailure: boolean;
      message: string;
    }> = [];
    const itemRatings = new Map<number, number | null>([
      [10, null],
      [11, 4],
    ]);

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn().mockRejectedValue(new Error("Service unavailable")),
      onItemRatingChange: (id, rating) => {
        itemRatings.set(id, rating);
      },
      onRollbackError: ({ id, revertedRating, serverMutatedBeforeFailure, error }) => {
        rollbacks.push({
          id,
          revertedRating,
          serverMutatedBeforeFailure,
          message: error instanceof Error ? error.message : String(error),
        });
      },
      doc: null,
    });

    // 1. Failing null -> 5 rolls back to null
    await controller.update({ id: 10, title: "Station Eleven", rating: null }, 5);
    expect(itemRatings.get(10)).toBeNull();
    expect(controller.getState().overrides[10]).toBeNull();
    expect(controller.getState().pendingIds.size).toBe(0);

    // 2. Failing 4 -> null (clear) rolls back to 4
    await controller.update({ id: 11, title: "Piranesi", rating: 4 }, null);
    expect(itemRatings.get(11)).toBe(4);
    expect(controller.getState().overrides[11]).toBe(4);
    expect(rollbacks).toEqual([
      {
        id: 10,
        revertedRating: null,
        serverMutatedBeforeFailure: false,
        message: "Service unavailable",
      },
      {
        id: 11,
        revertedRating: 4,
        serverMutatedBeforeFailure: false,
        message: "Service unavailable",
      },
    ]);
  });

  it("rolls back to the newly committed rating when an initial PUT succeeds and a queued follow-up PUT fails", async () => {
    const firstPut = deferred<number | null>();
    const secondPut = deferred<number | null>();
    let callCount = 0;
    const rollbacks: Array<{ revertedRating: number | null; serverMutatedBeforeFailure: boolean }> =
      [];

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn(() => {
        callCount += 1;
        return callCount === 1 ? firstPut.promise : secondPut.promise;
      }),
      onRollbackError: ({ revertedRating, serverMutatedBeforeFailure }) => {
        rollbacks.push({ revertedRating, serverMutatedBeforeFailure });
      },
      doc: null,
    });

    const book = { id: 10, title: "Piranesi", rating: null };
    const p1 = controller.update(book, 2);
    const p2 = controller.update(book, 5);

    firstPut.resolve(2);
    await Promise.resolve();
    await Promise.resolve();

    secondPut.reject(new Error("Engine timeout"));
    await Promise.all([p1, p2]);

    // Server committed 2 before 5 failed, so UI rolls back to 2 (not stale null)
    expect(controller.getState().overrides[10]).toBe(2);
    expect(controller.getState().committed[10]).toBe(2);
    expect(rollbacks).toEqual([
      { revertedRating: 2, serverMutatedBeforeFailure: true },
    ]);
  });

  it("propagates promoted source and latest jobId across serialized edits and partial-commit rollbacks", async () => {
    const firstPut = deferred<{ rating: number | null; source?: string; job_id?: string | null }>();
    const secondPut = deferred<{ rating: number | null; source?: string; job_id?: string | null }>();
    const thirdPut = deferred<{ rating: number | null; source?: string; job_id?: string | null }>();
    let callCount = 0;
    const successes: Array<{
      id: number;
      title: string;
      rating: number | null;
      source?: string;
      jobId?: string | null;
    }> = [];
    const rollbacks: Array<{
      id: number;
      revertedRating: number | null;
      serverMutatedBeforeFailure: boolean;
      committedSource?: string;
      jobId?: string | null;
    }> = [];

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn(() => {
        callCount += 1;
        if (callCount === 1) return firstPut.promise;
        if (callCount === 2) return secondPut.promise;
        return thirdPut.promise;
      }),
      onCommittedSuccess: (res) => successes.push(res),
      onRollbackError: ({ id, revertedRating, serverMutatedBeforeFailure, committedSource, jobId }) => {
        rollbacks.push({ id, revertedRating, serverMutatedBeforeFailure, committedSource, jobId });
      },
      doc: null,
    });

    const starterBook = { id: 7, title: "Piranesi", rating: 4 };
    const u1 = controller.update(starterBook, 5);
    const u2 = controller.update(starterBook, 3);

    firstPut.resolve({ rating: 5, source: "manual_history", job_id: "job-score-1" });
    await Promise.resolve();
    await Promise.resolve();

    secondPut.resolve({ rating: 3, source: "manual_history", job_id: "job-score-2" });
    await Promise.all([u1, u2]);

    expect(successes).toEqual([
      {
        id: 7,
        title: "Piranesi",
        rating: 3,
        source: "manual_history",
        jobId: "job-score-2",
      },
    ]);

    // Partial commit followed by failure preserves committedSource and jobId from the committed step
    const firstRetry = deferred<{ rating: number | null; source?: string; job_id?: string | null }>();
    const secondRetry = deferred<{ rating: number | null; source?: string; job_id?: string | null }>();
    let retryCount = 0;
    const partialController = createReadingHistoryRatingController({
      saveRating: vi.fn(() => {
        retryCount += 1;
        return retryCount === 1 ? firstRetry.promise : secondRetry.promise;
      }),
      onRollbackError: ({ id, revertedRating, serverMutatedBeforeFailure, committedSource, jobId }) => {
        rollbacks.push({ id, revertedRating, serverMutatedBeforeFailure, committedSource, jobId });
      },
      doc: null,
    });

    const p1 = partialController.update({ id: 8, title: "Sea of Tranquility", rating: 5 }, 4);
    const p2 = partialController.update({ id: 8, title: "Sea of Tranquility", rating: 5 }, 1);
    firstRetry.resolve({ rating: 4, source: "manual_history", job_id: "job-score-9" });
    await Promise.resolve();
    await Promise.resolve();
    secondRetry.reject(new Error("Engine busy"));
    await Promise.all([p1, p2]);

    expect(rollbacks).toEqual([
      {
        id: 8,
        revertedRating: 4,
        serverMutatedBeforeFailure: true,
        committedSource: "manual_history",
        jobId: "job-score-9",
      },
    ]);
  });
});

describe("reading history rating focus handling", () => {
  function createFocusTarget(isConnected = true) {
    return {
      isConnected,
      focus: vi.fn<() => void>(),
    };
  }

  it("moves focus to the row's 1-star radio when Clear rating unmounts while keyboard-focused", async () => {
    const clearButton = createFocusTarget(true);
    const firstStar = createFocusTarget(true);
    const doc: FocusDocumentLike = {
      activeElement: clearButton,
      body: {},
      querySelector: (selector) =>
        selector === '[data-rating-star="history-10-1"]' ? firstStar : null,
    };

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(null),
      afterDomUpdate: async () => {
        // Simulate Svelte unmounting Clear rating button -> browser drops focus to body
        clearButton.isConnected = false;
        doc.activeElement = doc.body;
      },
      doc,
    });

    await controller.update(
      { id: 10, title: "Piranesi", rating: 4 },
      null,
      "history",
      clearButton,
      true,
    );

    expect(firstStar.focus).toHaveBeenCalledTimes(1);
  });

  it("falls back to the next visible row's active radio or rating filter when an active filter unmounts the edited card", () => {
    const body = {};
    const nextRowRadio = createFocusTarget(true);
    const filterSelect = createFocusTarget(true);

    const docWithNextRow: FocusDocumentLike = {
      activeElement: body,
      body,
      querySelector: (selector) => {
        if (selector === '[data-rating-group^="history-"] [role="radio"][tabindex="0"]') {
          return nextRowRadio;
        }
        if (selector === '[aria-label="Filter read books by rating"]') {
          return filterSelect;
        }
        return null;
      },
    };

    preserveRatingFocusAfterUpdate({
      doc: docWithNextRow,
      surface: "history",
      itemId: 10,
      hadFocus: true,
      clearedViaButton: false,
    });
    expect(nextRowRadio.focus).toHaveBeenCalledTimes(1);
    expect(filterSelect.focus).not.toHaveBeenCalled();

    const docEmptyList: FocusDocumentLike = {
      activeElement: body,
      body,
      querySelector: (selector) =>
        selector === '[aria-label="Filter read books by rating"]' ? filterSelect : null,
    };

    preserveRatingFocusAfterUpdate({
      doc: docEmptyList,
      surface: "history",
      itemId: 10,
      hadFocus: true,
      clearedViaButton: false,
    });
    expect(filterSelect.focus).toHaveBeenCalledTimes(1);
  });

  it("preserves focus in place on mounted radios and never steals focus when trigger lacked focus", () => {
    const starFour = createFocusTarget(true);
    const starOne = createFocusTarget(true);
    const otherFocusedElement = createFocusTarget(true);

    // Mounted radio retains focus
    preserveRatingFocusAfterUpdate({
      doc: {
        activeElement: starFour,
        body: {},
        querySelector: () => starOne,
      },
      surface: "recent",
      itemId: 10,
      hadFocus: true,
      clearedViaButton: false,
    });
    expect(starOne.focus).not.toHaveBeenCalled();

    // Unfocused pointer interaction does not hijack focus
    preserveRatingFocusAfterUpdate({
      doc: {
        activeElement: otherFocusedElement,
        body: {},
        querySelector: () => starOne,
      },
      surface: "recent",
      itemId: 10,
      hadFocus: false,
      clearedViaButton: true,
    });
    expect(starOne.focus).not.toHaveBeenCalled();
  });

  it("focuses Math.min(previousIndex, remainingCount - 1) on card unmount or sort demotion and #reading-history-rating-filter when empty", async () => {
    function buildSurfaceDoc(surface: "history" | "recent", initialIds: number[]) {
      const body = {};
      const filterSelect = createFocusTarget(true);
      const recentHistoryBtn = createFocusTarget(true);
      let mountedIds = [...initialIds];

      const groupsById = new Map(
        initialIds.map((id) => {
          const activeRadio = createFocusTarget(true);
          const firstStar = createFocusTarget(true);
          const clearBtn = createFocusTarget(true);
          return [
            id,
            {
              id,
              activeRadio,
              firstStar,
              clearBtn,
              groupNode: {
                getAttribute: (name: string) =>
                  name === "data-rating-group" ? `${surface}-${id}` : null,
                contains: (node: unknown) =>
                  node === activeRadio || node === firstStar || node === clearBtn,
                querySelector: (selector: string) => {
                  if (selector === '[role="radio"][tabindex="0"]') return activeRadio;
                  if (selector === '[data-rating-star$="-1"]') return firstStar;
                  return null;
                },
              },
            },
          ];
        }),
      );

      const doc: FocusDocumentLike = {
        activeElement: body,
        body,
        querySelectorAll: (selector) => {
          if (selector === `[data-rating-group^="${surface}-"]`) {
            return mountedIds.map((id) => groupsById.get(id)!.groupNode);
          }
          return [];
        },
        querySelector: (selector) => {
          if (selector === "#reading-history-rating-filter") return filterSelect;
          if (selector === "#recent-reads-view-history") return recentHistoryBtn;
          for (const id of mountedIds) {
            if (selector === `[data-rating-star="${surface}-${id}-1"]`) {
              return groupsById.get(id)!.firstStar;
            }
          }
          return null;
        },
      };

      return {
        doc,
        groupsById,
        filterSelect,
        recentHistoryBtn,
        setMountedIds(nextIds: number[]) {
          mountedIds = [...nextIds];
        },
      };
    }

    // 1. Middle card (index 1 of [10, 20, 30]) unmounts -> focuses card 30 shifting into index 1 (not card 10)
    const middleHarness = buildSurfaceDoc("history", [10, 20, 30]);
    const card20Clear = middleHarness.groupsById.get(20)!.clearBtn;
    middleHarness.doc.activeElement = card20Clear;

    const middleController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(null),
      afterDomUpdate: async () => {
        card20Clear.isConnected = false;
        middleHarness.setMountedIds([10, 30]);
        middleHarness.doc.activeElement = middleHarness.doc.body;
      },
      doc: middleHarness.doc,
    });

    await middleController.update(
      { id: 20, title: "Middle Book", rating: 4 },
      null,
      "history",
      card20Clear,
      true,
    );
    expect(middleHarness.groupsById.get(30)!.activeRadio.focus).toHaveBeenCalledTimes(1);
    expect(middleHarness.groupsById.get(10)!.activeRadio.focus).not.toHaveBeenCalled();

    // 2. Last card (index 2 of [10, 20, 30]) unmounts -> focuses Math.min(2, 2 - 1) = index 1 (card 20)
    const tailHarness = buildSurfaceDoc("history", [10, 20, 30]);
    const card30Radio = tailHarness.groupsById.get(30)!.activeRadio;
    tailHarness.doc.activeElement = card30Radio;

    const tailController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(5),
      afterDomUpdate: async () => {
        card30Radio.isConnected = false;
        tailHarness.setMountedIds([10, 20]);
        tailHarness.doc.activeElement = tailHarness.doc.body;
      },
      doc: tailHarness.doc,
    });

    await tailController.update(
      { id: 30, title: "Tail Book", rating: null },
      5,
      "history",
      card30Radio,
      false,
    );
    expect(tailHarness.groupsById.get(20)!.activeRadio.focus).toHaveBeenCalledTimes(1);
    expect(tailHarness.groupsById.get(10)!.activeRadio.focus).not.toHaveBeenCalled();

    // 3. Sort demotion (card 10 at index 0 demotes to index 2 in [20, 30, 10]) -> focuses card 20 at slot 0
    const sortHarness = buildSurfaceDoc("history", [10, 20, 30]);
    const card10Clear = sortHarness.groupsById.get(10)!.clearBtn;
    sortHarness.doc.activeElement = card10Clear;

    const sortController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(null),
      afterDomUpdate: async () => {
        card10Clear.isConnected = false;
        sortHarness.setMountedIds([20, 30, 10]);
        sortHarness.doc.activeElement = sortHarness.doc.body;
      },
      doc: sortHarness.doc,
    });

    await sortController.update(
      { id: 10, title: "Top Book", rating: 5 },
      null,
      "history",
      card10Clear,
      true,
    );
    expect(sortHarness.groupsById.get(20)!.activeRadio.focus).toHaveBeenCalledTimes(1);
    expect(sortHarness.groupsById.get(10)!.firstStar.focus).not.toHaveBeenCalled();

    // 4. Last visible card unmounts leaving zero cards -> focuses #reading-history-rating-filter (and #recent-reads-view-history on recent)
    const emptyHistoryHarness = buildSurfaceDoc("history", [10]);
    const lastHistoryRadio = emptyHistoryHarness.groupsById.get(10)!.activeRadio;
    emptyHistoryHarness.doc.activeElement = lastHistoryRadio;

    const emptyHistoryController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(4),
      afterDomUpdate: async () => {
        lastHistoryRadio.isConnected = false;
        emptyHistoryHarness.setMountedIds([]);
        emptyHistoryHarness.doc.activeElement = emptyHistoryHarness.doc.body;
      },
      doc: emptyHistoryHarness.doc,
    });

    await emptyHistoryController.update(
      { id: 10, title: "Only Unrated Book", rating: null },
      4,
      "history",
      lastHistoryRadio,
      false,
    );
    expect(emptyHistoryHarness.filterSelect.focus).toHaveBeenCalledTimes(1);

    const emptyRecentHarness = buildSurfaceDoc("recent", [10]);
    const lastRecentClear = emptyRecentHarness.groupsById.get(10)!.clearBtn;
    emptyRecentHarness.doc.activeElement = lastRecentClear;

    preserveRatingFocusAfterUpdate({
      doc: (() => {
        emptyRecentHarness.setMountedIds([]);
        emptyRecentHarness.doc.activeElement = emptyRecentHarness.doc.body;
        return emptyRecentHarness.doc;
      })(),
      surface: "recent",
      itemId: 10,
      hadFocus: true,
      clearedViaButton: true,
      previousIndex: 0,
    });
    expect(emptyRecentHarness.recentHistoryBtn.focus).toHaveBeenCalledTimes(1);
  });

  it("recovers focus on virtual-cursor clicks when [data-rating-group] contains activeElement without hijacking outside pointer clicks", async () => {
    const body = {};
    const externalInput = createFocusTarget(true);
    const card10Star1 = createFocusTarget(true);
    const card10Star4 = createFocusTarget(true);
    const card20ActiveRadio = createFocusTarget(true);
    const filterSelect = createFocusTarget(true);
    let mountedIds = [10, 20];

    const group10 = {
      getAttribute: (name: string) => (name === "data-rating-group" ? "history-10" : null),
      contains: (node: unknown) => node === card10Star1 || node === card10Star4,
      querySelector: (selector: string) =>
        selector === '[data-rating-star$="-1"]' ? card10Star1 : null,
    };
    const group20 = {
      getAttribute: (name: string) => (name === "data-rating-group" ? "history-20" : null),
      contains: (node: unknown) => node === card20ActiveRadio,
      querySelector: (selector: string) =>
        selector === '[role="radio"][tabindex="0"]' ? card20ActiveRadio : null,
    };

    const doc: FocusDocumentLike = {
      activeElement: card10Star1,
      body,
      querySelectorAll: (selector) => {
        if (selector !== '[data-rating-group^="history-"]') return [];
        return mountedIds.map((id) => (id === 10 ? group10 : group20));
      },
      querySelector: (selector) =>
        selector === "#reading-history-rating-filter" ? filterSelect : null,
    };

    // 1. Virtual-cursor click: star 1 has focus inside history-10 while star 4 is clicked, unmounting card 10
    const virtualClickController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(4),
      afterDomUpdate: async () => {
        card10Star1.isConnected = false;
        card10Star4.isConnected = false;
        mountedIds = [20];
        doc.activeElement = body;
      },
      doc,
    });

    await virtualClickController.update(
      { id: 10, title: "Unrated Book", rating: null },
      4,
      "history",
      card10Star4,
      false,
    );
    expect(card20ActiveRadio.focus).toHaveBeenCalledTimes(1);
    expect(filterSelect.focus).not.toHaveBeenCalled();

    // 2. Pointer click while focus is outside [data-rating-group] (external control or body) never moves focus
    card20ActiveRadio.focus.mockClear();
    const card20Star5 = createFocusTarget(true);
    doc.activeElement = externalInput;
    const pointerController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue(5),
      afterDomUpdate: async () => {
        mountedIds = [];
      },
      doc,
    });

    await pointerController.update(
      { id: 20, title: "Second Book", rating: null },
      5,
      "history",
      card20Star5,
      false,
    );
    expect(filterSelect.focus).not.toHaveBeenCalled();

    doc.activeElement = body;
    mountedIds = [20];
    await pointerController.update(
      { id: 20, title: "Second Book", rating: 5 },
      3,
      "history",
      card20Star5,
      false,
    );
    expect(filterSelect.focus).not.toHaveBeenCalled();
  });

  it("recovers focus when async save commits or rollbacks unmount the focused rating card or Clear button", async () => {
    function buildAsyncSurfaceHarness(surface: "history" | "recent", initialIds: number[]) {
      const body = {};
      const filterSelect = createFocusTarget(true);
      const recentHistoryBtn = createFocusTarget(true);
      let mountedIds = [...initialIds];

      const groups = new Map(
        initialIds.map((id) => {
          const activeRadio = createFocusTarget(true);
          const firstStar = createFocusTarget(true);
          const clearBtn = createFocusTarget(true);
          return [
            id,
            {
              activeRadio,
              firstStar,
              clearBtn,
              groupNode: {
                getAttribute: (name: string) =>
                  name === "data-rating-group" ? `${surface}-${id}` : null,
                contains: (node: unknown) =>
                  node === activeRadio || node === firstStar || node === clearBtn,
                querySelector: (selector: string) => {
                  if (selector === '[role="radio"][tabindex="0"]') return activeRadio;
                  if (selector === '[data-rating-star$="-1"]') return firstStar;
                  return null;
                },
              },
            },
          ];
        }),
      );

      const doc: FocusDocumentLike = {
        activeElement: body,
        body,
        querySelectorAll: (selector) =>
          selector === `[data-rating-group^="${surface}-"]`
            ? mountedIds.map((id) => groups.get(id)!.groupNode)
            : [],
        querySelector: (selector) => {
          if (selector === "#reading-history-rating-filter") return filterSelect;
          if (selector === "#recent-reads-view-history") return recentHistoryBtn;
          for (const id of mountedIds) {
            if (selector === `[data-rating-star="${surface}-${id}-1"]`) {
              return groups.get(id)!.firstStar;
            }
          }
          return null;
        },
      };

      return {
        doc,
        groups,
        filterSelect,
        recentHistoryBtn,
        setMountedIds(ids: number[]) {
          mountedIds = [...ids];
        },
      };
    }

    // 1. Failed save rollback unmounts the only visible "Rated" card -> focuses #reading-history-rating-filter
    const saveGate = deferred<number | null>();
    const rollbackEmptyHarness = buildAsyncSurfaceHarness("history", [10]);
    const star4 = rollbackEmptyHarness.groups.get(10)!.activeRadio;
    rollbackEmptyHarness.doc.activeElement = star4;
    let rolledBack = false;

    const rollbackEmptyController = createReadingHistoryRatingController({
      saveRating: () => saveGate.promise,
      onRollbackError: () => {
        rolledBack = true;
      },
      afterDomUpdate: async () => {
        if (rolledBack) {
          star4.isConnected = false;
          rollbackEmptyHarness.setMountedIds([]);
          rollbackEmptyHarness.doc.activeElement = rollbackEmptyHarness.doc.body;
        }
      },
      doc: rollbackEmptyHarness.doc,
    });

    const pendingSave = rollbackEmptyController.update(
      { id: 10, title: "Piranesi", rating: null },
      4,
      "history",
      star4,
      false,
    );
    saveGate.reject(new Error("Save failed"));
    await pendingSave;
    expect(rollbackEmptyHarness.filterSelect.focus).toHaveBeenCalledTimes(1);

    // 2. Failed save rollback unmounts middle card -> focuses remaining card at same slot (and recent surface focuses #recent-reads-view-history when empty)
    const middleRollbackHarness = buildAsyncSurfaceHarness("history", [10, 20, 30]);
    const card20Radio = middleRollbackHarness.groups.get(20)!.activeRadio;
    middleRollbackHarness.doc.activeElement = card20Radio;
    let middleRolledBack = false;

    const middleRollbackController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockRejectedValue(new Error("Timeout")),
      onRollbackError: () => {
        middleRolledBack = true;
      },
      afterDomUpdate: async () => {
        if (middleRolledBack) {
          card20Radio.isConnected = false;
          middleRollbackHarness.setMountedIds([10, 30]);
          middleRollbackHarness.doc.activeElement = middleRollbackHarness.doc.body;
        }
      },
      doc: middleRollbackHarness.doc,
    });

    await middleRollbackController.update(
      { id: 20, title: "Middle", rating: null },
      5,
      "history",
      card20Radio,
      false,
    );
    expect(middleRollbackHarness.groups.get(30)!.activeRadio.focus).toHaveBeenCalledTimes(1);

    const recentRollbackHarness = buildAsyncSurfaceHarness("recent", [10]);
    const recentRadio = recentRollbackHarness.groups.get(10)!.activeRadio;
    recentRollbackHarness.doc.activeElement = recentRadio;
    let recentRolledBack = false;

    const recentRollbackController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockRejectedValue(new Error("Timeout")),
      onRollbackError: () => {
        recentRolledBack = true;
      },
      afterDomUpdate: async () => {
        if (recentRolledBack) {
          recentRadio.isConnected = false;
          recentRollbackHarness.setMountedIds([]);
          recentRollbackHarness.doc.activeElement = recentRollbackHarness.doc.body;
        }
      },
      doc: recentRollbackHarness.doc,
    });

    await recentRollbackController.update(
      { id: 10, title: "Recent Read", rating: null },
      5,
      "recent",
      recentRadio,
      false,
    );
    expect(recentRollbackHarness.recentHistoryBtn.focus).toHaveBeenCalledTimes(1);

    // 3. Async commit source promotion unmounts card from source-filtered slice -> focuses #reading-history-rating-filter
    const commitHarness = buildAsyncSurfaceHarness("history", [10]);
    const commitRadio = commitHarness.groups.get(10)!.activeRadio;
    commitHarness.doc.activeElement = commitRadio;
    let committedSource = "";

    const commitController = createReadingHistoryRatingController({
      saveRating: vi.fn().mockResolvedValue({ rating: 5, source: "manual" }),
      onCommittedSuccess: ({ source }) => {
        committedSource = source ?? "";
      },
      afterDomUpdate: async () => {
        if (committedSource === "manual") {
          commitRadio.isConnected = false;
          commitHarness.setMountedIds([]);
          commitHarness.doc.activeElement = commitHarness.doc.body;
        }
      },
      doc: commitHarness.doc,
    });

    await commitController.update(
      { id: 10, title: "Imported Read", rating: 4 },
      5,
      "history",
      commitRadio,
      false,
    );
    expect(commitHarness.filterSelect.focus).toHaveBeenCalledTimes(1);
  });
});

describe("reading history controller & cache unchanged notifications", () => {
  it("skips state emissions in rating controller reconcileServerHistory when no entries are removed", async () => {
    const firstPut = deferred<number | null>();
    const secondPut = deferred<number | null>();
    let call = 0;
    const onStateChange = vi.fn();

    const controller = createReadingHistoryRatingController({
      saveRating: vi.fn(() => {
        call += 1;
        return call === 1 ? firstPut.promise : secondPut.promise;
      }),
      onStateChange,
      doc: null,
    });

    const initialState = controller.getState();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
    expect(controller.getState().overrides).toBe(initialState.overrides);
    expect(controller.getState().committed).toBe(initialState.committed);

    const p1 = controller.update({ id: 10, title: "Book 10", rating: 3 }, 5);
    const p2 = controller.update({ id: 20, title: "Book 20", rating: 2 }, 4);

    onStateChange.mockClear();
    const pendingState = controller.getState();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
    expect(controller.getState().overrides).toBe(pendingState.overrides);

    firstPut.resolve(5);
    await p1;
    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).toHaveBeenCalledTimes(1);
    expect(controller.getState().overrides).toEqual({ 20: 4 });
    expect(controller.getState().committed).toEqual({ 20: 2 });

    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();

    secondPut.resolve(4);
    await p2;
    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).toHaveBeenCalledTimes(1);
    expect(controller.getState().overrides).toEqual({});
    expect(controller.getState().committed).toEqual({});

    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
  });

  it("skips cache clones and subscriber notifications for empty or unchanged reading-history cache updates", () => {
    const cacheKey = {};
    const listener = vi.fn();
    const unsubscribe = subscribeCachedReadingHistoryItems(cacheKey, listener);
    expect(listener).toHaveBeenCalledTimes(1);
    listener.mockClear();

    // Empty cache emits nothing.
    markCachedReadingHistoryRating(cacheKey, 10, 5);
    markCachedReadingHistorySource(cacheKey, 10, "manual");
    markCachedReadingHistoryDate(cacheKey, 10, { read_at: "2026-10-01", source: "manual" });
    expect(listener).not.toHaveBeenCalled();

    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    const initialItems = [
      {
        id: 10,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4 as number | null,
        read_at: "2026-08-01" as string | null,
        source: "goodreads_csv",
        created_at: "2026-08-01 00:00:00",
        page_count: null,
        genres: [],
        rank_score: null,
        algorithm_score: null,
        algorithm_explanation: [],
        metadata_confidence: null,
      },
    ];
    entry.items = initialItems;

    // Absent IDs and identical values emit nothing and keep the items array reference.
    markCachedReadingHistoryRating(cacheKey, 999, 5);
    markCachedReadingHistoryRating(cacheKey, 10, 4);
    markCachedReadingHistorySource(cacheKey, 999, "manual");
    markCachedReadingHistorySource(cacheKey, 10, "goodreads_csv");
    markCachedReadingHistoryDate(cacheKey, 999, { read_at: "2026-09-01" });
    markCachedReadingHistoryDate(cacheKey, 10, { read_at: "2026-08-01" });
    markCachedReadingHistoryDate(cacheKey, 10, {
      read_at: "2026-08-01",
      source: "goodreads_csv",
    });
    expect(listener).not.toHaveBeenCalled();
    expect(entry.items).toBe(initialItems);

    // Real updates propagate and notify once per change.
    markCachedReadingHistoryRating(cacheKey, 10, 5);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(entry.items[0].rating).toBe(5);

    markCachedReadingHistorySource(cacheKey, 10, "manual");
    expect(listener).toHaveBeenCalledTimes(2);
    expect(entry.items[0].source).toBe("manual");

    markCachedReadingHistoryDate(cacheKey, 10, {
      read_at: "2026-09-15",
      source: "manual_history",
    });
    expect(listener).toHaveBeenCalledTimes(3);
    expect(entry.items[0]).toMatchObject({
      read_at: "2026-09-15",
      source: "manual_history",
    });

    // Repeating the newly applied values emits nothing.
    markCachedReadingHistoryRating(cacheKey, 10, 5);
    markCachedReadingHistorySource(cacheKey, 10, "manual_history");
    markCachedReadingHistoryDate(cacheKey, 10, {
      read_at: "2026-09-15",
      source: "manual_history",
    });
    expect(listener).toHaveBeenCalledTimes(3);

    // Review patches skip unchanged/absent values and isolate distinct cache keys.
    const otherCacheKey = {};
    const otherEntry = getOrCreateReadingHistoryCacheEntry(otherCacheKey);
    const otherInitialItems = [
      {
        ...entry.items[0],
        review: "Other profile review",
      },
    ];
    otherEntry.items = otherInitialItems;
    const otherListener = vi.fn();
    const unsubscribeOther = subscribeCachedReadingHistoryItems(otherCacheKey, otherListener);
    otherListener.mockClear();

    markCachedReadingHistoryReview(cacheKey, 999, { review: "Ignored" });
    markCachedReadingHistoryReview(cacheKey, 10, { review: "" });
    expect(listener).toHaveBeenCalledTimes(3);

    markCachedReadingHistoryReview(cacheKey, 10, {
      review: "A haunting, atmospheric novel.",
      source: "manual",
    });
    expect(listener).toHaveBeenCalledTimes(4);
    expect(entry.items[0]).toMatchObject({
      review: "A haunting, atmospheric novel.",
      source: "manual",
    });
    expect(otherListener).not.toHaveBeenCalled();
    expect(otherEntry.items).toBe(otherInitialItems);
    expect(otherEntry.items[0].review).toBe("Other profile review");

    // Repeating the same review + source emits nothing.
    markCachedReadingHistoryReview(cacheKey, 10, {
      review: "A haunting, atmospheric novel.",
      source: "manual",
    });
    expect(listener).toHaveBeenCalledTimes(4);

    unsubscribeOther();
    unsubscribe();
  });
});
