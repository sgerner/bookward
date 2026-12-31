export const MAX_PUBLISHER_LENGTH = 300;
export const MAX_IMPRINT_LENGTH = 300;

export const PUBLISHER_TYPE_VALIDATION_MESSAGE =
  "publisher must be a string or null.";
export const PUBLISHER_LENGTH_VALIDATION_MESSAGE = `publisher must be ${MAX_PUBLISHER_LENGTH} characters or fewer.`;
export const IMPRINT_TYPE_VALIDATION_MESSAGE =
  "imprint must be a string or null.";
export const IMPRINT_LENGTH_VALIDATION_MESSAGE = `imprint must be ${MAX_IMPRINT_LENGTH} characters or fewer.`;

// eslint-disable-next-line no-control-regex
const CONTROL_CHAR_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;

function cleanText(raw: string): string {
  return raw
    .replace(CONTROL_CHAR_RE, "")
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
}

export function normalizePublisher(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleaned = cleanText(raw);
  if (!cleaned) return null;
  if (cleaned.length > MAX_PUBLISHER_LENGTH) {
    return cleaned.slice(0, MAX_PUBLISHER_LENGTH).trimEnd() || null;
  }
  return cleaned;
}

export function parsePublisherPayload(
  raw: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (raw === null) return { ok: true, value: null };
  if (typeof raw !== "string") {
    return { ok: false, message: PUBLISHER_TYPE_VALIDATION_MESSAGE };
  }
  const cleaned = cleanText(raw);
  if (!cleaned) return { ok: true, value: null };
  if (cleaned.length > MAX_PUBLISHER_LENGTH) {
    return { ok: false, message: PUBLISHER_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned };
}

export function normalizeImprint(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const cleaned = cleanText(raw);
  if (!cleaned) return null;
  if (cleaned.length > MAX_IMPRINT_LENGTH) {
    return cleaned.slice(0, MAX_IMPRINT_LENGTH).trimEnd() || null;
  }
  return cleaned;
}

export function parseImprintPayload(
  raw: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (raw === null) return { ok: true, value: null };
  if (typeof raw !== "string") {
    return { ok: false, message: IMPRINT_TYPE_VALIDATION_MESSAGE };
  }
  const cleaned = cleanText(raw);
  if (!cleaned) return { ok: true, value: null };
  if (cleaned.length > MAX_IMPRINT_LENGTH) {
    return { ok: false, message: IMPRINT_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: cleaned };
}
