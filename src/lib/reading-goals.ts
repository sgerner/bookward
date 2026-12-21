export type ReadingGoal = {
  books_target: number | null;
  pages_target: number | null;
  hours_target?: number | null;
};

export type ReadingGoalsMap = Record<string, ReadingGoal>;

export type ReadingGoalValidationResult =
  | {
      ok: true;
      year: string;
      books_target: number | null;
      pages_target: number | null;
      hours_target?: number | null;
      clear: boolean;
    }
  | {
      ok: false;
      error: string;
    };

export const READING_GOAL_MIN_YEAR = 1000;
export const READING_GOAL_MAX_YEAR = 9999;
export const READING_GOAL_MIN_BOOKS = 1;
export const READING_GOAL_MAX_BOOKS = 5000;
export const READING_GOAL_MIN_PAGES = 1;
export const READING_GOAL_MAX_PAGES = 1_000_000;
export const READING_GOAL_MIN_HOURS = 1;
export const READING_GOAL_MAX_HOURS = 10_000;
export const MAX_READING_GOAL_YEARS = 100;

const READING_GOAL_YEAR_RE = /^[1-9][0-9]{3}$/;
const READING_GOAL_ASCII_INT_RE = /^[0-9]+$/;

export function isValidReadingGoalYear(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const trimmed = value.trim();
  if (!READING_GOAL_YEAR_RE.test(trimmed)) return false;
  const year = Number(trimmed);
  return year >= READING_GOAL_MIN_YEAR && year <= READING_GOAL_MAX_YEAR;
}

export function normalizeReadingGoalYear(value: unknown): string | null {
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value)) return null;
    const text = String(value);
    return isValidReadingGoalYear(text) ? text : null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    return isValidReadingGoalYear(trimmed) ? trimmed : null;
  }
  return null;
}

function parseReadingGoalTarget(
  raw: unknown,
  label: string,
  minValue: number,
  maxValue: number,
): { ok: true; value: number | null } | { ok: false; error: string } {
  if (raw === null || raw === undefined) {
    return { ok: true, value: null };
  }
  if (typeof raw === "boolean") {
    return {
      ok: false,
      error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
    };
  }
  let parsed: number;
  if (typeof raw === "number") {
    if (!Number.isSafeInteger(raw)) {
      return {
        ok: false,
        error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
      };
    }
    parsed = raw;
  } else if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed) {
      return { ok: true, value: null };
    }
    if (!READING_GOAL_ASCII_INT_RE.test(trimmed)) {
      return {
        ok: false,
        error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
      };
    }
    parsed = Number(trimmed);
    if (!Number.isSafeInteger(parsed)) {
      return {
        ok: false,
        error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
      };
    }
  } else {
    return {
      ok: false,
      error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
    };
  }
  if (parsed < minValue || parsed > maxValue) {
    return {
      ok: false,
      error: `${label} must be a whole number between ${minValue.toLocaleString("en-US")} and ${maxValue.toLocaleString("en-US")}.`,
    };
  }
  return { ok: true, value: parsed };
}

export function normalizeReadingGoals(raw: unknown): ReadingGoalsMap {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {};
  }
  const entries: Array<[string, ReadingGoal]> = [];
  for (const [rawYear, rawGoal] of Object.entries(
    raw as Record<string, unknown>,
  )) {
    if (entries.length >= MAX_READING_GOAL_YEARS) break;
    const year = normalizeReadingGoalYear(rawYear);
    if (!year || !rawGoal || typeof rawGoal !== "object" || Array.isArray(rawGoal)) {
      continue;
    }
    const candidate = rawGoal as Record<string, unknown>;
    const books = parseReadingGoalTarget(
      candidate.books_target,
      "Books target",
      READING_GOAL_MIN_BOOKS,
      READING_GOAL_MAX_BOOKS,
    );
    const pages = parseReadingGoalTarget(
      candidate.pages_target,
      "Pages target",
      READING_GOAL_MIN_PAGES,
      READING_GOAL_MAX_PAGES,
    );
    const hours = parseReadingGoalTarget(
      candidate.hours_target,
      "Listening hours target",
      READING_GOAL_MIN_HOURS,
      READING_GOAL_MAX_HOURS,
    );
    if (!books.ok || !pages.ok || !hours.ok) continue;
    if (books.value === null && pages.value === null && hours.value === null) continue;
    const normalizedGoal: ReadingGoal = {
      books_target: books.value,
      pages_target: pages.value,
    };
    if (hours.value !== null) {
      normalizedGoal.hours_target = hours.value;
    }
    entries.push([year, normalizedGoal]);
  }
  entries.sort((left, right) => right[0].localeCompare(left[0]));
  return Object.fromEntries(entries);
}

export function validateReadingGoalInput(params: {
  year: unknown;
  booksTarget: unknown;
  pagesTarget: unknown;
  hoursTarget?: unknown;
  clear?: boolean;
}): ReadingGoalValidationResult {
  const year = normalizeReadingGoalYear(params.year);
  if (!year) {
    return {
      ok: false,
      error: "Reading goal year must be a four-digit year (e.g. 2026).",
    };
  }
  if (params.clear) {
    return {
      ok: true,
      year,
      books_target: null,
      pages_target: null,
      clear: true,
    };
  }
  const books = parseReadingGoalTarget(
    params.booksTarget,
    "Books target",
    READING_GOAL_MIN_BOOKS,
    READING_GOAL_MAX_BOOKS,
  );
  if (!books.ok) {
    return { ok: false, error: books.error };
  }
  const pages = parseReadingGoalTarget(
    params.pagesTarget,
    "Pages target",
    READING_GOAL_MIN_PAGES,
    READING_GOAL_MAX_PAGES,
  );
  if (!pages.ok) {
    return { ok: false, error: pages.error };
  }
  const hours = parseReadingGoalTarget(
    params.hoursTarget,
    "Listening hours target",
    READING_GOAL_MIN_HOURS,
    READING_GOAL_MAX_HOURS,
  );
  if (!hours.ok) {
    return { ok: false, error: hours.error };
  }
  if (books.value === null && pages.value === null && hours.value === null) {
    return {
      ok: false,
      error: "Enter at least one target: books, pages, or listening hours.",
    };
  }
  const result: ReadingGoalValidationResult = {
    ok: true,
    year,
    books_target: books.value,
    pages_target: pages.value,
    clear: false,
  };
  if (hours.value !== null) {
    result.hours_target = hours.value;
  }
  return result;
}
