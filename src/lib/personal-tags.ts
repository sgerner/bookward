export const MAX_PERSONAL_TAGS = 20;
export const MAX_PERSONAL_TAG_LENGTH = 40;

export const PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE =
  "Personal tags must be a list of strings.";

export const PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE = `Use ${MAX_PERSONAL_TAGS} personal tags or fewer per book.`;

export const PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE = `Each personal tag must be ${MAX_PERSONAL_TAG_LENGTH} characters or fewer.`;

export const PERSONAL_TAG_EMPTY_VALIDATION_MESSAGE = "Enter a tag to add.";

export const PERSONAL_TAG_DUPLICATE_VALIDATION_MESSAGE =
  "That tag is already on this book.";

export function normalizePersonalTag(raw: string): string {
  return raw.replace(/\s+/g, " ").trim();
}

export function normalizePersonalTags(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const result: string[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (typeof item !== "string") continue;
    let cleaned = normalizePersonalTag(item);
    if (!cleaned) continue;
    if (cleaned.length > MAX_PERSONAL_TAG_LENGTH) {
      cleaned = cleaned.slice(0, MAX_PERSONAL_TAG_LENGTH).trimEnd();
      if (!cleaned) continue;
    }
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(cleaned);
    if (result.length >= MAX_PERSONAL_TAGS) break;
  }
  return result;
}

export function parsePersonalTagsPayload(
  value: unknown,
): { ok: true; value: string[] } | { ok: false; message: string } {
  if (!Array.isArray(value)) {
    return { ok: false, message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE };
  }
  const normalized: string[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") {
      return { ok: false, message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE };
    }
    const cleaned = normalizePersonalTag(item);
    if (!cleaned) continue;
    if (cleaned.length > MAX_PERSONAL_TAG_LENGTH) {
      return { ok: false, message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE };
    }
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    normalized.push(cleaned);
    if (normalized.length > MAX_PERSONAL_TAGS) {
      return { ok: false, message: PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE };
    }
  }
  return { ok: true, value: normalized };
}

export function collectUniqueTags(
  items: readonly { tags?: readonly string[] | null }[],
): string[] {
  const seen = new Map<string, string>();
  for (const item of items) {
    for (const raw of item.tags ?? []) {
      const cleaned = normalizePersonalTag(raw);
      if (!cleaned) continue;
      const key = cleaned.toLowerCase();
      if (!seen.has(key)) {
        seen.set(key, cleaned);
      }
    }
  }
  return [...seen.values()].sort((left, right) =>
    left.localeCompare(right, undefined, { sensitivity: "base" }),
  );
}

export function hasPersonalTag(
  tags: readonly string[] | undefined | null,
  targetTag: string,
): boolean {
  const target = normalizePersonalTag(targetTag).toLowerCase();
  if (!target) return true;
  return (tags ?? []).some(
    (tag) => normalizePersonalTag(tag).toLowerCase() === target,
  );
}

export function addPersonalTag(
  currentTags: readonly string[] | undefined | null,
  rawInput: string,
):
  | { ok: true; tags: string[]; added: string }
  | { ok: false; message: string } {
  const cleaned = normalizePersonalTag(rawInput);
  if (!cleaned) {
    return { ok: false, message: PERSONAL_TAG_EMPTY_VALIDATION_MESSAGE };
  }
  if (cleaned.length > MAX_PERSONAL_TAG_LENGTH) {
    return { ok: false, message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE };
  }
  const normalizedCurrent = normalizePersonalTags(currentTags ?? []);
  const key = cleaned.toLowerCase();
  if (normalizedCurrent.some((tag) => tag.toLowerCase() === key)) {
    return { ok: false, message: PERSONAL_TAG_DUPLICATE_VALIDATION_MESSAGE };
  }
  if (normalizedCurrent.length >= MAX_PERSONAL_TAGS) {
    return { ok: false, message: PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE };
  }
  return {
    ok: true,
    tags: [...normalizedCurrent, cleaned],
    added: cleaned,
  };
}

export function removePersonalTag(
  currentTags: readonly string[] | undefined | null,
  tagToRemove: string,
): string[] {
  const key = normalizePersonalTag(tagToRemove).toLowerCase();
  return normalizePersonalTags(currentTags ?? []).filter(
    (tag) => tag.toLowerCase() !== key,
  );
}
