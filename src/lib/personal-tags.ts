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

export type PersonalTagFilterSelection = {
  tags: string[];
  excludeTags: string[];
};

export function normalizePersonalTagFilterLists(
  includedTags: readonly string[] | string | null | undefined,
  excludedTags?: readonly string[] | null | undefined,
): PersonalTagFilterSelection {
  const rawIncluded =
    typeof includedTags === "string"
      ? [includedTags]
      : Array.isArray(includedTags)
        ? includedTags
        : [];
  const tags = normalizePersonalTags(rawIncluded);
  const includedKeys = new Set(tags.map((tag) => tag.toLowerCase()));
  const excludeTags = normalizePersonalTags(excludedTags ?? []).filter(
    (tag) => !includedKeys.has(tag.toLowerCase()),
  );
  return { tags, excludeTags };
}

export function matchesPersonalTagFilters(
  bookTags: readonly string[] | undefined | null,
  filter: {
    tags?: readonly string[] | string | null;
    excludeTags?: readonly string[] | null;
  },
): boolean {
  const { tags, excludeTags } = normalizePersonalTagFilterLists(
    filter.tags,
    filter.excludeTags,
  );
  if (tags.length === 0 && excludeTags.length === 0) {
    return true;
  }
  const bookTagKeys = new Set(
    normalizePersonalTags(bookTags ?? []).map((tag) => tag.toLowerCase()),
  );
  for (const required of tags) {
    if (!bookTagKeys.has(required.toLowerCase())) {
      return false;
    }
  }
  for (const excluded of excludeTags) {
    if (bookTagKeys.has(excluded.toLowerCase())) {
      return false;
    }
  }
  return true;
}

export function addIncludedTagFilter(
  currentTags: readonly string[] | null | undefined,
  currentExcludeTags: readonly string[] | null | undefined,
  rawTag: string,
): PersonalTagFilterSelection {
  const cleaned = normalizePersonalTag(rawTag);
  const normalized = normalizePersonalTagFilterLists(
    currentTags,
    currentExcludeTags,
  );
  if (!cleaned) return normalized;
  const key = cleaned.toLowerCase();
  const nextExclude = normalized.excludeTags.filter(
    (tag) => tag.toLowerCase() !== key,
  );
  const nextTags = normalizePersonalTags([...normalized.tags, cleaned]);
  return { tags: nextTags, excludeTags: nextExclude };
}

export function addExcludedTagFilter(
  currentTags: readonly string[] | null | undefined,
  currentExcludeTags: readonly string[] | null | undefined,
  rawTag: string,
): PersonalTagFilterSelection {
  const cleaned = normalizePersonalTag(rawTag);
  const normalized = normalizePersonalTagFilterLists(
    currentTags,
    currentExcludeTags,
  );
  if (!cleaned) return normalized;
  const key = cleaned.toLowerCase();
  const nextTags = normalized.tags.filter((tag) => tag.toLowerCase() !== key);
  const nextExclude = normalizePersonalTags([
    ...normalized.excludeTags,
    cleaned,
  ]);
  return { tags: nextTags, excludeTags: nextExclude };
}

export function arePersonalTagListsEqual(
  left: readonly string[] | null | undefined,
  right: readonly string[] | null | undefined,
): boolean {
  const a = normalizePersonalTags(left ?? []);
  const b = normalizePersonalTags(right ?? []);
  if (a.length !== b.length) return false;
  for (let idx = 0; idx < a.length; idx += 1) {
    if (a[idx].toLowerCase() !== b[idx].toLowerCase()) {
      return false;
    }
  }
  return true;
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

export type PersonalTagSummary = {
  tag: string;
  read_count: number;
  shortlist_count: number;
  total_count: number;
  preset_count: number;
  smart_list_count: number;
};

export type TagRenameResult = {
  from_tag: string;
  to_tag: string;
  merged: boolean;
  updated_reads: number;
  updated_candidates: number;
  updated_shortlist: number;
  updated_presets: number;
  updated_smart_lists: number;
  saved_filter_presets: unknown[];
  tags: PersonalTagSummary[];
};

export type TagDeleteResult = {
  tag: string;
  updated_reads: number;
  updated_candidates: number;
  updated_shortlist: number;
  updated_presets: number;
  updated_smart_lists: number;
  saved_filter_presets: unknown[];
  tags: PersonalTagSummary[];
};

export function parseSinglePersonalTagPayload(
  value: unknown,
  emptyMessage: string,
): { ok: true; value: string } | { ok: false; message: string } {
  if (typeof value !== "string") {
    return { ok: false, message: emptyMessage };
  }
  const parsed = parsePersonalTagsPayload([value]);
  if (!parsed.ok) {
    return parsed;
  }
  const cleaned = parsed.value[0] ?? "";
  if (!cleaned) {
    return { ok: false, message: emptyMessage };
  }
  return { ok: true, value: cleaned };
}

export function normalizePersonalTagSummaries(
  raw: unknown,
): PersonalTagSummary[] {
  if (!Array.isArray(raw)) return [];
  const results: PersonalTagSummary[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    const record = item as Record<string, unknown>;
    const tag =
      typeof record.tag === "string" ? normalizePersonalTag(record.tag) : "";
    if (!tag) continue;
    const readCount =
      typeof record.read_count === "number" && Number.isFinite(record.read_count)
        ? Math.max(0, Math.trunc(record.read_count))
        : 0;
    const shortlistCount =
      typeof record.shortlist_count === "number" &&
      Number.isFinite(record.shortlist_count)
        ? Math.max(0, Math.trunc(record.shortlist_count))
        : 0;
    const totalCount =
      typeof record.total_count === "number" &&
      Number.isFinite(record.total_count)
        ? Math.max(0, Math.trunc(record.total_count))
        : readCount + shortlistCount;
    const presetCount =
      typeof record.preset_count === "number" &&
      Number.isFinite(record.preset_count)
        ? Math.max(0, Math.trunc(record.preset_count))
        : 0;
    const smartListCount =
      typeof record.smart_list_count === "number" &&
      Number.isFinite(record.smart_list_count)
        ? Math.max(0, Math.trunc(record.smart_list_count))
        : 0;
    results.push({
      tag,
      read_count: readCount,
      shortlist_count: shortlistCount,
      total_count: totalCount,
      preset_count: presetCount,
      smart_list_count: smartListCount,
    });
  }
  return results;
}

export function replacePersonalTagInList(
  currentTags: readonly string[] | undefined | null,
  fromTag: string,
  toTag: string,
): string[] {
  const fromKey = normalizePersonalTag(fromTag).toLowerCase();
  const cleanedTo = normalizePersonalTag(toTag);
  if (!fromKey || !cleanedTo) {
    return normalizePersonalTags(currentTags ?? []);
  }
  const toKey = cleanedTo.toLowerCase();
  const replaced = (currentTags ?? []).map((raw) => {
    const cleaned = normalizePersonalTag(raw);
    const key = cleaned.toLowerCase();
    if (key === fromKey || key === toKey) {
      return cleanedTo;
    }
    return cleaned;
  });
  return normalizePersonalTags(replaced);
}
