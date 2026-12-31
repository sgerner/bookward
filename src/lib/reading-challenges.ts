import { normalizeReadingGoalYear } from "./reading-goals.js";

export type ChallengePlannedBookRef = {
  id: number;
  title: string;
  author: string;
  status: string;
};

export type ChallengeCompletedBookRef = {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  read_at: string | null;
};

export type ReadingChallengePromptStatus =
  | "open"
  | "planned"
  | "completed"
  | "missing";
export type ReadingChallengeLayoutMode = "list" | "bingo" | "checklist";
export type ReadingChallengePromptMatchSource = "manual" | "auto" | null;
export type ChecklistFilterMode =
  | "all"
  | "read"
  | "owned"
  | "shortlisted"
  | "missing";
export type BingoGridSize = 3 | 4 | 5;

export type ReadingChallengeBingoSummary = {
  grid_size: BingoGridSize;
  completed_rows: number[];
  completed_cols: number[];
  main_diagonal: boolean;
  anti_diagonal: boolean;
  total_bingos: number;
  blackout: boolean;
};

export type ReadingChallengePrompt = {
  id: number;
  challenge_id: number;
  title: string;
  target_title: string | null;
  target_author: string | null;
  target_isbn: string | null;
  target_work_id: string | null;
  position: number;
  row: number | null;
  col: number | null;
  is_free_space: boolean;
  is_duplicate_book: boolean;
  candidate_id: number | null;
  read_id: number | null;
  status: ReadingChallengePromptStatus;
  completed: boolean;
  owned: boolean;
  match_source: ReadingChallengePromptMatchSource;
  planned_book: ChallengePlannedBookRef | null;
  completed_book: ChallengeCompletedBookRef | null;
  created_at: string;
  updated_at: string;
};

export type ReadingChallenge = {
  id: number;
  title: string;
  year: string | null;
  description: string;
  archived: boolean;
  layout_mode: ReadingChallengeLayoutMode;
  grid_size: BingoGridSize | null;
  free_center: boolean;
  duplicate_candidate_ids: number[];
  duplicate_read_ids: number[];
  bingo: ReadingChallengeBingoSummary | null;
  total_prompts: number;
  completed_prompts: number;
  planned_prompts: number;
  owned_prompts: number;
  missing_prompts: number;
  prompts: ReadingChallengePrompt[];
  created_at: string;
  updated_at: string;
};

export type ChallengeShortlistOption = {
  id: number;
  title: string;
  author: string;
  status: string;
};

export type CandidateChallengePrompt = {
  prompt_id: number;
  challenge_id: number;
  challenge_title: string;
  prompt_title: string;
};

export type ShortlistChallengeFilter = "" | "any" | "none" | `${number}`;

export const MAX_CHALLENGE_TITLE_LENGTH = 120;
export const MAX_CHALLENGE_DESCRIPTION_LENGTH = 500;
export const MAX_PROMPT_TITLE_LENGTH = 200;
export const VALID_BINGO_GRID_SIZES: readonly BingoGridSize[] = [3, 4, 5];

function toPositiveIntOrNull(value: unknown): number | null {
  if (typeof value === "number" && Number.isSafeInteger(value) && value > 0) {
    return value;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (/^[0-9]+$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (Number.isSafeInteger(parsed) && parsed > 0) return parsed;
    }
  }
  return null;
}

function toBingoGridSizeOrNull(value: unknown): BingoGridSize | null {
  const parsed = toPositiveIntOrNull(value);
  if (parsed === 3 || parsed === 4 || parsed === 5) return parsed;
  return null;
}

