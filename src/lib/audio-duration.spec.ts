import { describe, expect, it } from "vitest";
import {
  MAX_AUDIO_MINUTES,
  formatAudioDuration,
  formatListeningHours,
  normalizeAudioMinutes,
  parseAudioDurationInput,
  parseAudioMinutesPayload,
} from "./audio-duration";

describe("audio-duration", () => {
  it("normalizes positive integer durations and rejects invalid values", () => {
    expect(normalizeAudioMinutes(750)).toBe(750);
    expect(normalizeAudioMinutes(1)).toBe(1);
    expect(normalizeAudioMinutes(MAX_AUDIO_MINUTES)).toBe(MAX_AUDIO_MINUTES);
    expect(normalizeAudioMinutes(0)).toBeNull();
    expect(normalizeAudioMinutes(-10)).toBeNull();
    expect(normalizeAudioMinutes(12.5)).toBeNull();
    expect(normalizeAudioMinutes(MAX_AUDIO_MINUTES + 1)).toBeNull();
    expect(normalizeAudioMinutes("750")).toBeNull();
    expect(normalizeAudioMinutes(true)).toBeNull();
    expect(normalizeAudioMinutes(null)).toBeNull();
    expect(normalizeAudioMinutes(undefined)).toBeNull();
  });

  it("validates API payload values strictly", () => {
    expect(parseAudioMinutesPayload(null)).toEqual({ ok: true, value: null });
    expect(parseAudioMinutesPayload(420)).toEqual({ ok: true, value: 420 });

    for (const invalid of [0, -1, 12.5, true, false, "420", MAX_AUDIO_MINUTES + 1, {}]) {
      const result = parseAudioMinutesPayload(invalid);
      expect(result.ok).toBe(false);
    }
  });

  it("parses human-friendly duration strings", () => {
    expect(parseAudioDurationInput("")).toEqual({ ok: true, value: null });
    expect(parseAudioDurationInput("   ")).toEqual({ ok: true, value: null });
    expect(parseAudioDurationInput("12h 30m")).toEqual({ ok: true, value: 750 });
    expect(parseAudioDurationInput("12h30m")).toEqual({ ok: true, value: 750 });
    expect(parseAudioDurationInput("2h")).toEqual({ ok: true, value: 120 });
    expect(parseAudioDurationInput("45m")).toEqual({ ok: true, value: 45 });
    expect(parseAudioDurationInput("12:30")).toEqual({ ok: true, value: 750 });
    expect(parseAudioDurationInput("0:45")).toEqual({ ok: true, value: 45 });
    expect(parseAudioDurationInput("750")).toEqual({ ok: true, value: 750 });

    expect(parseAudioDurationInput("0").ok).toBe(false);
    expect(parseAudioDurationInput("0h 0m").ok).toBe(false);
    expect(parseAudioDurationInput("-15").ok).toBe(false);
    expect(parseAudioDurationInput("12:60").ok).toBe(false);
    expect(parseAudioDurationInput("abc").ok).toBe(false);
    expect(parseAudioDurationInput("1001h").ok).toBe(false);
  });

  it("formats durations and listening hours cleanly", () => {
    expect(formatAudioDuration(null)).toBe("");
    expect(formatAudioDuration(0)).toBe("");
    expect(formatAudioDuration(45)).toBe("45m");
    expect(formatAudioDuration(120)).toBe("2h");
    expect(formatAudioDuration(750)).toBe("12h 30m");

    expect(formatListeningHours(0)).toBe("0");
    expect(formatListeningHours(60)).toBe("1");
    expect(formatListeningHours(90)).toBe("1.5");
    expect(formatListeningHours(750)).toBe("12.5");
    expect(formatListeningHours(620)).toBe("10.3");
  });
});
