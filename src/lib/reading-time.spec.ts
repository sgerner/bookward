import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_AUDIO_PLAYBACK_SPEED,
  DEFAULT_PAGES_PER_HOUR,
  DEFAULT_READING_SPEED_PREFERENCES,
  MAX_AUDIO_PLAYBACK_SPEED,
  MAX_PAGES_PER_HOUR,
  MIN_AUDIO_PLAYBACK_SPEED,
  MIN_PAGES_PER_HOUR,
  READING_SPEED_STORAGE_KEY,
  classifyTimeBudgetBucket,
  estimateBookFinishTime,
  estimateListeningMinutes,
  estimateReadingMinutes,
  formatEstimatedDuration,
  formatPlaybackSpeed,
  formatTimeBudgetBucketLabel,
  loadReadingSpeedPreferences,
  matchesTimeBudgetBucket,
  normalizeAudioPlaybackSpeed,
  normalizePagesPerHour,
  normalizeReadingSpeedPreferences,
  saveReadingSpeedPreferences,
} from "./reading-time.js";

function createMemoryStorage(initial: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(initial));
  return {
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    setItem(key: string, value: string) {
      store.set(key, value);
    },
    removeItem(key: string) {
      store.delete(key);
    },
    dump() {
      return Object.fromEntries(store.entries());
    },
  };
}

describe("reading-time validation and normalization", () => {
  it("defines default speeds and bounds", () => {
    expect(DEFAULT_PAGES_PER_HOUR).toBe(40);
    expect(MIN_PAGES_PER_HOUR).toBe(5);
    expect(MAX_PAGES_PER_HOUR).toBe(300);
    expect(DEFAULT_AUDIO_PLAYBACK_SPEED).toBe(1.0);
    expect(MIN_AUDIO_PLAYBACK_SPEED).toBe(0.5);
    expect(MAX_AUDIO_PLAYBACK_SPEED).toBe(3.0);
    expect(DEFAULT_READING_SPEED_PREFERENCES).toEqual({
      pagesPerHour: 40,
      audioPlaybackSpeed: 1.0,
    });
  });

  it("clamps and normalizes pages per hour and audio playback speed", () => {
    expect(normalizePagesPerHour(55)).toBe(55);
    expect(normalizePagesPerHour("65")).toBe(65);
    expect(normalizePagesPerHour(55.6)).toBe(56);
    expect(normalizePagesPerHour(1)).toBe(MIN_PAGES_PER_HOUR);
    expect(normalizePagesPerHour(-10)).toBe(MIN_PAGES_PER_HOUR);
    expect(normalizePagesPerHour(999)).toBe(MAX_PAGES_PER_HOUR);
    expect(normalizePagesPerHour("")).toBe(DEFAULT_PAGES_PER_HOUR);
    expect(normalizePagesPerHour("abc")).toBe(DEFAULT_PAGES_PER_HOUR);
    expect(normalizePagesPerHour(Number.NaN)).toBe(DEFAULT_PAGES_PER_HOUR);
    expect(normalizePagesPerHour(null)).toBe(DEFAULT_PAGES_PER_HOUR);

    expect(normalizeAudioPlaybackSpeed(1.5)).toBe(1.5);
    expect(normalizeAudioPlaybackSpeed("1.75")).toBe(1.75);
    expect(normalizeAudioPlaybackSpeed(1.3333)).toBe(1.33);
    expect(normalizeAudioPlaybackSpeed(0.1)).toBe(MIN_AUDIO_PLAYBACK_SPEED);
    expect(normalizeAudioPlaybackSpeed(5.5)).toBe(MAX_AUDIO_PLAYBACK_SPEED);
    expect(normalizeAudioPlaybackSpeed("bad")).toBe(
      DEFAULT_AUDIO_PLAYBACK_SPEED,
    );
    expect(normalizeAudioPlaybackSpeed(undefined)).toBe(
      DEFAULT_AUDIO_PLAYBACK_SPEED,
    );

    expect(normalizeReadingSpeedPreferences(null)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );
    expect(
      normalizeReadingSpeedPreferences({
        pagesPerHour: 60,
        audioPlaybackSpeed: 1.5,
      }),
    ).toEqual({ pagesPerHour: 60, audioPlaybackSpeed: 1.5 });
  });
});