export function computeBingoSummary(
  prompts: readonly ReadingChallengePrompt[],
  gridSize: BingoGridSize,
): ReadingChallengeBingoSummary {
  const totalCells = gridSize * gridSize;
  const completedByPos = new Map<number, boolean>();
  for (const prompt of prompts) {
    if (prompt.position >= 0 && prompt.position < totalCells) {
      completedByPos.set(prompt.position, prompt.completed);
    }
  }

  const completedRows: number[] = [];
  for (let row = 0; row < gridSize; row += 1) {
    let rowDone = true;
    for (let col = 0; col < gridSize; col += 1) {
      if (!completedByPos.get(row * gridSize + col)) {
        rowDone = false;
        break;
      }
    }
    if (rowDone) completedRows.push(row);
  }

  const completedCols: number[] = [];
  for (let col = 0; col < gridSize; col += 1) {
    let colDone = true;
    for (let row = 0; row < gridSize; row += 1) {
      if (!completedByPos.get(row * gridSize + col)) {
        colDone = false;
        break;
      }
    }
    if (colDone) completedCols.push(col);
  }

  let mainDiagonal = true;
  let antiDiagonal = true;
  for (let i = 0; i < gridSize; i += 1) {
    if (!completedByPos.get(i * gridSize + i)) {
      mainDiagonal = false;
    }
    if (!completedByPos.get(i * gridSize + (gridSize - 1 - i))) {
      antiDiagonal = false;
    }
  }

  const totalBingos =
    completedRows.length +
    completedCols.length +
    (mainDiagonal ? 1 : 0) +
    (antiDiagonal ? 1 : 0);

  let blackout = totalCells > 0;
  for (let pos = 0; pos < totalCells; pos += 1) {
    if (!completedByPos.get(pos)) {
      blackout = false;
      break;
    }
  }

  return {
    grid_size: gridSize,
    completed_rows: completedRows,
    completed_cols: completedCols,
    main_diagonal: mainDiagonal,
    anti_diagonal: antiDiagonal,
    total_bingos: totalBingos,
    blackout,
  };
}

export function isPromptInCompletedBingoLine(
  prompt: Pick<ReadingChallengePrompt, "row" | "col">,
  bingo: ReadingChallengeBingoSummary | null,
): boolean {
  if (!bingo || prompt.row === null || prompt.col === null) return false;
  if (bingo.completed_rows.includes(prompt.row)) return true;
  if (bingo.completed_cols.includes(prompt.col)) return true;
  if (bingo.main_diagonal && prompt.row === prompt.col) return true;
  if (bingo.anti_diagonal && prompt.row + prompt.col === bingo.grid_size - 1) {
    return true;
  }
  return false;
}

export function normalizeChallengeShortlistOptions(
  raw: unknown,
): ChallengeShortlistOption[] {
  if (!Array.isArray(raw)) return [];
  const options: ChallengeShortlistOption[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const id = toPositiveIntOrNull(record.id);
    const title = typeof record.title === "string" ? record.title.trim() : "";
    if (!id || !title) continue;
    options.push({
      id,
      title,
      author: typeof record.author === "string" ? record.author.trim() : "",
      status: typeof record.status === "string" ? record.status.trim() : "saved",
    });
  }
  return options;
}

function toOptionalTrimmedString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

