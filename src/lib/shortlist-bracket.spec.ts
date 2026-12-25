import { describe, expect, it } from "vitest";
import {
  MAX_BRACKET_BOOKS,
  MIN_BRACKET_BOOKS,
  canBracketBookCount,
  createBracketState,
  generateSeedOrder,
  getBracketProgress,
  getBracketSizeOptions,
  getCurrentMatch,
  getDefaultBracketSize,
  pickMatchWinner,
  selectBracketBooks,
  undoLastPick,
} from "./shortlist-bracket.js";

function makeBooks(count: number) {
  return Array.from({ length: count }, (_, idx) => ({
    id: idx + 1,
    title: `Book ${idx + 1}`,
  }));
}

describe("shortlist-bracket helpers", () => {
  it("validates allowed bracket counts from 2 to 16", () => {
    expect(canBracketBookCount(0)).toBe(false);
    expect(canBracketBookCount(1)).toBe(false);
    expect(canBracketBookCount(MIN_BRACKET_BOOKS)).toBe(true);
    expect(canBracketBookCount(5)).toBe(true);
    expect(canBracketBookCount(MAX_BRACKET_BOOKS)).toBe(true);
    expect(canBracketBookCount(17)).toBe(false);
    expect(canBracketBookCount(4.5)).toBe(false);
  });

  it("computes available size options and sensible defaults", () => {
    expect(getBracketSizeOptions(1)).toEqual([]);
    expect(getBracketSizeOptions(3)).toEqual([3]);
    expect(getBracketSizeOptions(4)).toEqual([4]);
    expect(getBracketSizeOptions(6)).toEqual([4, 6]);
    expect(getBracketSizeOptions(8)).toEqual([4, 8]);
    expect(getBracketSizeOptions(12)).toEqual([4, 8, 12]);
    expect(getBracketSizeOptions(20)).toEqual([4, 8, 16]);

    expect(getDefaultBracketSize(3)).toBe(3);
    expect(getDefaultBracketSize(4)).toBe(4);
    expect(getDefaultBracketSize(7)).toBe(4);
    expect(getDefaultBracketSize(8)).toBe(8);
    expect(getDefaultBracketSize(20)).toBe(8);
  });

  it("generates standard tournament seed orders", () => {
    expect(generateSeedOrder(2)).toEqual([1, 2]);
    expect(generateSeedOrder(4)).toEqual([1, 4, 2, 3]);
    expect(generateSeedOrder(8)).toEqual([1, 8, 4, 5, 2, 7, 3, 6]);
    expect(generateSeedOrder(16)).toEqual([
      1, 16, 8, 9, 4, 13, 5, 12, 2, 15, 7, 10, 3, 14, 6, 11,
    ]);
  });

  it("supports shortlist_order and random seeding with deduplication", () => {
    const books = [
      { id: 10, title: "A" },
      { id: 20, title: "B" },
      { id: 10, title: "A dup" },
      { id: 30, title: "C" },
      { id: 40, title: "D" },
      { id: 50, title: "E" },
    ];
    expect(
      selectBracketBooks(books, { size: 4, seedMode: "shortlist_order" }).map(
        (b) => b.id,
      ),
    ).toEqual([10, 20, 30, 40]);

    // Deterministic RNG stub that always returns 0
    const randomDraw = selectBracketBooks(books, {
      size: 4,
      seedMode: "random",
      getRandomUint32: () => 0,
    });
    expect(randomDraw).toHaveLength(4);
    expect(new Set(randomDraw.map((b) => b.id)).size).toBe(4);
    expect(randomDraw.map((b) => b.id)).not.toEqual([10, 20, 30, 40]);
  });
});

