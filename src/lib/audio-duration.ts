export const MIN_AUDIO_MINUTES = 1;
export const MAX_AUDIO_MINUTES = 60_000;

export const AUDIO_MINUTES_VALIDATION_MESSAGE = `Audio duration must be a whole number of minutes between ${MIN_AUDIO_MINUTES} and ${MAX_AUDIO_MINUTES.toLocaleString("en-US")}, or null.`;

const ASCII_INT_RE = /^[0-9]+$/;
const COLON_DURATION_RE = /^([0-9]+):([0-5][0-9])$/;
const HM_DURATION_RE =
  /^(?:([0-9]+)\s*(?:h|hr|hrs|hour|hours))?(?:\s*([0-9]+)\s*(?:m|min|mins|minute|minutes))?$/i;

export function normalizeAudioMinutes(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isSafeInteger(value)) {
    return null;
  }
  if (value < MIN_AUDIO_MINUTES || value > MAX_AUDIO_MINUTES) {
    return null;
  }
  return value;
}

export function parseAudioMinutesPayload(
  raw: unknown,
): { ok: true; value: number | null } | { ok: false; message: string } {
  if (raw === null || raw === undefined) {
    return { ok: true, value: null };
  }
  if (typeof raw !== "number" || !Number.isSafeInteger(raw)) {
    return { ok: false, message: AUDIO_MINUTES_VALIDATION_MESSAGE };
  }
  if (raw < MIN_AUDIO_MINUTES || raw > MAX_AUDIO_MINUTES) {
    return { ok: false, message: AUDIO_MINUTES_VALIDATION_MESSAGE };
  }
  return { ok: true, value: raw };
}

/**
 * Parse a user-entered audiobook duration string into total positive minutes.
 * Accepts:
 * - blank string -> null (clears duration)
 * - "12h 30m", "12h", "45m", "12 hr 5 min"
 * - "12:30" (hours:minutes)
 * - "750" (total minutes)
 */
export function parseAudioDurationInput(
  raw: string,
): { ok: true; value: number | null } | { ok: false; message: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: true, value: null };
  }

  let totalMinutes: number | null = null;
  if (ASCII_INT_RE.test(trimmed)) {
    totalMinutes = Number(trimmed);
  } else {
    const colonMatch = COLON_DURATION_RE.exec(trimmed);
    if (colonMatch) {
      const hours = Number(colonMatch[1]);
      const mins = Number(colonMatch[2]);
      totalMinutes = hours * 60 + mins;
    } else {
      const hmMatch = HM_DURATION_RE.exec(trimmed);
      if (hmMatch && (hmMatch[1] !== undefined || hmMatch[2] !== undefined)) {
        const hours = hmMatch[1] !== undefined ? Number(hmMatch[1]) : 0;
        const mins = hmMatch[2] !== undefined ? Number(hmMatch[2]) : 0;
        totalMinutes = hours * 60 + mins;
      }
    }
  }

  if (
    totalMinutes === null ||
    !Number.isSafeInteger(totalMinutes) ||
    totalMinutes < MIN_AUDIO_MINUTES ||
    totalMinutes > MAX_AUDIO_MINUTES
  ) {
    return {
      ok: false,
      message:
        'Enter duration like "12h 30m", "12:30", or total minutes (1–60,000).',
    };
  }
  return { ok: true, value: totalMinutes };
}

export function formatAudioDuration(
  minutes: number | null | undefined,
): string {
  const valid = normalizeAudioMinutes(minutes);
  if (valid === null) return "";
  const hours = Math.floor(valid / 60);
  const mins = valid % 60;
  if (hours > 0 && mins > 0) return `${hours}h ${mins}m`;
  if (hours > 0) return `${hours}h`;
  return `${mins}m`;
}

export function formatListeningHours(minutes: number): string {
  if (typeof minutes !== "number" || !Number.isFinite(minutes) || minutes <= 0) {
    return "0";
  }
  const hours = minutes / 60;
  const rounded = Math.round(hours * 10) / 10;
  return Number.isInteger(rounded)
    ? rounded.toLocaleString("en-US")
    : rounded.toLocaleString("en-US", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      });
}
