import { normalizeAudioMinutes } from "./audio-duration.js";
import { normalizeBookFormat, type BookFormat } from "./book-format.js";

export const READING_SPEED_STORAGE_KEY = "bookward-reading-speed-v1";

export const DEFAULT_PAGES_PER_HOUR = 40;
export const MIN_PAGES_PER_HOUR = 5;
export const MAX_PAGES_PER_HOUR = 300;

export const DEFAULT_AUDIO_PLAYBACK_SPEED = 1.0;
export const MIN_AUDIO_PLAYBACK_SPEED = 0.5;
export const MAX_AUDIO_PLAYBACK_SPEED = 3.0;

export const AUDIO_PLAYBACK_SPEED_PRESETS = [
  0.5,
  0.75,
  1.0,
  1.25,
  1.5,
  1.75,
  2.0,
  2.5,
  3.0,
] as const;

export type ReadingSpeedPreferences = {
  pagesPerHour: number;
  audioPlaybackSpeed: number;
};

export const DEFAULT_READING_SPEED_PREFERENCES: Readonly<ReadingSpeedPreferences> =
  Object.freeze({
    pagesPerHour: DEFAULT_PAGES_PER_HOUR,
    audioPlaybackSpeed: DEFAULT_AUDIO_PLAYBACK_SPEED,
  });

export type ReadingTimeBookInput = {
  page_count?: number | null;
  audio_minutes?: number | null;
  book_format?: BookFormat | string | null;
};

export type BookTimeEstimate = {
  readingMinutes: number | null;
  listeningMinutes: number | null;
  effectiveMinutes: number | null;
  effectiveSource: "reading" | "listening" | null;
};

export type ShortlistTimeBudgetKey =
  | "under_4h"
  | "4_to_8h"
  | "8_to_15h"
  | "over_15h"
  | "unknown";

export type ShortlistTimeBudgetFilter = "" | ShortlistTimeBudgetKey;

export type ShortlistTimeBudgetDefinition = {
  readonly key: ShortlistTimeBudgetKey;
  readonly label: string;
};

export const SHORTLIST_TIME_BUDGET_DEFINITIONS: readonly ShortlistTimeBudgetDefinition[] =
  [
    { key: "under_4h", label: "Under 4h" },
    { key: "4_to_8h", label: "4–8h" },
    { key: "8_to_15h", label: "8–15h" },
    { key: "over_15h", label: "15h+" },
    { key: "unknown", label: "Unknown" },
  ] as const;

const TIME_BUDGET_LABELS = new Map<ShortlistTimeBudgetKey, string>(
  SHORTLIST_TIME_BUDGET_DEFINITIONS.map((def) => [def.key, def.label]),
);

const UNDER_4H_LIMIT_MINUTES = 240;
const FOUR_TO_8H_LIMIT_MINUTES = 480;
const EIGHT_TO_15H_LIMIT_MINUTES = 900;

function toFiniteNumber(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return null;
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function normalizePagesPerHour(value: unknown): number {
  const numeric = toFiniteNumber(value);
  if (numeric === null) return DEFAULT_PAGES_PER_HOUR;
  const clamped = Math.min(
    MAX_PAGES_PER_HOUR,
    Math.max(MIN_PAGES_PER_HOUR, numeric),
  );
  return Math.round(clamped);
}

export function normalizeAudioPlaybackSpeed(value: unknown): number {
  const numeric = toFiniteNumber(value);
  if (numeric === null) return DEFAULT_AUDIO_PLAYBACK_SPEED;
  const clamped = Math.min(
    MAX_AUDIO_PLAYBACK_SPEED,
    Math.max(MIN_AUDIO_PLAYBACK_SPEED, numeric),
  );
  return Math.round(clamped * 100) / 100;
}

export function normalizeReadingSpeedPreferences(
  raw?: Partial<ReadingSpeedPreferences> | null,
): ReadingSpeedPreferences {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_READING_SPEED_PREFERENCES };
  }
  return {
    pagesPerHour: normalizePagesPerHour(raw.pagesPerHour),
    audioPlaybackSpeed: normalizeAudioPlaybackSpeed(raw.audioPlaybackSpeed),
  };
}

function getDefaultStorage(): Storage | null {
  try {
    if (typeof globalThis === "undefined" || !("localStorage" in globalThis)) {
      return null;
    }
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

export function loadReadingSpeedPreferences(
  storage?: Pick<Storage, "getItem"> | null,
): ReadingSpeedPreferences {
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (!target) return { ...DEFAULT_READING_SPEED_PREFERENCES };
    const raw = target.getItem(READING_SPEED_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_READING_SPEED_PREFERENCES };
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ...DEFAULT_READING_SPEED_PREFERENCES };
    }
    return normalizeReadingSpeedPreferences(
      parsed as Partial<ReadingSpeedPreferences>,
    );
  } catch {
    return { ...DEFAULT_READING_SPEED_PREFERENCES };
  }
}

export function saveReadingSpeedPreferences(
  prefs: Partial<ReadingSpeedPreferences>,
  storage?: Pick<Storage, "setItem"> | null,
): ReadingSpeedPreferences {
  const normalized = normalizeReadingSpeedPreferences(prefs);
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (target) {
      target.setItem(READING_SPEED_STORAGE_KEY, JSON.stringify(normalized));
    }
  } catch {
    // Ignore storage quota / private-browsing / SSR errors.
  }
  return normalized;
}

