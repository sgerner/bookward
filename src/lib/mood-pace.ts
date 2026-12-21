export const VALID_PACES = ["slow", "medium", "fast"] as const;

export type BookPace = (typeof VALID_PACES)[number];
export type BookPaceFilter = "" | BookPace;

export const VALID_MOODS = [
  "adventurous",
  "challenging",
  "dark",
  "emotional",
  "funny",
  "hopeful",
  "informative",
  "inspiring",
  "lighthearted",
  "mysterious",
  "reflective",
  "relaxing",
  "sad",
  "tense",
] as const;

export type BookMood = (typeof VALID_MOODS)[number];

const VALID_PACE_SET = new Set<string>(VALID_PACES);
const VALID_MOOD_SET = new Set<string>(VALID_MOODS);
const MOOD_ORDER = new Map<string, number>(
  VALID_MOODS.map((slug, index) => [slug, index]),
);

export const PACE_VALIDATION_MESSAGE =
  "pace must be 'slow', 'medium', 'fast', or null.";

export const MOODS_TYPE_VALIDATION_MESSAGE =
  "moods must be a list of canonical mood strings.";

export const MOODS_VALUE_VALIDATION_MESSAGE = `moods must only contain canonical mood slugs: ${VALID_MOODS.join(", ")}.`;

export const PACE_OPTIONS: ReadonlyArray<{
  value: BookPace;
  label: string;
}> = [
  { value: "slow", label: "Slow" },
  { value: "medium", label: "Medium" },
  { value: "fast", label: "Fast" },
];

export const MOOD_OPTIONS: ReadonlyArray<{
  value: BookMood;
  label: string;
}> = [
  { value: "adventurous", label: "Adventurous" },
  { value: "challenging", label: "Challenging" },
  { value: "dark", label: "Dark" },
  { value: "emotional", label: "Emotional" },
  { value: "funny", label: "Funny" },
  { value: "hopeful", label: "Hopeful" },
  { value: "informative", label: "Informative" },
  { value: "inspiring", label: "Inspiring" },
  { value: "lighthearted", label: "Lighthearted" },
  { value: "mysterious", label: "Mysterious" },
  { value: "reflective", label: "Reflective" },
  { value: "relaxing", label: "Relaxing" },
  { value: "sad", label: "Sad" },
  { value: "tense", label: "Tense" },
];

const MOOD_LABELS = new Map<BookMood, string>(
  MOOD_OPTIONS.map((option) => [option.value, option.label]),
);

export function normalizePace(value: unknown): BookPace | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (VALID_PACE_SET.has(cleaned)) {
    return cleaned as BookPace;
  }
  return null;
}

export function normalizePaceFilter(value: unknown): BookPaceFilter {
  return normalizePace(value) ?? "";
}

export function formatPaceLabel(value: BookPace | null | undefined): string {
  switch (value) {
    case "slow":
      return "Slow";
    case "medium":
      return "Medium";
    case "fast":
      return "Fast";
    default:
      return "";
  }
}

export function normalizeMoods(values: unknown): BookMood[] {
  if (!Array.isArray(values)) return [];
  const found = new Set<BookMood>();
  for (const item of values) {
    if (typeof item !== "string") continue;
    const cleaned = item.trim().toLowerCase();
    if (VALID_MOOD_SET.has(cleaned)) {
      found.add(cleaned as BookMood);
    }
  }
  return [...found].sort(
    (left, right) => (MOOD_ORDER.get(left) ?? 0) - (MOOD_ORDER.get(right) ?? 0),
  );
}

export function formatMoodLabel(value: BookMood | string | null | undefined): string {
  if (typeof value !== "string") return "";
  const normalized = value.trim().toLowerCase() as BookMood;
  return MOOD_LABELS.get(normalized) ?? "";
}

export function parsePacePayload(
  value: unknown,
): { ok: true; value: BookPace | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: PACE_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  const normalized = normalizePace(cleaned);
  if (!normalized) {
    return { ok: false, message: PACE_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseMoodsPayload(
  value: unknown,
): { ok: true; value: BookMood[] } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: [] };
  }
  if (!Array.isArray(value)) {
    return { ok: false, message: MOODS_TYPE_VALIDATION_MESSAGE };
  }
  const found = new Set<BookMood>();
  for (const item of value) {
    if (typeof item !== "string") {
      return { ok: false, message: MOODS_TYPE_VALIDATION_MESSAGE };
    }
    const cleaned = item.trim().toLowerCase();
    if (!cleaned || !VALID_MOOD_SET.has(cleaned)) {
      return { ok: false, message: MOODS_VALUE_VALIDATION_MESSAGE };
    }
    found.add(cleaned as BookMood);
  }
  return {
    ok: true,
    value: [...found].sort(
      (left, right) => (MOOD_ORDER.get(left) ?? 0) - (MOOD_ORDER.get(right) ?? 0),
    ),
  };
}

export function matchesMoodsAndPaceFilter(
  item: {
    moods?: readonly string[] | null;
    pace?: string | null;
  },
  selectedMoods: readonly BookMood[],
  selectedPace: BookPaceFilter,
): boolean {
  if (selectedPace && normalizePace(item.pace) !== selectedPace) {
    return false;
  }
  if (selectedMoods.length > 0) {
    const itemMoods = new Set(normalizeMoods(item.moods));
    for (const mood of selectedMoods) {
      if (!itemMoods.has(mood)) {
        return false;
      }
    }
  }
  return true;
}

export type BookMoodPaceMetadata = {
  moods: BookMood[];
  pace: BookPace | null;
};
