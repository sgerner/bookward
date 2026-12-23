export const VALID_HONOR_LEVELS = [
  "winner",
  "shortlist",
  "finalist",
  "longlist",
  "nominee",
  "honor",
] as const;

export type HonorLevel = (typeof VALID_HONOR_LEVELS)[number];
export type HonorLevelFilter = HonorLevel | "";

export const HONOR_LEVEL_LABELS: Record<HonorLevel, string> = {
  winner: "Winner",
  shortlist: "Shortlist",
  finalist: "Finalist",
  longlist: "Longlist",
  nominee: "Nominee",
  honor: "Honor",
};

export const HONOR_LEVEL_OPTIONS: ReadonlyArray<{
  value: HonorLevel;
  label: string;
}> = VALID_HONOR_LEVELS.map((value) => ({
  value,
  label: HONOR_LEVEL_LABELS[value],
}));

export type BookAward = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  award_name: string;
  award_year: number | null;
  honor_level: HonorLevel;
  category: string;
  created_at?: string;
  updated_at?: string;
};

export type BookAwardInput = {
  award_name: string;
  award_year: number | null;
  honor_level: HonorLevel;
  category: string;
};

export const MAX_AWARD_NAME_LENGTH = 200;
export const MAX_AWARD_CATEGORY_LENGTH = 160;
export const MIN_AWARD_YEAR = 1000;
export const MAX_AWARD_YEAR = 9999;

export const AWARD_NAME_VALIDATION_MESSAGE =
  "Enter an award name (for example, Booker Prize or Hugo Award).";
export const AWARD_YEAR_VALIDATION_MESSAGE =
  "Enter a 4-digit award year (for example, 2025) or leave blank.";
export const AWARD_HONOR_LEVEL_VALIDATION_MESSAGE =
  "Choose a valid honor level (Winner, Shortlist, Finalist, Longlist, Nominee, or Honor).";

const VALID_HONOR_LEVEL_SET = new Set<string>(VALID_HONOR_LEVELS);
const FOUR_DIGIT_YEAR_RE = /^\d{4}$/;

export function normalizeHonorLevel(value: unknown): HonorLevel | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (VALID_HONOR_LEVEL_SET.has(cleaned)) {
    return cleaned as HonorLevel;
  }
  return null;
}

export function normalizeHonorLevelFilter(value: unknown): HonorLevelFilter {
  return normalizeHonorLevel(value) ?? "";
}

export function normalizeAwardYear(value: unknown): {
  ok: true;
  value: number | null;
} | {
  ok: false;
  message: string;
} {
  if (value === undefined || value === null) {
    return { ok: true, value: null };
  }
  if (typeof value === "boolean") {
    return { ok: false, message: AWARD_YEAR_VALIDATION_MESSAGE };
  }
  if (typeof value === "number") {
    if (
      !Number.isInteger(value) ||
      value < MIN_AWARD_YEAR ||
      value > MAX_AWARD_YEAR
    ) {
      return { ok: false, message: AWARD_YEAR_VALIDATION_MESSAGE };
    }
    return { ok: true, value };
  }
  if (typeof value === "string") {
    const cleaned = value.trim();
    if (!cleaned) {
      return { ok: true, value: null };
    }
    if (!FOUR_DIGIT_YEAR_RE.test(cleaned)) {
      return { ok: false, message: AWARD_YEAR_VALIDATION_MESSAGE };
    }
    const parsed = Number(cleaned);
    if (
      !Number.isInteger(parsed) ||
      parsed < MIN_AWARD_YEAR ||
      parsed > MAX_AWARD_YEAR
    ) {
      return { ok: false, message: AWARD_YEAR_VALIDATION_MESSAGE };
    }
    return { ok: true, value: parsed };
  }
  return { ok: false, message: AWARD_YEAR_VALIDATION_MESSAGE };
}

