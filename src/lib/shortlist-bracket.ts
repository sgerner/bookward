export const MIN_BRACKET_BOOKS = 2;
export const MAX_BRACKET_BOOKS = 16;
export const BRACKET_SIZE_PRESETS = [4, 8, 16] as const;

export type BracketSize = 2 | 4 | 8 | 16;
export type BracketSeedMode = "shortlist_order" | "random";

export type BracketMatch = {
  id: string;
  roundIndex: number;
  matchIndex: number;
  leftBookId: number | null;
  rightBookId: number | null;
  winnerBookId: number | null;
  isBye: boolean;
  sourceLeftMatchId: string | null;
  sourceRightMatchId: string | null;
};

export type BracketRound = {
  roundIndex: number;
  name: string;
  singularName: string;
  matches: BracketMatch[];
};

export type BracketProgress = {
  roundIndex: number;
  totalRounds: number;
  roundName: string;
  roundSingularName: string;
  matchNumberInRound: number;
  playableMatchesInRound: number;
  completedMatches: number;
  totalPlayableMatches: number;
  label: string;
};

export type BracketState = {
  bracketSize: BracketSize;
  seedMode: BracketSeedMode;
  seededBookIds: number[];
  seedByBookId: Record<number, number>;
  rounds: BracketRound[];
  pickHistory: string[];
  championBookId: number | null;
};

export function canBracketBookCount(count: number): boolean {
  return (
    Number.isInteger(count) &&
    count >= MIN_BRACKET_BOOKS &&
    count <= MAX_BRACKET_BOOKS
  );
}

/**
 * Returns the selectable bracket sizes for a shortlist of `totalCount` books:
 * standard presets (4, 8, 16) that fit within `totalCount`, plus `totalCount`
 * itself when `2 <= totalCount <= 16` and it is not already a preset.
 */
export function getBracketSizeOptions(totalCount: number): number[] {
  if (!Number.isInteger(totalCount) || totalCount < MIN_BRACKET_BOOKS) {
    return [];
  }
  const options: number[] = [];
  for (const preset of BRACKET_SIZE_PRESETS) {
    if (preset <= totalCount) {
      options.push(preset);
    }
  }
  const cappedAll = Math.min(totalCount, MAX_BRACKET_BOOKS);
  if (!options.includes(cappedAll)) {
    options.push(cappedAll);
  }
  return options.sort((a, b) => a - b);
}

/**
 * Picks a sensible default bracket size for a shortlist of `totalCount` books:
 * prefers 8 when at least 8 books are available, 4 when 4–7 are available,
 * and `totalCount` when 2–3 are available.
 */
export function getDefaultBracketSize(totalCount: number): number {
  if (!Number.isInteger(totalCount) || totalCount < MIN_BRACKET_BOOKS) {
    return MIN_BRACKET_BOOKS;
  }
  if (totalCount >= 8) return 8;
  if (totalCount >= 4) return 4;
  return totalCount;
}

export function nextPowerOfTwoBracketSize(count: number): BracketSize {
  if (count <= 2) return 2;
  if (count <= 4) return 4;
  if (count <= 8) return 8;
  return 16;
}

/**
 * Generates standard single-elimination tournament seed pairings so that:
 * - Seed 1 and Seed 2 can only meet in the Final.
 * - For non-power-of-two participant counts `N`, all empty slots (`seed > N`)
 *   are paired against the highest seeds (`1 .. bracketSize - N`), giving top
 *   seeds deterministic first-round byes.
 */
export function generateSeedOrder(bracketSize: BracketSize): number[] {
  let order = [1, 2];
  while (order.length < bracketSize) {
    const nextSize = order.length * 2;
    const expanded: number[] = [];
    for (const seed of order) {
      expanded.push(seed, nextSize + 1 - seed);
    }
    order = expanded;
  }
  return order;
}

