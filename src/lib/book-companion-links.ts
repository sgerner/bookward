export type BookCompanionLink = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  title: string;
  url: string;
  note: string;
  created_at?: string;
  updated_at?: string;
};

export type BookCompanionLinkInput = {
  title: string;
  url: string;
  note: string;
};

export type BookCompanionLinkPatchInput = {
  title?: string;
  url?: string;
  note?: string;
};

export const MAX_COMPANION_LINK_TITLE_LENGTH = 200;
export const MAX_COMPANION_LINK_URL_LENGTH = 2000;
export const MAX_COMPANION_LINK_NOTE_LENGTH = 500;

export const COMPANION_LINK_TITLE_VALIDATION_MESSAGE =
  "Enter a link title (for example, Author interview or Reading guide).";
export const COMPANION_LINK_URL_VALIDATION_MESSAGE =
  "Enter a valid http:// or https:// URL.";

const ALLOWED_PROTOCOLS = new Set(["http:", "https:"]);
const HTTP_AUTHORITY_PREFIX_RE = /^https?:\/\/[^/\s]+/i;

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

export function isValidCompanionLinkUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const cleaned = value.trim();
  if (!cleaned || cleaned.length > MAX_COMPANION_LINK_URL_LENGTH) {
    return false;
  }
  if (!HTTP_AUTHORITY_PREFIX_RE.test(cleaned)) {
    return false;
  }
  for (let idx = 0; idx < cleaned.length; idx += 1) {
    const code = cleaned.charCodeAt(idx);
    if (code <= 32) {
      return false;
    }
  }
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return false;
  }
  return ALLOWED_PROTOCOLS.has(parsed.protocol.toLowerCase()) && Boolean(parsed.hostname);
}

export function normalizeBookCompanionLink(value: unknown): BookCompanionLink | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const title =
    typeof record.title === "string" ? collapseWhitespace(record.title) : "";
  const url = typeof record.url === "string" ? record.url.trim() : "";
  if (!title || !isValidCompanionLinkUrl(url)) {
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
  const note =
    typeof record.note === "string" ? collapseWhitespace(record.note) : "";
  return {
    id,
    candidate_id: candidateId,
    read_id: readId,
    title,
    url,
    note,
    ...(typeof record.created_at === "string"
      ? { created_at: record.created_at }
      : {}),
    ...(typeof record.updated_at === "string"
      ? { updated_at: record.updated_at }
      : {}),
  };
}

export function normalizeBookCompanionLinks(value: unknown): BookCompanionLink[] {
  if (!Array.isArray(value)) return [];
  const result: BookCompanionLink[] = [];
  for (const item of value) {
    const normalized = normalizeBookCompanionLink(item);
    if (normalized) {
      result.push(normalized);
    }
  }
  return result;
}

export function parseBookCompanionLinkPayload(
  raw: unknown,
): { ok: true; value: BookCompanionLinkInput } | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  if (typeof record.title !== "string") {
    return { ok: false, message: COMPANION_LINK_TITLE_VALIDATION_MESSAGE };
  }
  const title = collapseWhitespace(record.title);
  if (!title) {
    return { ok: false, message: COMPANION_LINK_TITLE_VALIDATION_MESSAGE };
  }
  if (title.length > MAX_COMPANION_LINK_TITLE_LENGTH) {
    return {
      ok: false,
      message: `Link title must be ${MAX_COMPANION_LINK_TITLE_LENGTH} characters or fewer.`,
    };
  }

  if (typeof record.url !== "string") {
    return { ok: false, message: COMPANION_LINK_URL_VALIDATION_MESSAGE };
  }
  const url = record.url.trim();
  if (url.length > MAX_COMPANION_LINK_URL_LENGTH) {
    return {
      ok: false,
      message: `URL must be ${MAX_COMPANION_LINK_URL_LENGTH} characters or fewer.`,
    };
  }
  if (!isValidCompanionLinkUrl(url)) {
    return { ok: false, message: COMPANION_LINK_URL_VALIDATION_MESSAGE };
  }

  let note = "";
  if (record.note !== undefined && record.note !== null) {
    if (typeof record.note !== "string") {
      return { ok: false, message: "Note must be text." };
    }
    note = collapseWhitespace(record.note);
    if (note.length > MAX_COMPANION_LINK_NOTE_LENGTH) {
      return {
        ok: false,
        message: `Note must be ${MAX_COMPANION_LINK_NOTE_LENGTH} characters or fewer.`,
      };
    }
  }

  return {
    ok: true,
    value: {
      title,
      url,
      note,
    },
  };
}

export function parseBookCompanionLinkPatchPayload(
  raw: unknown,
):
  | { ok: true; value: BookCompanionLinkPatchInput }
  | { ok: false; message: string } {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { ok: false, message: "Send a valid JSON request body." };
  }
  const record = raw as Record<string, unknown>;
  const patch: BookCompanionLinkPatchInput = {};

  if (record.title !== undefined) {
    if (typeof record.title !== "string") {
      return { ok: false, message: COMPANION_LINK_TITLE_VALIDATION_MESSAGE };
    }
    const title = collapseWhitespace(record.title);
    if (!title) {
      return { ok: false, message: COMPANION_LINK_TITLE_VALIDATION_MESSAGE };
    }
    if (title.length > MAX_COMPANION_LINK_TITLE_LENGTH) {
      return {
        ok: false,
        message: `Link title must be ${MAX_COMPANION_LINK_TITLE_LENGTH} characters or fewer.`,
      };
    }
    patch.title = title;
  }

  if (record.url !== undefined) {
    if (typeof record.url !== "string") {
      return { ok: false, message: COMPANION_LINK_URL_VALIDATION_MESSAGE };
    }
    const url = record.url.trim();
    if (url.length > MAX_COMPANION_LINK_URL_LENGTH) {
      return {
        ok: false,
        message: `URL must be ${MAX_COMPANION_LINK_URL_LENGTH} characters or fewer.`,
      };
    }
    if (!isValidCompanionLinkUrl(url)) {
      return { ok: false, message: COMPANION_LINK_URL_VALIDATION_MESSAGE };
    }
    patch.url = url;
  }

  if (record.note !== undefined) {
    if (record.note === null) {
      patch.note = "";
    } else if (typeof record.note !== "string") {
      return { ok: false, message: "Note must be text." };
    } else {
      const note = collapseWhitespace(record.note);
      if (note.length > MAX_COMPANION_LINK_NOTE_LENGTH) {
        return {
          ok: false,
          message: `Note must be ${MAX_COMPANION_LINK_NOTE_LENGTH} characters or fewer.`,
        };
      }
      patch.note = note;
    }
  }

  if (
    patch.title === undefined &&
    patch.url === undefined &&
    patch.note === undefined
  ) {
    return { ok: false, message: "Provide at least one field to update." };
  }

  return { ok: true, value: patch };
}