export function normalizeReadingChallengePrompt(
  raw: unknown,
  gridSize: BingoGridSize | null = null,
  layoutMode: ReadingChallengeLayoutMode = "list",
): ReadingChallengePrompt | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const id = toPositiveIntOrNull(record.id);
  const challengeId = toPositiveIntOrNull(record.challenge_id);
  const title = typeof record.title === "string" ? record.title.trim() : "";
  if (!id || !challengeId || !title) return null;

  const candidateId = toPositiveIntOrNull(record.candidate_id);
  const readId = toPositiveIntOrNull(record.read_id);
  const isFreeSpace = Boolean(record.is_free_space);
  const targetTitle = toOptionalTrimmedString(record.target_title);
  const targetAuthor = toOptionalTrimmedString(record.target_author);
  const targetIsbn = toOptionalTrimmedString(record.target_isbn);
  const targetWorkId = toOptionalTrimmedString(record.target_work_id);

  let plannedBook: ChallengePlannedBookRef | null = null;
  if (record.planned_book && typeof record.planned_book === "object") {
    const pb = record.planned_book as Record<string, unknown>;
    const pbTitle = typeof pb.title === "string" ? pb.title.trim() : "";
    const pbId = toPositiveIntOrNull(pb.id) ?? candidateId;
    if (pbTitle && pbId !== null && (candidateId !== null || layoutMode === "checklist")) {
      plannedBook = {
        id: pbId,
        title: pbTitle,
        author: typeof pb.author === "string" ? pb.author.trim() : "",
        status: typeof pb.status === "string" ? pb.status.trim() : "saved",
      };
    }
  }

  let completedBook: ChallengeCompletedBookRef | null = null;
  if (record.completed_book && typeof record.completed_book === "object") {
    const cb = record.completed_book as Record<string, unknown>;
    const cbTitle = typeof cb.title === "string" ? cb.title.trim() : "";
    const cbId = toPositiveIntOrNull(cb.id) ?? readId;
    if (cbTitle && cbId !== null && (readId !== null || layoutMode === "checklist")) {
      const rawRating = cb.rating;
      const rating =
        typeof rawRating === "number" && Number.isFinite(rawRating) && rawRating > 0
          ? rawRating
          : null;
      completedBook = {
        id: cbId,
        title: cbTitle,
        author: typeof cb.author === "string" ? cb.author.trim() : "",
        rating,
        read_at:
          typeof cb.read_at === "string" && cb.read_at.trim()
            ? cb.read_at.trim()
            : null,
      };
    }
  }

  const completed =
    layoutMode === "checklist"
      ? readId !== null || completedBook !== null || Boolean(record.completed)
      : readId !== null || isFreeSpace;
  const rawStatus =
    typeof record.status === "string" ? record.status.trim().toLowerCase() : "";
  const status: ReadingChallengePromptStatus = completed
    ? "completed"
    : candidateId !== null ||
        plannedBook !== null ||
        (layoutMode === "checklist" && rawStatus === "planned")
      ? "planned"
      : layoutMode === "checklist" || rawStatus === "missing"
        ? "missing"
        : "open";
  const owned = Boolean(record.owned);
  const rawMatchSource =
    typeof record.match_source === "string"
      ? record.match_source.trim().toLowerCase()
      : "";
  const matchSource: ReadingChallengePromptMatchSource =
    rawMatchSource === "manual" || rawMatchSource === "auto"
      ? rawMatchSource
      : readId !== null || candidateId !== null
        ? "manual"
        : completedBook !== null || plannedBook !== null
          ? "auto"
          : null;

  const rawPosition = record.position;
  const position =
    typeof rawPosition === "number" && Number.isSafeInteger(rawPosition) && rawPosition >= 0
      ? rawPosition
      : 0;

  let row: number | null = null;
  let col: number | null = null;
  if (gridSize !== null && position >= 0 && position < gridSize * gridSize) {
    row = Math.floor(position / gridSize);
    col = position % gridSize;
  }

  return {
    id,
    challenge_id: challengeId,
    title,
    target_title: targetTitle,
    target_author: targetAuthor,
    target_isbn: targetIsbn,
    target_work_id: targetWorkId,
    position,
    row,
    col,
    is_free_space: isFreeSpace,
    is_duplicate_book: Boolean(record.is_duplicate_book),
    candidate_id: candidateId,
    read_id: readId,
    status,
    completed,
    owned,
    match_source: matchSource,
    planned_book: plannedBook,
    completed_book: completedBook,
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function normalizeReadingChallenges(raw: unknown): ReadingChallenge[] {
  if (!Array.isArray(raw)) return [];
  const challenges: ReadingChallenge[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const id = toPositiveIntOrNull(record.id);
    const title = typeof record.title === "string" ? record.title.trim() : "";
    if (!id || !title) continue;

    const rawLayoutMode =
      typeof record.layout_mode === "string"
        ? record.layout_mode.trim().toLowerCase()
        : "list";
    const gridSize =
      rawLayoutMode === "bingo" ? toBingoGridSizeOrNull(record.grid_size) : null;
    const layoutMode: ReadingChallengeLayoutMode =
      rawLayoutMode === "bingo" && gridSize !== null
        ? "bingo"
        : rawLayoutMode === "checklist"
          ? "checklist"
          : "list";
    const freeCenter =
      layoutMode === "bingo" && gridSize !== null && gridSize % 2 === 1
        ? Boolean(record.free_center)
        : false;

    const rawPrompts = Array.isArray(record.prompts) ? record.prompts : [];
    const prompts = rawPrompts
      .map((item) => normalizeReadingChallengePrompt(item, gridSize, layoutMode))
      .filter((item): item is ReadingChallengePrompt => item !== null)
      .sort((a, b) => a.position - b.position || a.id - b.id);

    const candidateCounts = new Map<number, number>();
    const readCounts = new Map<number, number>();
    for (const p of prompts) {
      if (p.candidate_id !== null) {
        candidateCounts.set(
          p.candidate_id,
          (candidateCounts.get(p.candidate_id) ?? 0) + 1,
        );
      }
      if (p.read_id !== null) {
        readCounts.set(p.read_id, (readCounts.get(p.read_id) ?? 0) + 1);
      }
    }
    const duplicateCandidateIds = Array.from(candidateCounts.entries())
      .filter(([, cnt]) => cnt > 1)
      .map(([cid]) => cid)
      .sort((a, b) => a - b);
    const duplicateReadIds = Array.from(readCounts.entries())
      .filter(([, cnt]) => cnt > 1)
      .map(([rid]) => rid)
      .sort((a, b) => a - b);
    const dupCandSet = new Set(duplicateCandidateIds);
    const dupReadSet = new Set(duplicateReadIds);

    const normalizedPrompts = prompts.map((p) => ({
      ...p,
      is_duplicate_book:
        (p.candidate_id !== null && dupCandSet.has(p.candidate_id)) ||
        (p.read_id !== null && dupReadSet.has(p.read_id)),
    }));

    const completedPrompts = normalizedPrompts.filter((p) => p.completed).length;
    const plannedPrompts = normalizedPrompts.filter(
      (p) => p.status === "planned",
    ).length;
    const ownedPrompts = normalizedPrompts.filter((p) => p.owned).length;
    const missingPrompts = normalizedPrompts.filter(
      (p) => p.status === "missing",
    ).length;
    const bingo =
      layoutMode === "bingo" && gridSize !== null
        ? computeBingoSummary(normalizedPrompts, gridSize)
        : null;

    challenges.push({
      id,
      title,
      year: normalizeReadingGoalYear(record.year),
      description:
        typeof record.description === "string" ? record.description.trim() : "",
      archived: Boolean(record.archived),
      layout_mode: layoutMode,
      grid_size: gridSize,
      free_center: freeCenter,
      duplicate_candidate_ids: duplicateCandidateIds,
      duplicate_read_ids: duplicateReadIds,
      bingo,
      total_prompts: normalizedPrompts.length,
      completed_prompts: completedPrompts,
      planned_prompts: plannedPrompts,
      owned_prompts: ownedPrompts,
      missing_prompts: missingPrompts,
      prompts: normalizedPrompts,
      created_at: typeof record.created_at === "string" ? record.created_at : "",
      updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
    });
  }
  return challenges;
}

export function validateChallengeInput(params: {
  title: unknown;
  year?: unknown;
  description?: unknown;
}):
  | { ok: true; title: string; year: string | null; description: string }
  | { ok: false; error: string } {
  const title =
    typeof params.title === "string"
      ? params.title.trim().replace(/\s+/g, " ")
      : "";
  if (!title) {
    return { ok: false, error: "Challenge title is required." };
  }
  if (title.length > MAX_CHALLENGE_TITLE_LENGTH) {
    return {
      ok: false,
      error: `Challenge title must be ${MAX_CHALLENGE_TITLE_LENGTH} characters or fewer.`,
    };
  }
  let year: string | null = null;
  if (params.year !== undefined && params.year !== null) {
    const rawYear = String(params.year).trim();
    if (rawYear) {
      const normalizedYear = normalizeReadingGoalYear(rawYear);
      if (!normalizedYear) {
        return {
          ok: false,
          error: "Challenge year must be a four-digit year (e.g. 2026).",
        };
      }
      year = normalizedYear;
    }
  }
  const description =
    typeof params.description === "string" ? params.description.trim() : "";
  if (description.length > MAX_CHALLENGE_DESCRIPTION_LENGTH) {
    return {
      ok: false,
      error: `Challenge description must be ${MAX_CHALLENGE_DESCRIPTION_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, title, year, description };
}

export function validateChallengeLayoutInput(params: {
  layoutMode?: unknown;
  gridSize?: unknown;
  freeCenter?: unknown;
}):
  | {
      ok: true;
      layout_mode: ReadingChallengeLayoutMode;
      grid_size: BingoGridSize | null;
      free_center: boolean;
    }
  | { ok: false; error: string } {
  const rawMode =
    typeof params.layoutMode === "string"
      ? params.layoutMode.trim().toLowerCase()
      : "";
  const layoutMode: ReadingChallengeLayoutMode =
    !rawMode || rawMode === "list"
      ? "list"
      : rawMode === "bingo"
        ? "bingo"
        : rawMode === "checklist"
          ? "checklist"
          : ("invalid" as ReadingChallengeLayoutMode);
  if (layoutMode !== "list" && layoutMode !== "bingo" && layoutMode !== "checklist") {
    return {
      ok: false,
      error: "Layout mode must be 'list', 'bingo', or 'checklist'.",
    };
  }
  if (layoutMode === "list" || layoutMode === "checklist") {
    return {
      ok: true,
      layout_mode: layoutMode,
      grid_size: null,
      free_center: false,
    };
  }
  const rawSize = params.gridSize;
  const gridSize =
    rawSize === undefined || rawSize === null || String(rawSize).trim() === ""
      ? 5
      : toBingoGridSizeOrNull(rawSize);
  if (!gridSize) {
    return { ok: false, error: "Bingo grid size must be 3, 4, or 5." };
  }
  const rawFree =
    typeof params.freeCenter === "boolean"
      ? params.freeCenter
      : ["1", "true", "yes", "on"].includes(
          String(params.freeCenter ?? "").trim().toLowerCase(),
        );
  const freeCenter = gridSize % 2 === 1 ? rawFree : false;
  return {
    ok: true,
    layout_mode: "bingo",
    grid_size: gridSize,
    free_center: freeCenter,
  };
}

export function validatePromptTitleInput(
  rawTitle: unknown,
): { ok: true; title: string } | { ok: false; error: string } {
  const title =
    typeof rawTitle === "string" ? rawTitle.trim().replace(/\s+/g, " ") : "";
  if (!title) {
    return { ok: false, error: "Prompt title is required." };
  }
  if (title.length > MAX_PROMPT_TITLE_LENGTH) {
    return {
      ok: false,
      error: `Prompt title must be ${MAX_PROMPT_TITLE_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, title };
}

export function normalizeShortlistChallengeFilter(
  value: unknown,
): ShortlistChallengeFilter {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value > 0
      ? (`${value}` as `${number}`)
      : "";
  }
  if (typeof value !== "string") return "";
  const cleaned = value.trim().toLowerCase();
  if (!cleaned || cleaned === "all") return "";
  if (cleaned === "any" || cleaned === "none") return cleaned;
  if (/^[1-9]\d*$/.test(cleaned)) {
    const parsed = Number(cleaned);
    if (Number.isSafeInteger(parsed) && parsed > 0) {
      return `${parsed}` as `${number}`;
    }
  }
  return "";
}

export function normalizeCandidateChallengePrompts(
  raw: unknown,
): CandidateChallengePrompt[] {
  if (!Array.isArray(raw)) return [];
  const prompts: CandidateChallengePrompt[] = [];
  const seenPromptIds = new Set<number>();
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const promptId = toPositiveIntOrNull(record.prompt_id);
    const challengeId = toPositiveIntOrNull(record.challenge_id);
    const promptTitle =
      typeof record.prompt_title === "string" ? record.prompt_title.trim() : "";
    const challengeTitle =
      typeof record.challenge_title === "string"
        ? record.challenge_title.trim()
        : "";
    if (!promptId || !challengeId || !promptTitle) continue;
    if (seenPromptIds.has(promptId)) continue;
    seenPromptIds.add(promptId);
    prompts.push({
      prompt_id: promptId,
      challenge_id: challengeId,
      challenge_title: challengeTitle,
      prompt_title: promptTitle,
    });
  }
  return prompts;
}

export function matchesShortlistChallengeFilter(
  prompts: readonly CandidateChallengePrompt[] | null | undefined,
  filter: ShortlistChallengeFilter,
): boolean {
  const normalized = normalizeShortlistChallengeFilter(filter);
  if (!normalized) return true;
  const list = prompts ?? [];
  if (normalized === "any") return list.length > 0;
  if (normalized === "none") return list.length === 0;
  const targetId = Number(normalized);
  return list.some((entry) => entry.challenge_id === targetId);
}

export function buildChallengePromptSearchHref(
  targetView: "saved" | "discover",
  promptTitle: string,
): string {
  const params = new URLSearchParams();
  if (targetView === "saved") {
    params.set("view", "saved");
  }
  const query = promptTitle.trim().slice(0, 200);
  if (query) {
    params.set("q", query);
  }
  params.set("search_mode", "semantic");
  return `/?${params.toString()}`;
}
