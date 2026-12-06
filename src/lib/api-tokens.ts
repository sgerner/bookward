export type ApiTokenScope = "read" | "read_write";
export type ApiTokenExpirationPreset =
  | "7d"
  | "30d"
  | "90d"
  | "1y"
  | "custom"
  | "never";

export const DEFAULT_API_TOKEN_SCOPE: ApiTokenScope = "read";
export const DEFAULT_API_TOKEN_EXPIRATION: ApiTokenExpirationPreset = "90d";
export const MIN_CUSTOM_API_TOKEN_DAYS = 1;
export const MAX_CUSTOM_API_TOKEN_DAYS = 366;

const EXPIRATION_PRESET_DAYS: Record<
  Exclude<ApiTokenExpirationPreset, "custom">,
  number | null
> = {
  "7d": 7,
  "30d": 30,
  "90d": 90,
  "1y": 365,
  never: null,
};

const apiTokenTime = new Intl.DateTimeFormat("en", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});

function normalizeUtcTimestampInput(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(trimmed)) {
    return `${trimmed.slice(0, 10)}T${trimmed.slice(11)}Z`;
  }
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(trimmed)) {
    return `${trimmed}Z`;
  }
  return trimmed;
}

export function parseApiTokenTimestamp(value: string): Date | null {
  const normalized = normalizeUtcTimestampInput(value);
  if (!normalized) return null;
  const parsed = new Date(normalized);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed;
}

export function formatApiTokenTimestamp(value: string): string {
  const parsed = parseApiTokenTimestamp(value);
  if (!parsed) return value;
  return `${apiTokenTime.format(parsed)} UTC`;
}

export function isApiTokenExpired(
  expiresAt: string | null | undefined,
  now: Date = new Date(),
): boolean {
  if (!expiresAt) return false;
  const parsed = parseApiTokenTimestamp(expiresAt);
  if (!parsed) return true;
  return parsed.getTime() <= now.getTime();
}

export function utcDateInputOffset(days: number, now: Date = new Date()): string {
  const target = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + days),
  );
  return target.toISOString().slice(0, 10);
}

function toIsoUtcSeconds(date: Date): string {
  return date.toISOString().replace(/\.\d{3}Z$/, "+00:00");
}

export function validateCustomApiTokenDate(
  raw: string,
  now: Date = new Date(),
):
  | { ok: true; value: string; expiresAtUtc: string }
  | { ok: false; message: string } {
  const trimmed = raw.trim();
  const invalidMessage =
    "Choose a custom expiration date between 1 and 366 days from today.";
  if (!trimmed) {
    return { ok: false, message: invalidMessage };
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    const year = Number(trimmed.slice(0, 4));
    const month = Number(trimmed.slice(5, 7));
    const day = Number(trimmed.slice(8, 10));
    const utcMidnight = new Date(Date.UTC(year, month - 1, day));
    if (utcMidnight.toISOString().slice(0, 10) !== trimmed) {
      return { ok: false, message: invalidMessage };
    }
    const todayUtcMidnight = Date.UTC(
      now.getUTCFullYear(),
      now.getUTCMonth(),
      now.getUTCDate(),
    );
    const deltaDays = Math.round(
      (utcMidnight.getTime() - todayUtcMidnight) / 86_400_000,
    );
    if (
      deltaDays < MIN_CUSTOM_API_TOKEN_DAYS ||
      deltaDays > MAX_CUSTOM_API_TOKEN_DAYS
    ) {
      return { ok: false, message: invalidMessage };
    }
    const endOfDayUtc = new Date(Date.UTC(year, month - 1, day, 23, 59, 59));
    return {
      ok: true,
      value: trimmed,
      expiresAtUtc: toIsoUtcSeconds(endOfDayUtc),
    };
  }
  const parsed = parseApiTokenTimestamp(trimmed);
  if (!parsed) {
    return { ok: false, message: invalidMessage };
  }
  const minMs =
    now.getTime() + MIN_CUSTOM_API_TOKEN_DAYS * 86_400_000 - 60_000;
  const maxMs =
    now.getTime() +
    MAX_CUSTOM_API_TOKEN_DAYS * 86_400_000 +
    (23 * 3600 + 59 * 60 + 59) * 1000;
  if (parsed.getTime() < minMs || parsed.getTime() > maxMs) {
    return { ok: false, message: invalidMessage };
  }
  return {
    ok: true,
    value: trimmed,
    expiresAtUtc: toIsoUtcSeconds(parsed),
  };
}

export function fallbackExpiresAtForPreset(
  preset: ApiTokenExpirationPreset,
  customExpiresAtUtc: string | null = null,
  now: Date = new Date(),
): string | null {
  if (preset === "custom") return customExpiresAtUtc;
  const days = EXPIRATION_PRESET_DAYS[preset];
  if (days === null) return null;
  return toIsoUtcSeconds(new Date(now.getTime() + days * 86_400_000));
}