function defaultRandomUint32(): number {
  const buffer = new Uint32Array(1);
  globalThis.crypto.getRandomValues(buffer);
  return buffer[0];
}

function randomIndex(length: number, getRandomUint32: () => number): number {
  if (length <= 1) return 0;
  const range = 0x1_0000_0000;
  const limit = Math.floor(range / length) * length;
  for (let attempt = 0; attempt < 32; attempt += 1) {
    const sample = getRandomUint32() >>> 0;
    if (sample < limit) {
      return sample % length;
    }
  }
  return (getRandomUint32() >>> 0) % length;
}

function shuffleItems<T>(
  items: readonly T[],
  getRandomUint32: () => number,
): T[] {
  const copy = items.slice();
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = randomIndex(i + 1, getRandomUint32);
    const temp = copy[i];
    copy[i] = copy[j];
    copy[j] = temp;
  }
  return copy;
}

/**
 * Deduplicates books by `id`, applies the chosen seeding mode, and trims to
 * the requested bracket participant count (clamped to 2..16).
 */
export function selectBracketBooks<T extends { id: number }>(
  books: readonly T[],
  options: {
    size?: number;
    seedMode?: BracketSeedMode;
    getRandomUint32?: () => number;
  } = {},
): T[] {
  const unique: T[] = [];
  const seen = new Set<number>();
  for (const book of books) {
    if (seen.has(book.id)) continue;
    seen.add(book.id);
    unique.push(book);
  }
  if (unique.length < MIN_BRACKET_BOOKS) {
    return [];
  }
  const maxAllowed = Math.min(unique.length, MAX_BRACKET_BOOKS);
  const requestedSize =
    typeof options.size === "number" && Number.isInteger(options.size)
      ? Math.max(MIN_BRACKET_BOOKS, Math.min(options.size, maxAllowed))
      : maxAllowed;

  const seedMode = options.seedMode ?? "shortlist_order";
  if (seedMode === "random") {
    const rng = options.getRandomUint32 ?? defaultRandomUint32;
    return shuffleItems(unique, rng).slice(0, requestedSize);
  }
  return unique.slice(0, requestedSize);
}

function getRoundLabels(matchesInRound: number): {
  name: string;
  singularName: string;
} {
  if (matchesInRound === 1) {
    return { name: "Final", singularName: "Final" };
  }
  if (matchesInRound === 2) {
    return { name: "Semifinals", singularName: "Semifinal" };
  }
  if (matchesInRound === 4) {
    return { name: "Quarterfinals", singularName: "Quarterfinal" };
  }
  return { name: "Round of 16", singularName: "Round of 16" };
}

function makeMatchId(roundIndex: number, matchIndex: number): string {
  return `r${roundIndex}-m${matchIndex}`;
}

function cloneRounds(rounds: readonly BracketRound[]): BracketRound[] {
  return rounds.map((round) => ({
    ...round,
    matches: round.matches.map((match) => ({ ...match })),
  }));
}

function setParentSlot(
  rounds: BracketRound[],
  roundIndex: number,
  matchIndex: number,
  bookId: number | null,
): void {
  const nextRound = rounds[roundIndex + 1];
  if (!nextRound) return;
  const parentMatchIndex = Math.floor(matchIndex / 2);
  const parentMatch = nextRound.matches[parentMatchIndex];
  if (!parentMatch) return;
  if (matchIndex % 2 === 0) {
    parentMatch.leftBookId = bookId;
  } else {
    parentMatch.rightBookId = bookId;
  }
}

function clearDownstreamFromMatch(
  rounds: BracketRound[],
  roundIndex: number,
  matchIndex: number,
  removedMatchIds: Set<string>,
): void {
  const nextRound = rounds[roundIndex + 1];
  if (!nextRound) return;
  const parentMatchIndex = Math.floor(matchIndex / 2);
  const parentMatch = nextRound.matches[parentMatchIndex];
  if (!parentMatch) return;

  if (matchIndex % 2 === 0) {
    parentMatch.leftBookId = null;
  } else {
    parentMatch.rightBookId = null;
  }

  if (parentMatch.winnerBookId !== null) {
    parentMatch.winnerBookId = null;
    removedMatchIds.add(parentMatch.id);
    clearDownstreamFromMatch(
      rounds,
      roundIndex + 1,
      parentMatchIndex,
      removedMatchIds,
    );
  }
}

