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

export type ReadingChallengePromptStatus = "open" | "planned" | "completed";

export type ReadingChallengePrompt = {
  id: number;
  challenge_id: number;
  title: string;
  position: number;
  candidate_id: number | null;
  read_id: number | null;
  status: ReadingChallengePromptStatus;
  completed: boolean;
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
  total_prompts: number;
  completed_prompts: number;
  planned_prompts: number;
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

export const MAX_CHALLENGE_TITLE_LENGTH = 120;
export const MAX_CHALLENGE_DESCRIPTION_LENGTH = 500;
export const MAX_PROMPT_TITLE_LENGTH = 200;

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

export function normalizeReadingChallengePrompt(
  raw: unknown,
): ReadingChallengePrompt | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const id = toPositiveIntOrNull(record.id);
  const challengeId = toPositiveIntOrNull(record.challenge_id);
  const title = typeof record.title === "string" ? record.title.trim() : "";
  if (!id || !challengeId || !title) return null;

  const candidateId = toPositiveIntOrNull(record.candidate_id);
  const readId = toPositiveIntOrNull(record.read_id);

  let plannedBook: ChallengePlannedBookRef | null = null;
  if (
    candidateId !== null &&
    record.planned_book &&
    typeof record.planned_book === "object"
  ) {
    const pb = record.planned_book as Record<string, unknown>;
    const pbTitle = typeof pb.title === "string" ? pb.title.trim() : "";
    if (pbTitle) {
      plannedBook = {
        id: toPositiveIntOrNull(pb.id) ?? candidateId,
        title: pbTitle,
        author: typeof pb.author === "string" ? pb.author.trim() : "",
        status: typeof pb.status === "string" ? pb.status.trim() : "saved",
      };
    }
  }

  let completedBook: ChallengeCompletedBookRef | null = null;
  if (
    readId !== null &&
    record.completed_book &&
    typeof record.completed_book === "object"
  ) {
    const cb = record.completed_book as Record<string, unknown>;
    const cbTitle = typeof cb.title === "string" ? cb.title.trim() : "";
    if (cbTitle) {
      const rawRating = cb.rating;
      const rating =
        typeof rawRating === "number" && Number.isFinite(rawRating) && rawRating > 0
          ? rawRating
          : null;
      completedBook = {
        id: toPositiveIntOrNull(cb.id) ?? readId,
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

  const completed = readId !== null;
  const status: ReadingChallengePromptStatus = completed
    ? "completed"
    : candidateId !== null
      ? "planned"
      : "open";

  const rawPosition = record.position;
  const position =
    typeof rawPosition === "number" && Number.isSafeInteger(rawPosition) && rawPosition >= 0
      ? rawPosition
      : 0;

  return {
    id,
    challenge_id: challengeId,
    title,
    position,
    candidate_id: candidateId,
    read_id: readId,
    status,
    completed,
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
    const rawPrompts = Array.isArray(record.prompts) ? record.prompts : [];
    const prompts = rawPrompts
      .map(normalizeReadingChallengePrompt)
      .filter((item): item is ReadingChallengePrompt => item !== null)
      .sort((a, b) => a.position - b.position || a.id - b.id);
    const completedPrompts = prompts.filter((p) => p.completed).length;
    const plannedPrompts = prompts.filter(
      (p) => !p.completed && p.candidate_id !== null,
    ).length;
    challenges.push({
      id,
      title,
      year: normalizeReadingGoalYear(record.year),
      description:
        typeof record.description === "string" ? record.description.trim() : "",
      archived: Boolean(record.archived),
      total_prompts: prompts.length,
      completed_prompts: completedPrompts,
      planned_prompts: plannedPrompts,
      prompts,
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