export function resetReadingSpeedPreferences(
  storage?: Pick<Storage, "removeItem"> | null,
): ReadingSpeedPreferences {
  try {
    const target = storage === undefined ? getDefaultStorage() : storage;
    if (target) {
      target.removeItem(READING_SPEED_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors.
  }
  return { ...DEFAULT_READING_SPEED_PREFERENCES };
}

function normalizePositivePageCount(
  pageCount: number | null | undefined,
): number | null {
  if (
    typeof pageCount !== "number" ||
    !Number.isFinite(pageCount) ||
    pageCount <= 0
  ) {
    return null;
  }
  return Math.round(pageCount);
}

export function estimateReadingMinutes(
  pageCount: number | null | undefined,
  pagesPerHour: number = DEFAULT_PAGES_PER_HOUR,
): number | null {
  const validPages = normalizePositivePageCount(pageCount);
  if (validPages === null) return null;
  const speed = normalizePagesPerHour(pagesPerHour);
  return Math.max(1, Math.round((validPages / speed) * 60));
}

export function estimateListeningMinutes(
  audioMinutes: number | null | undefined,
  playbackSpeed: number = DEFAULT_AUDIO_PLAYBACK_SPEED,
): number | null {
  const validAudio = normalizeAudioMinutes(audioMinutes);
  if (validAudio === null) return null;
  const speed = normalizeAudioPlaybackSpeed(playbackSpeed);
  return Math.max(1, Math.round(validAudio / speed));
}

export function estimateBookFinishTime(
  book: ReadingTimeBookInput,
  prefs?: Partial<ReadingSpeedPreferences> | null,
): BookTimeEstimate {
  const normalized = normalizeReadingSpeedPreferences(prefs);
  const readingMinutes = estimateReadingMinutes(
    book.page_count,
    normalized.pagesPerHour,
  );
  const listeningMinutes = estimateListeningMinutes(
    book.audio_minutes,
    normalized.audioPlaybackSpeed,
  );
  const format = normalizeBookFormat(book.book_format);

  if (format === "audiobook") {
    if (listeningMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: listeningMinutes,
        effectiveSource: "listening",
      };
    }
    if (readingMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: readingMinutes,
        effectiveSource: "reading",
      };
    }
  } else if (format === "print" || format === "ebook") {
    if (readingMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: readingMinutes,
        effectiveSource: "reading",
      };
    }
    if (listeningMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: listeningMinutes,
        effectiveSource: "listening",
      };
    }
  } else {
    if (readingMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: readingMinutes,
        effectiveSource: "reading",
      };
    }
    if (listeningMinutes !== null) {
      return {
        readingMinutes,
        listeningMinutes,
        effectiveMinutes: listeningMinutes,
        effectiveSource: "listening",
      };
    }
  }

  return {
    readingMinutes: null,
    listeningMinutes: null,
    effectiveMinutes: null,
    effectiveSource: null,
  };
}

export function formatEstimatedDuration(
  minutes: number | null | undefined,
): string {
  if (
    typeof minutes !== "number" ||
    !Number.isFinite(minutes) ||
    minutes <= 0
  ) {
    return "";
  }
  const rounded = Math.max(1, Math.round(minutes));
  const hours = Math.floor(rounded / 60);
  const mins = rounded % 60;
  if (hours > 0 && mins > 0) return `${hours}h ${mins}m`;
  if (hours > 0) return `${hours}h`;
  return `${mins}m`;
}

export function formatPlaybackSpeed(speed: number): string {
  const normalized = normalizeAudioPlaybackSpeed(speed);
  return `${normalized % 1 === 0 ? normalized.toFixed(1) : Number(normalized.toFixed(2))}x`;
}

export function classifyTimeBudgetBucket(
  effectiveMinutes: number | null | undefined,
): ShortlistTimeBudgetKey {
  if (
    typeof effectiveMinutes !== "number" ||
    !Number.isFinite(effectiveMinutes) ||
    effectiveMinutes <= 0
  ) {
    return "unknown";
  }
  if (effectiveMinutes < UNDER_4H_LIMIT_MINUTES) return "under_4h";
  if (effectiveMinutes < FOUR_TO_8H_LIMIT_MINUTES) return "4_to_8h";
  if (effectiveMinutes < EIGHT_TO_15H_LIMIT_MINUTES) return "8_to_15h";
  return "over_15h";
}

export function matchesTimeBudgetBucket(
  book: ReadingTimeBookInput,
  bucket: ShortlistTimeBudgetFilter,
  prefs?: Partial<ReadingSpeedPreferences> | null,
): boolean {
  if (!bucket) return true;
  const estimate = estimateBookFinishTime(book, prefs);
  return classifyTimeBudgetBucket(estimate.effectiveMinutes) === bucket;
}

export function formatTimeBudgetBucketLabel(
  bucket: ShortlistTimeBudgetFilter,
): string {
  if (!bucket) return "";
  return TIME_BUDGET_LABELS.get(bucket) ?? "";
}