export function normalizeBookAward(value: unknown): BookAward | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const awardName =
    typeof record.award_name === "string"
      ? record.award_name.replace(/\s+/g, " ").trim()
      : "";
  const honorLevel = normalizeHonorLevel(record.honor_level);
  if (!awardName || !honorLevel) {
    return null;
  }
  const id =
    typeof record.id === "number" && Number.isFinite(record.id) ? record.id : 0;
  const candidateId =
    typeof record.candidate_id === "number" &&
    Number.isFinite(record.candidate_id)
      ? record.candidate_id
      : null;
  const readId =
    typeof record.read_id === "number" && Number.isFinite(record.read_id)
      ? record.read_id
      : null;
  const parsedYear = normalizeAwardYear(record.award_year);
  const awardYear = parsedYear.ok ? parsedYear.value : null;
  const category =
    typeof record.category === "string"
      ? record.category.replace(/\s+/g, " ").trim()
      : "";
  return {
    id,
    candidate_id: candidateId,
    read_id: readId,
    award_name: awardName,
    award_year: awardYear,
    honor_level: honorLevel,
    category,
    ...(typeof record.created_at === "string"
      ? { created_at: record.created_at }
      : {}),
    ...(typeof record.updated_at === "string"
      ? { updated_at: record.updated_at }
      : {}),
  };
}

export function normalizeBookAwards(value: unknown): BookAward[] {
  if (!Array.isArray(value)) return [];
  const result: BookAward[] = [];
  for (const item of value) {
    const normalized = normalizeBookAward(item);
    if (normalized) {
      result.push(normalized);
    }
  }
  return result;
}

export function parseBookAwardPayload(
  raw: unknown,
): { ok: true; value: BookAwardInput } | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  if (typeof record.award_name !== "string") {
    return { ok: false, message: AWARD_NAME_VALIDATION_MESSAGE };
  }
  const awardName = record.award_name.replace(/\s+/g, " ").trim();
  if (!awardName) {
    return { ok: false, message: AWARD_NAME_VALIDATION_MESSAGE };
  }
  if (awardName.length > MAX_AWARD_NAME_LENGTH) {
    return {
      ok: false,
      message: `Award name must be ${MAX_AWARD_NAME_LENGTH} characters or fewer.`,
    };
  }

  const parsedYear = normalizeAwardYear(record.award_year);
  if (!parsedYear.ok) {
    return parsedYear;
  }

  const honorLevel = normalizeHonorLevel(record.honor_level);
  if (!honorLevel) {
    return { ok: false, message: AWARD_HONOR_LEVEL_VALIDATION_MESSAGE };
  }

  let category = "";
  if (record.category !== undefined && record.category !== null) {
    if (typeof record.category !== "string") {
      return { ok: false, message: "Award category must be text." };
    }
    category = record.category.replace(/\s+/g, " ").trim();
    if (category.length > MAX_AWARD_CATEGORY_LENGTH) {
      return {
        ok: false,
        message: `Award category must be ${MAX_AWARD_CATEGORY_LENGTH} characters or fewer.`,
      };
    }
  }

  return {
    ok: true,
    value: {
      award_name: awardName,
      award_year: parsedYear.value,
      honor_level: honorLevel,
      category,
    },
  };
}

export function formatAwardBadgeText(
  award: Pick<BookAward, "award_name" | "award_year" | "honor_level" | "category">,
): string {
  const details: string[] = [];
  if (award.award_year !== null) {
    details.push(String(award.award_year));
  }
  details.push(HONOR_LEVEL_LABELS[award.honor_level] ?? award.honor_level);
  if (award.category) {
    details.push(award.category);
  }
  return `${award.award_name} (${details.join(", ")})`;
}

export function matchesBookAwardFilter(
  awards: readonly BookAward[] | null | undefined,
  options: { award?: string | null; honorLevel?: HonorLevelFilter | string | null },
): boolean {
  const awardNorm = (options.award ?? "").trim().toLowerCase();
  const honorNorm = normalizeHonorLevel(options.honorLevel);
  if (!awardNorm && !honorNorm) return true;
  if (!awards || awards.length === 0) return false;
  return awards.some((entry) => {
    if (honorNorm && entry.honor_level !== honorNorm) {
      return false;
    }
    if (awardNorm) {
      const haystacks = [
        entry.award_name.toLowerCase(),
        entry.category.toLowerCase(),
        entry.award_year !== null ? String(entry.award_year) : "",
        formatAwardBadgeText(entry).toLowerCase(),
      ];
      if (!haystacks.some((text) => text.includes(awardNorm))) {
        return false;
      }
    }
    return true;
  });
}