describe("shortlist-bracket progression and deterministic byes", () => {
  it("resolves every participant count from 2 to 16 in exactly N - 1 playable matchups", () => {
    for (let count = MIN_BRACKET_BOOKS; count <= MAX_BRACKET_BOOKS; count += 1) {
      let state = createBracketState(makeBooks(count), {
        seedMode: "shortlist_order",
      });
      expect(state.seededBookIds).toHaveLength(count);
      expect(state.championBookId).toBeNull();

      let picks = 0;
      while (state.championBookId === null) {
        const match = getCurrentMatch(state);
        expect(match).not.toBeNull();
        expect(match!.isBye).toBe(false);
        expect(match!.leftBookId).not.toBeNull();
        expect(match!.rightBookId).not.toBeNull();

        // Always pick the right-hand contender to verify non-top seeds can win.
        state = pickMatchWinner(state, match!.id, match!.rightBookId!);
        picks += 1;
        expect(picks).toBeLessThanOrEqual(count);
      }

      expect(picks).toBe(count - 1);
      expect(state.pickHistory).toHaveLength(count - 1);
      expect(getCurrentMatch(state)).toBeNull();
      expect(getBracketProgress(state)).toBeNull();
    }
  });

  it("assigns first-round byes to the highest seeds for non-power-of-two counts", () => {
    // 5 books -> bracketSize 8 -> seeds 1, 2, 3 get first-round byes; 4 vs 5 plays round 0.
    const state5 = createBracketState(makeBooks(5));
    expect(state5.bracketSize).toBe(8);
    const round0 = state5.rounds[0].matches;
    expect(round0[0]).toMatchObject({
      leftBookId: 1,
      rightBookId: null,
      isBye: true,
      winnerBookId: 1,
    });
    expect(round0[1]).toMatchObject({
      leftBookId: 4,
      rightBookId: 5,
      isBye: false,
      winnerBookId: null,
    });
    expect(round0[2]).toMatchObject({
      leftBookId: 2,
      rightBookId: null,
      isBye: true,
      winnerBookId: 2,
    });
    expect(round0[3]).toMatchObject({
      leftBookId: 3,
      rightBookId: null,
      isBye: true,
      winnerBookId: 3,
    });

    // Bye winners are already populated in Semifinals (round 1).
    expect(state5.rounds[1].matches[0].leftBookId).toBe(1);
    expect(state5.rounds[1].matches[0].rightBookId).toBeNull();
    expect(state5.rounds[1].matches[1].leftBookId).toBe(2);
    expect(state5.rounds[1].matches[1].rightBookId).toBe(3);

    // First playable match is 4 vs 5.
    const first = getCurrentMatch(state5);
    expect(first?.id).toBe("r0-m1");
    expect(getBracketProgress(state5)?.label).toBe("Quarterfinal");

    // 6 books -> seeds 1 and 2 get byes; 4 vs 5 and 3 vs 6 play round 0.
    const state6 = createBracketState(makeBooks(6));
    const r0Byes = state6.rounds[0].matches
      .filter((m) => m.isBye)
      .map((m) => m.winnerBookId);
    expect(r0Byes).toEqual([1, 2]);
    expect(getBracketProgress(state6)?.label).toBe("Quarterfinal 1 of 2");
  });

  it("formats round progress labels accurately for an 8-book bracket", () => {
    let state = createBracketState(makeBooks(8));
    expect(getBracketProgress(state)?.label).toBe("Quarterfinal 1 of 4");

    const m1 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, m1.id, m1.leftBookId!);
    expect(getBracketProgress(state)?.label).toBe("Quarterfinal 2 of 4");

    const m2 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, m2.id, m2.leftBookId!);
    const m3 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, m3.id, m3.leftBookId!);
    const m4 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, m4.id, m4.leftBookId!);

    expect(getBracketProgress(state)?.label).toBe("Semifinal 1 of 2");
    const sf1 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, sf1.id, sf1.leftBookId!);
    expect(getBracketProgress(state)?.label).toBe("Semifinal 2 of 2");
    const sf2 = getCurrentMatch(state)!;
    state = pickMatchWinner(state, sf2.id, sf2.leftBookId!);
    expect(getBracketProgress(state)?.label).toBe("Final");
  });

  it("undoes picks cleanly across rounds and from the champion screen without stale winners", () => {
    let state = createBracketState(makeBooks(4));
    const sf1 = getCurrentMatch(state)!; // 1 vs 4
    state = pickMatchWinner(state, sf1.id, 1);
    const sf2 = getCurrentMatch(state)!; // 2 vs 3
    state = pickMatchWinner(state, sf2.id, 3);
    const finalMatch = getCurrentMatch(state)!; // 1 vs 3
    expect(finalMatch.leftBookId).toBe(1);
    expect(finalMatch.rightBookId).toBe(3);

    state = pickMatchWinner(state, finalMatch.id, 3);
    expect(state.championBookId).toBe(3);

    // Undo from champion screen returns to Final with both finalists intact.
    state = undoLastPick(state);
    expect(state.championBookId).toBeNull();
    expect(getCurrentMatch(state)?.id).toBe(finalMatch.id);
    expect(getCurrentMatch(state)?.leftBookId).toBe(1);
    expect(getCurrentMatch(state)?.rightBookId).toBe(3);

    // Undo again returns to Semifinal 2 and clears right slot of Final.
    state = undoLastPick(state);
    expect(getCurrentMatch(state)?.id).toBe(sf2.id);
    expect(state.rounds[1].matches[0].leftBookId).toBe(1);
    expect(state.rounds[1].matches[0].rightBookId).toBeNull();
    expect(state.rounds[1].matches[0].winnerBookId).toBeNull();

    // Pick alternative winner (2) and verify Final reflects 1 vs 2.
    state = pickMatchWinner(state, sf2.id, 2);
    expect(getCurrentMatch(state)).toMatchObject({
      id: finalMatch.id,
      leftBookId: 1,
      rightBookId: 2,
    });

    // Undo all the way back to empty history is a safe no-op thereafter.
    state = undoLastPick(state);
    state = undoLastPick(state);
    expect(state.pickHistory).toEqual([]);
    expect(undoLastPick(state)).toBe(state);
  });

  it("clears downstream winners if an earlier match is overwritten directly", () => {
    let state = createBracketState(makeBooks(4));
    state = pickMatchWinner(state, "r0-m0", 1);
    state = pickMatchWinner(state, "r0-m1", 2);
    state = pickMatchWinner(state, "r1-m0", 1);
    expect(state.championBookId).toBe(1);

    // Overwriting r0-m0 to 4 must clear r1-m0 winner and championBookId.
    state = pickMatchWinner(state, "r0-m0", 4);
    expect(state.championBookId).toBeNull();
    expect(state.rounds[1].matches[0].leftBookId).toBe(4);
    expect(state.rounds[1].matches[0].rightBookId).toBe(2);
    expect(state.rounds[1].matches[0].winnerBookId).toBeNull();
    expect(state.pickHistory).not.toContain("r1-m0");
  });

  it("rejects invalid match picks and fewer than 2 unique books", () => {
    expect(() => createBracketState(makeBooks(1))).toThrow();
    const state = createBracketState(makeBooks(3));
    // Trying to pick a bye match or non-contender returns state unchanged.
    expect(pickMatchWinner(state, "r0-m0", 1)).toBe(state);
    expect(pickMatchWinner(state, "r0-m1", 999)).toBe(state);
    expect(pickMatchWinner(state, "missing", 2)).toBe(state);
  });
});
