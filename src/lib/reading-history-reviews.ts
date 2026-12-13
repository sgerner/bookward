export const MAX_READ_REVIEW_LENGTH = 10_000;

export const REVIEW_TYPE_VALIDATION_MESSAGE =
  "Personal review must be a string or null.";

export const REVIEW_LENGTH_VALIDATION_MESSAGE =
  "Personal review must be 10,000 characters or fewer.";

export const MAX_CANDIDATE_NOTE_LENGTH = MAX_READ_REVIEW_LENGTH;

export const CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE =
  "Personal note must be a string or null.";

export const CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE =
  "Personal note must be 10,000 characters or fewer.";

export const CANDIDATE_ID_VALIDATION_MESSAGE = "Choose a valid book.";

export function normalizeReadReview(value: string): string {
  return value.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
}

export const normalizeCandidateNote = normalizeReadReview;

export function parseCandidateId(
  raw: unknown,
): { ok: true; value: number } | { ok: false; message: string } {
  if (typeof raw === "number") {
    if (Number.isSafeInteger(raw) && raw > 0) {
      return { ok: true, value: raw };
    }
    return { ok: false, message: CANDIDATE_ID_VALIDATION_MESSAGE };
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (/^[1-9]\d*$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (Number.isSafeInteger(parsed) && parsed > 0) {
        return { ok: true, value: parsed };
      }
    }
  }
  return { ok: false, message: CANDIDATE_ID_VALIDATION_MESSAGE };
}

export function parseCandidateNotePayload(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE };
  }
  const normalized = normalizeCandidateNote(value);
  if (normalized.length > MAX_CANDIDATE_NOTE_LENGTH) {
    return { ok: false, message: CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseReadReviewPayload(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: REVIEW_TYPE_VALIDATION_MESSAGE };
  }
  const normalized = normalizeReadReview(value);
  if (normalized.length > MAX_READ_REVIEW_LENGTH) {
    return { ok: false, message: REVIEW_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseReadReviewFormValue(
  value: FormDataEntryValue | null,
): { ok: true; value: string | undefined } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: undefined };
  }
  if (typeof value !== "string") {
    return { ok: false, message: REVIEW_TYPE_VALIDATION_MESSAGE };
  }
  const normalized = normalizeReadReview(value);
  if (normalized.length > MAX_READ_REVIEW_LENGTH) {
    return { ok: false, message: REVIEW_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalized ? normalized : undefined };
}