export function createBracketState<T extends { id: number }>(
  books: readonly T[],
  options: {
    size?: number;
    seedMode?: BracketSeedMode;
    getRandomUint32?: () => number;
  } = {},
): BracketState {
  const seedMode = options.seedMode ?? "shortlist_order";
  const selected = selectBracketBooks(books, options);
  if (selected.length < MIN_BRACKET_BOOKS) {
    throw new Error(
      `At least ${MIN_BRACKET_BOOKS} unique books are required to create a bracket.`,
    );
  }

  const seededBookIds = selected.map((book) => book.id);
  const seedByBookId: Record<number, number> = {};
  seededBookIds.forEach((bookId, idx) => {
    seedByBookId[bookId] = idx + 1;
  });

  const bracketSize = nextPowerOfTwoBracketSize(seededBookIds.length);
  const totalRounds = Math.log2(bracketSize);
  const seedOrder = generateSeedOrder(bracketSize);

  const rounds: BracketRound[] = [];
  for (let roundIndex = 0; roundIndex < totalRounds; roundIndex += 1) {
    const matchesInRound = bracketSize / 2 ** (roundIndex + 1);
    const { name, singularName } = getRoundLabels(matchesInRound);
    const matches: BracketMatch[] = [];

    for (let matchIndex = 0; matchIndex < matchesInRound; matchIndex += 1) {
      if (roundIndex === 0) {
        const leftSeed = seedOrder[matchIndex * 2];
        const rightSeed = seedOrder[matchIndex * 2 + 1];
        const leftBookId =
          leftSeed <= seededBookIds.length ? seededBookIds[leftSeed - 1] : null;
        const rightBookId =
          rightSeed <= seededBookIds.length
            ? seededBookIds[rightSeed - 1]
            : null;
        const isBye =
          (leftBookId !== null && rightBookId === null) ||
          (leftBookId === null && rightBookId !== null);
        const winnerBookId = isBye ? (leftBookId ?? rightBookId) : null;
        matches.push({
          id: makeMatchId(roundIndex, matchIndex),
          roundIndex,
          matchIndex,
          leftBookId,
          rightBookId,
          winnerBookId,
          isBye,
          sourceLeftMatchId: null,
          sourceRightMatchId: null,
        });
      } else {
        matches.push({
          id: makeMatchId(roundIndex, matchIndex),
          roundIndex,
          matchIndex,
          leftBookId: null,
          rightBookId: null,
          winnerBookId: null,
          isBye: false,
          sourceLeftMatchId: makeMatchId(roundIndex - 1, matchIndex * 2),
          sourceRightMatchId: makeMatchId(roundIndex - 1, matchIndex * 2 + 1),
        });
      }
    }

    rounds.push({
      roundIndex,
      name,
      singularName,
      matches,
    });
  }

  // Propagate deterministic first-round bye winners into round 2.
  if (rounds.length > 1) {
    for (const match of rounds[0].matches) {
      if (match.isBye && match.winnerBookId !== null) {
        setParentSlot(rounds, 0, match.matchIndex, match.winnerBookId);
      }
    }
  }

  return {
    bracketSize,
    seedMode,
    seededBookIds,
    seedByBookId,
    rounds,
    pickHistory: [],
    championBookId: null,
  };
}

export function getCurrentMatch(state: BracketState): BracketMatch | null {
  if (state.championBookId !== null) return null;
  for (const round of state.rounds) {
    for (const match of round.matches) {
      if (
        !match.isBye &&
        match.winnerBookId === null &&
        match.leftBookId !== null &&
        match.rightBookId !== null
      ) {
        return match;
      }
    }
  }
  return null;
}