describe("reading-time estimation and formatting", () => {
  it("computes personalized reading and listening minutes accurately", () => {
    expect(estimateReadingMinutes(240, 40)).toBe(360);
    expect(estimateReadingMinutes(240, 60)).toBe(240);
    expect(estimateReadingMinutes(272, 40)).toBe(408);
    expect(estimateReadingMinutes(0, 40)).toBeNull();
    expect(estimateReadingMinutes(-50, 40)).toBeNull();
    expect(estimateReadingMinutes(null, 40)).toBeNull();

    // 10h audiobook (600m) at 1.5x = 6h 40m (400m); at 2.0x = 5h (300m)
    expect(estimateListeningMinutes(600, 1.0)).toBe(600);
    expect(estimateListeningMinutes(600, 1.5)).toBe(400);
    expect(estimateListeningMinutes(600, 2.0)).toBe(300);
    expect(estimateListeningMinutes(null, 1.5)).toBeNull();
    expect(estimateListeningMinutes(0, 1.5)).toBeNull();
  });

  it("picks effective finish minutes based on format and available metadata", () => {
    const audiobookWithBoth = {
      page_count: 400,
      audio_minutes: 600,
      book_format: "audiobook" as const,
    };
    expect(
      estimateBookFinishTime(audiobookWithBoth, {
        pagesPerHour: 40,
        audioPlaybackSpeed: 1.5,
      }),
    ).toEqual({
      readingMinutes: 600,
      listeningMinutes: 400,
      effectiveMinutes: 400,
      effectiveSource: "listening",
    });

    const printWithBoth = {
      page_count: 400,
      audio_minutes: 600,
      book_format: "print" as const,
    };
    expect(
      estimateBookFinishTime(printWithBoth, {
        pagesPerHour: 50,
        audioPlaybackSpeed: 1.5,
      }),
    ).toEqual({
      readingMinutes: 480,
      listeningMinutes: 400,
      effectiveMinutes: 480,
      effectiveSource: "reading",
    });

    const audioOnly = {
      page_count: null,
      audio_minutes: 450,
      book_format: null,
    };
    expect(
      estimateBookFinishTime(audioOnly, {
        pagesPerHour: 40,
        audioPlaybackSpeed: 1.5,
      }),
    ).toEqual({
      readingMinutes: null,
      listeningMinutes: 300,
      effectiveMinutes: 300,
      effectiveSource: "listening",
    });

    const empty = { page_count: null, audio_minutes: null, book_format: null };
    expect(estimateBookFinishTime(empty)).toEqual({
      readingMinutes: null,
      listeningMinutes: null,
      effectiveMinutes: null,
      effectiveSource: null,
    });
  });

  it("formats durations, playback speeds, and time-budget buckets", () => {
    expect(formatEstimatedDuration(400)).toBe("6h 40m");
    expect(formatEstimatedDuration(300)).toBe("5h");
    expect(formatEstimatedDuration(45)).toBe("45m");
    expect(formatEstimatedDuration(0)).toBe("");
    expect(formatEstimatedDuration(null)).toBe("");

    expect(formatPlaybackSpeed(1)).toBe("1.0x");
    expect(formatPlaybackSpeed(1.25)).toBe("1.25x");
    expect(formatPlaybackSpeed(1.5)).toBe("1.5x");
    expect(formatPlaybackSpeed(1.75)).toBe("1.75x");
    expect(formatPlaybackSpeed(2)).toBe("2.0x");

    expect(classifyTimeBudgetBucket(180)).toBe("under_4h");
    expect(classifyTimeBudgetBucket(240)).toBe("4_to_8h");
    expect(classifyTimeBudgetBucket(479)).toBe("4_to_8h");
    expect(classifyTimeBudgetBucket(480)).toBe("8_to_15h");
    expect(classifyTimeBudgetBucket(899)).toBe("8_to_15h");
    expect(classifyTimeBudgetBucket(900)).toBe("over_15h");
    expect(classifyTimeBudgetBucket(null)).toBe("unknown");

    expect(formatTimeBudgetBucketLabel("")).toBe("");
    expect(formatTimeBudgetBucketLabel("under_4h")).toBe("Under 4h");
    expect(formatTimeBudgetBucketLabel("4_to_8h")).toBe("4–8h");
    expect(formatTimeBudgetBucketLabel("8_to_15h")).toBe("8–15h");
    expect(formatTimeBudgetBucketLabel("over_15h")).toBe("15h+");
    expect(formatTimeBudgetBucketLabel("unknown")).toBe("Unknown");

    const book = { page_count: 300, book_format: "print" as const };
    // 300p at 40 pph = 7.5h (4_to_8h); at 80 pph = 3.75h (under_4h)
    expect(matchesTimeBudgetBucket(book, "4_to_8h", { pagesPerHour: 40 })).toBe(
      true,
    );
    expect(
      matchesTimeBudgetBucket(book, "under_4h", { pagesPerHour: 80 }),
    ).toBe(true);
    expect(matchesTimeBudgetBucket(book, "", { pagesPerHour: 40 })).toBe(true);
  });
});

