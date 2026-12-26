export const VALID_PACES = ["slow", "medium", "fast"] as const;

export type BookPace = (typeof VALID_PACES)[number];
export type BookPaceFilter = "" | BookPace;

export const VALID_MOOD_STRICTNESS = ["flexible", "balanced", "exact"] as const;
export type MoodStrictness = (typeof VALID_MOOD_STRICTNESS)[number];
export const DEFAULT_MOOD_STRICTNESS: MoodStrictness = "flexible";

export const MOOD_STRICTNESS_OPTIONS: ReadonlyArray<{
  value: MoodStrictness;
  label: string;
  description: string;
}> = [
  {
    value: "flexible",
    label: "Flexible",
    description: "Ranks close matches first without hiding other books",
  },
  {
    value: "balanced",
    label: "Balanced",
    description: "Keeps partial matches and ranks strongest overlap first",
  },
  {
    value: "exact",
    label: "Exact",
    description: "Requires every selected mood, pace, and length to match",
  },
];

const PACE_INDEX: Readonly<Record<BookPace, number>> = {
  slow: 0,
  medium: 1,
  fast: 2,
};

const VALID_MOOD_STRICTNESS_SET = new Set<string>(VALID_MOOD_STRICTNESS);
const SOFT_WEIGHT_MOOD = 0.5;
const SOFT_WEIGHT_PACE = 0.25;
const SOFT_WEIGHT_LENGTH = 0.25;
const SOFT_LENGTH_SCALE_PAGES = 100;
const BALANCED_MIN_LENGTH_SCORE = 0.5;

export const MOOD_STRICTNESS_VALIDATION_MESSAGE =
  "mood_strictness must be 'flexible', 'balanced', or 'exact'.";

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

export function normalizeMoodStrictness(value: unknown): MoodStrictness {
  if (typeof value !== "string") return DEFAULT_MOOD_STRICTNESS;
  const cleaned = value.trim().toLowerCase();
  if (VALID_MOOD_STRICTNESS_SET.has(cleaned)) {
    return cleaned as MoodStrictness;
  }
  return DEFAULT_MOOD_STRICTNESS;
}

export function moodStrictnessToSliderValue(strictness: MoodStrictness): number {
  switch (strictness) {
    case "balanced":
      return 1;
    case "exact":
      return 2;
    default:
      return 0;
  }
}

export function sliderValueToMoodStrictness(value: number): MoodStrictness {
  if (value >= 2) return "exact";
  if (value >= 1) return "balanced";
  return "flexible";
}

function parsePositivePageCount(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value >= 1 ? value : null;
  }
  if (typeof value === "string") {
    const cleaned = value.trim();
    if (/^\d+$/.test(cleaned)) {
      const parsed = Number(cleaned);
      return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null;
    }
  }
  return null;
}

function normalizeLengthBucket(value: unknown): "short" | "medium" | "long" | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (cleaned === "short" || cleaned === "medium" || cleaned === "long") {
    return cleaned;
  }
  return null;
}

function scoreLengthProximity(
  pageCount: unknown,
  lengthBucket: "short" | "medium" | "long",
): { score: number; matched: boolean } {
  const pages = parsePositivePageCount(pageCount);
  if (pages === null) {
    return { score: 0, matched: false };
  }
  let distance = 0;
  if (lengthBucket === "short") {
    if (pages >= 1 && pages <= 299) {
      return { score: 1, matched: true };
    }
    distance = pages - 299;
  } else if (lengthBucket === "medium") {
    if (pages >= 300 && pages <= 499) {
      return { score: 1, matched: true };
    }
    distance = pages < 300 ? 300 - pages : pages - 499;
  } else {
    if (pages >= 500) {
      return { score: 1, matched: true };
    }
    distance = 500 - pages;
  }
  return {
    score: SOFT_LENGTH_SCALE_PAGES / (SOFT_LENGTH_SCALE_PAGES + distance),
    matched: false,
  };
}

export type SoftMoodPaceScore = {
  score: number;
  moodScore: number | null;
  paceScore: number | null;
  lengthScore: number | null;
  matchedMoods: BookMood[];
  paceMatched: boolean;
  lengthMatched: boolean;
  exactMatch: boolean;
  passesBalanced: boolean;
};

export function scoreMoodPaceLength(
  item: {
    moods?: readonly string[] | null;
    pace?: string | null;
    page_count?: number | string | null;
  },
  preferences: {
    moods?: readonly string[] | null;
    pace?: string | null;
    length?: string | null;
  },
): SoftMoodPaceScore {
  const selectedMoods = normalizeMoods(preferences.moods ?? []);
  const selectedPace = normalizePace(preferences.pace);
  const selectedLength = normalizeLengthBucket(preferences.length);

  if (selectedMoods.length === 0 && !selectedPace && !selectedLength) {
    return {
      score: 1,
      moodScore: null,
      paceScore: null,
      lengthScore: null,
      matchedMoods: [],
      paceMatched: true,
      lengthMatched: true,
      exactMatch: true,
      passesBalanced: true,
    };
  }

  let weightedSum = 0;
  let totalWeight = 0;

  let moodScore: number | null = null;
  let matchedMoods: BookMood[] = [];
  let moodExact = true;
  if (selectedMoods.length > 0) {
    const itemMoods = new Set(normalizeMoods(item.moods));
    matchedMoods = selectedMoods.filter((slug) => itemMoods.has(slug));
    moodScore = matchedMoods.length / selectedMoods.length;
    moodExact = matchedMoods.length === selectedMoods.length;
    weightedSum += SOFT_WEIGHT_MOOD * moodScore;
    totalWeight += SOFT_WEIGHT_MOOD;
  }

  let paceScore: number | null = null;
  let paceMatched = true;
  if (selectedPace) {
    const itemPace = normalizePace(item.pace);
    if (!itemPace) {
      paceScore = 0;
      paceMatched = false;
    } else {
      const distance = Math.abs(PACE_INDEX[itemPace] - PACE_INDEX[selectedPace]);
      if (distance === 0) {
        paceScore = 1;
        paceMatched = true;
      } else if (distance === 1) {
        paceScore = 0.5;
        paceMatched = false;
      } else {
        paceScore = 0;
        paceMatched = false;
      }
    }
    weightedSum += SOFT_WEIGHT_PACE * paceScore;
    totalWeight += SOFT_WEIGHT_PACE;
  }

  let lengthScore: number | null = null;
  let lengthMatched = true;
  if (selectedLength) {
    const proximity = scoreLengthProximity(item.page_count, selectedLength);
    lengthScore = proximity.score;
    lengthMatched = proximity.matched;
    weightedSum += SOFT_WEIGHT_LENGTH * lengthScore;
    totalWeight += SOFT_WEIGHT_LENGTH;
  }

  const score = totalWeight > 0 ? weightedSum / totalWeight : 1;
  const exactMatch = moodExact && paceMatched && lengthMatched;
  const passesBalanced =
    matchedMoods.length > 0 ||
    (paceScore !== null && paceScore > 0) ||
    (lengthScore !== null && lengthScore >= BALANCED_MIN_LENGTH_SCORE);

  return {
    score,
    moodScore,
    paceScore,
    lengthScore,
    matchedMoods,
    paceMatched,
    lengthMatched,
    exactMatch,
    passesBalanced,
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
