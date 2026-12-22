import { isQuarterStarRating } from "#lib/reading-history-ratings.js";

export const REVIEW_DIMENSIONS = [
  "plot",
  "characters",
  "writing",
  "atmosphere",
] as const;

export type ReviewDimensionKey = (typeof REVIEW_DIMENSIONS)[number];

export type ReviewDimensions = Partial<Record<ReviewDimensionKey, number>>;

export const REVIEW_DIMENSION_OPTIONS: ReadonlyArray<{
  key: ReviewDimensionKey;
  label: string;
}> = [
  { key: "plot", label: "Plot" },
  { key: "characters", label: "Characters" },
  { key: "writing", label: "Writing" },
  { key: "atmosphere", label: "Atmosphere" },
];

const VALID_REVIEW_DIMENSION_SET = new Set<string>(REVIEW_DIMENSIONS);

export const REVIEW_DIMENSIONS_TYPE_VALIDATION_MESSAGE =
  "review_dimensions must be an object mapping plot, characters, writing, or atmosphere to 0.25-star ratings between 0.25 and 5, or null.";

export const REVIEW_DIMENSIONS_KEY_VALIDATION_MESSAGE = `review_dimensions keys must be one of: ${REVIEW_DIMENSIONS.join(", ")}.`;

export const REVIEW_DIMENSIONS_SCORE_VALIDATION_MESSAGE =
  "Each review dimension rating must be in 0.25-star increments between 0.25 and 5, or null.";

function parseQuarterStarScore(raw: unknown): number | null | undefined {
  if (raw === null) return null;
  if (typeof raw === "boolean") return undefined;
  let numeric: number;
  if (typeof raw === "number") {
    numeric = raw;
  } else if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed || !/^\d+(?:\.\d+)?$/.test(trimmed)) {
      return undefined;
    }
    numeric = Number(trimmed);
  } else {
    return undefined;
  }
  if (!isQuarterStarRating(numeric)) return undefined;
  const canonical = Math.round(numeric * 4) / 4;
  return canonical;
}

export function normalizeReviewDimensions(value: unknown): ReviewDimensions {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return {};
  }
  const found: ReviewDimensions = {};
  for (const [rawKey, rawScore] of Object.entries(
    value as Record<string, unknown>,
  )) {
    const cleanedKey = rawKey.trim().toLowerCase();
    if (!VALID_REVIEW_DIMENSION_SET.has(cleanedKey)) continue;
    const score = parseQuarterStarScore(rawScore);
    if (typeof score === "number") {
      found[cleanedKey as ReviewDimensionKey] = score;
    }
  }
  const ordered: ReviewDimensions = {};
  for (const key of REVIEW_DIMENSIONS) {
    if (found[key] !== undefined) {
      ordered[key] = found[key];
    }
  }
  return ordered;
}

export function parseReviewDimensionsPayload(
  value: unknown,
): { ok: true; value: ReviewDimensions } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: {} };
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return { ok: false, message: REVIEW_DIMENSIONS_TYPE_VALIDATION_MESSAGE };
  }
  const found: ReviewDimensions = {};
  const seenKeys = new Set<string>();
  for (const [rawKey, rawScore] of Object.entries(
    value as Record<string, unknown>,
  )) {
    const cleanedKey = rawKey.trim().toLowerCase();
    if (!cleanedKey || !VALID_REVIEW_DIMENSION_SET.has(cleanedKey)) {
      return { ok: false, message: REVIEW_DIMENSIONS_KEY_VALIDATION_MESSAGE };
    }
    if (seenKeys.has(cleanedKey)) {
      return {
        ok: false,
        message: `Duplicate review dimension key: ${cleanedKey}.`,
      };
    }
    seenKeys.add(cleanedKey);
    const parsedScore = parseQuarterStarScore(rawScore);
    if (parsedScore === undefined) {
      return { ok: false, message: REVIEW_DIMENSIONS_SCORE_VALIDATION_MESSAGE };
    }
    if (parsedScore !== null) {
      found[cleanedKey as ReviewDimensionKey] = parsedScore;
    }
  }
  const ordered: ReviewDimensions = {};
  for (const key of REVIEW_DIMENSIONS) {
    if (found[key] !== undefined) {
      ordered[key] = found[key];
    }
  }
  return { ok: true, value: ordered };
}

export function parseReviewDimensionsFormValue(
  raw: FormDataEntryValue | null,
):
  | { ok: true; value: ReviewDimensions | undefined }
  | { ok: false; message: string } {
  if (raw === null) {
    return { ok: true, value: undefined };
  }
  if (typeof raw !== "string") {
    return { ok: false, message: REVIEW_DIMENSIONS_TYPE_VALIDATION_MESSAGE };
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: true, value: undefined };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { ok: false, message: REVIEW_DIMENSIONS_TYPE_VALIDATION_MESSAGE };
  }
  return parseReviewDimensionsPayload(parsed);
}

export function hasReviewDimensions(
  value: ReviewDimensions | null | undefined,
): boolean {
  if (!value) return false;
  return REVIEW_DIMENSIONS.some(
    (key) => typeof value[key] === "number" && isQuarterStarRating(value[key]),
  );
}

export function countReviewDimensions(
  value: ReviewDimensions | null | undefined,
): number {
  if (!value) return 0;
  let count = 0;
  for (const key of REVIEW_DIMENSIONS) {
    if (typeof value[key] === "number" && isQuarterStarRating(value[key])) {
      count += 1;
    }
  }
  return count;
}

export function formatReviewDimensionScore(score: number): string {
  return Number.isInteger(score) ? `${score}` : `${score}`;
}

export function areReviewDimensionsEqual(
  left: ReviewDimensions | null | undefined,
  right: ReviewDimensions | null | undefined,
): boolean {
  const normalizedLeft = normalizeReviewDimensions(left);
  const normalizedRight = normalizeReviewDimensions(right);
  return REVIEW_DIMENSIONS.every(
    (key) => normalizedLeft[key] === normalizedRight[key],
  );
}