describe("reading-time localStorage persistence and safe fallbacks", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("keeps each profile's speeds separate", () => {
    const storage = createMemoryStorage();
    saveReadingSpeedPreferences(
      { pagesPerHour: 120, audioPlaybackSpeed: 2 },
      "alice",
      storage,
    );
    expect(loadReadingSpeedPreferences("alice", storage).pagesPerHour).toBe(120);
    expect(loadReadingSpeedPreferences("bob", storage)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );
  });
  it("saves and loads normalized preferences via storage", () => {
    const storage = createMemoryStorage();
    expect(loadReadingSpeedPreferences(undefined, storage)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );

    const saved = saveReadingSpeedPreferences(
      { pagesPerHour: 65, audioPlaybackSpeed: 1.75 },
      undefined,
      storage,
    );
    expect(saved).toEqual({ pagesPerHour: 65, audioPlaybackSpeed: 1.75 });
    expect(storage.getItem(READING_SPEED_STORAGE_KEY)).toBe(
      JSON.stringify({ pagesPerHour: 65, audioPlaybackSpeed: 1.75 }),
    );
    expect(loadReadingSpeedPreferences(undefined, storage)).toEqual({
      pagesPerHour: 65,
      audioPlaybackSpeed: 1.75,
    });
  });

  it("falls back safely on corrupted JSON, SSR (null storage), and throwing private browsing storage", () => {
    const corrupted = createMemoryStorage({
      [READING_SPEED_STORAGE_KEY]: "{not-valid-json",
    });
    expect(loadReadingSpeedPreferences(undefined, corrupted)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );

    const wrongType = createMemoryStorage({
      [READING_SPEED_STORAGE_KEY]: JSON.stringify(["unexpected"]),
    });
    expect(loadReadingSpeedPreferences(undefined, wrongType)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );

    // SSR / unavailable storage
    expect(loadReadingSpeedPreferences(undefined, null)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );
    expect(
      saveReadingSpeedPreferences({ pagesPerHour: 50, audioPlaybackSpeed: 1.5 }, undefined, null),
    ).toEqual({ pagesPerHour: 50, audioPlaybackSpeed: 1.5 });

    // Private browsing SecurityError
    const throwingStorage = {
      getItem() {
        throw new Error("SecurityError: storage denied");
      },
      setItem() {
        throw new Error("QuotaExceededError: storage denied");
      },
      removeItem() {
        throw new Error("SecurityError: storage denied");
      },
    };
    expect(loadReadingSpeedPreferences(undefined, throwingStorage)).toEqual(
      DEFAULT_READING_SPEED_PREFERENCES,
    );
    expect(
      saveReadingSpeedPreferences(
        { pagesPerHour: 55, audioPlaybackSpeed: 1.25 },
        undefined,
        throwingStorage,
      ),
    ).toEqual({ pagesPerHour: 55, audioPlaybackSpeed: 1.25 });

    // Throwing globalThis.localStorage getter
    const originalDescriptor = Object.getOwnPropertyDescriptor(
      globalThis,
      "localStorage",
    );
    try {
      Object.defineProperty(globalThis, "localStorage", {
        configurable: true,
        get() {
          throw new Error("SecurityError");
        },
      });
      expect(loadReadingSpeedPreferences()).toEqual(
        DEFAULT_READING_SPEED_PREFERENCES,
      );
      expect(
        saveReadingSpeedPreferences({ pagesPerHour: 70, audioPlaybackSpeed: 2 }),
      ).toEqual({ pagesPerHour: 70, audioPlaybackSpeed: 2 });
    } finally {
      if (originalDescriptor) {
        Object.defineProperty(globalThis, "localStorage", originalDescriptor);
      } else {
        delete (globalThis as Record<string, unknown>).localStorage;
      }
    }
  });
});