export function getBracketProgress(
  state: BracketState,
): BracketProgress | null {
  const current = getCurrentMatch(state);
  if (!current) return null;

  const round = state.rounds[current.roundIndex];
  const playableInRound = round.matches.filter((match) => !match.isBye);
  const matchNumberInRound =
    playableInRound.findIndex((match) => match.id === current.id) + 1;

  const totalPlayableMatches = state.seededBookIds.length - 1;
  const completedMatches = state.pickHistory.length;

  const label =
    playableInRound.length <= 1
      ? round.singularName
      : `${round.singularName} ${matchNumberInRound} of ${playableInRound.length}`;

  return {
    roundIndex: current.roundIndex,
    totalRounds: state.rounds.length,
    roundName: round.name,
    roundSingularName: round.singularName,
    matchNumberInRound,
    playableMatchesInRound: playableInRound.length,
    completedMatches,
    totalPlayableMatches,
    label,
  };
}

export function pickMatchWinner(
  state: BracketState,
  matchId: string,
  winnerBookId: number,
): BracketState {
  const nextRounds = cloneRounds(state.rounds);
  let targetMatch: BracketMatch | null = null;
  for (const round of nextRounds) {
    const found = round.matches.find((match) => match.id === matchId);
    if (found) {
      targetMatch = found;
      break;
    }
  }

  if (!targetMatch || targetMatch.isBye) {
    return state;
  }
  if (
    targetMatch.leftBookId === null ||
    targetMatch.rightBookId === null ||
    (winnerBookId !== targetMatch.leftBookId &&
      winnerBookId !== targetMatch.rightBookId)
  ) {
    return state;
  }

  const removedDownstreamIds = new Set<string>();
  const isFinalRound = targetMatch.roundIndex === nextRounds.length - 1;

  if (
    targetMatch.winnerBookId !== null &&
    targetMatch.winnerBookId !== winnerBookId
  ) {
    clearDownstreamFromMatch(
      nextRounds,
      targetMatch.roundIndex,
      targetMatch.matchIndex,
      removedDownstreamIds,
    );
  }

  targetMatch.winnerBookId = winnerBookId;
  if (!isFinalRound) {
    setParentSlot(
      nextRounds,
      targetMatch.roundIndex,
      targetMatch.matchIndex,
      winnerBookId,
    );
  }

  const filteredHistory = state.pickHistory.filter(
    (id) => id !== matchId && !removedDownstreamIds.has(id),
  );
  filteredHistory.push(matchId);

  const finalRound = nextRounds[nextRounds.length - 1];
  const championBookId = finalRound.matches[0]?.winnerBookId ?? null;

  return {
    ...state,
    rounds: nextRounds,
    pickHistory: filteredHistory,
    championBookId,
  };
}

export function undoLastPick(state: BracketState): BracketState {
  if (state.pickHistory.length === 0) {
    return state;
  }

  const nextRounds = cloneRounds(state.rounds);
  const nextHistory = state.pickHistory.slice();
  const lastMatchId = nextHistory.pop()!;

  let targetMatch: BracketMatch | null = null;
  for (const round of nextRounds) {
    const found = round.matches.find((match) => match.id === lastMatchId);
    if (found) {
      targetMatch = found;
      break;
    }
  }

  if (!targetMatch) {
    return state;
  }

  const removedDownstreamIds = new Set<string>();
  targetMatch.winnerBookId = null;
  clearDownstreamFromMatch(
    nextRounds,
    targetMatch.roundIndex,
    targetMatch.matchIndex,
    removedDownstreamIds,
  );

  const cleanedHistory = nextHistory.filter(
    (id) => !removedDownstreamIds.has(id),
  );

  return {
    ...state,
    rounds: nextRounds,
    pickHistory: cleanedHistory,
    championBookId: null,
  };
}
