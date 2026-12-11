export const MAX_READ_REVIEW_LENGTH = 10_000;

export const REVIEW_TYPE_VALIDATION_MESSAGE =
  "Personal review must be a string or null.";

export const REVIEW_LENGTH_VALIDATION_MESSAGE =
  "Personal review must be 10,000 characters or fewer.";

export function normalizeReadReview(value: string): string {
  return value.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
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
