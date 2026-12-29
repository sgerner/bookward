export const DEFER_REASONS = ["date", "release_date", "series_complete"] as const;
export type DeferReason = (typeof DEFER_REASONS)[number];

export const DEFER_RETURN_STATUSES = ["recommended", "saved", "imported"] as const;
export type DeferReturnStatus = (typeof DEFER_RETURN_STATUSES)[number];

const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;

function utcIso(date: Date): string {
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/** The reader's own calendar date, shifted by `days`, as YYYY-MM-DD. */
export function localDayIso(days = 0, baseDate: Date = new Date()): string {
  return utcIso(
    new Date(
      Date.UTC(baseDate.getFullYear(), baseDate.getMonth(), baseDate.getDate() + days),
    ),
  );
}

export function normalizeDeferUntil(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  const match = ISO_DATE_PATTERN.exec(trimmed);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() !== month - 1 ||
    parsed.getUTCDate() !== day
  ) {
    return null;
  }
  return trimmed;
}

export function normalizeDeferReason(value: unknown): DeferReason | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  if (
    normalized === "date" ||
    normalized === "release_date" ||
    normalized === "series_complete"
  ) {
    return normalized;
  }
  return null;
}

export function normalizeDeferReturnStatus(
  value: unknown,
): DeferReturnStatus | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  if (
    normalized === "recommended" ||
    normalized === "saved" ||
    normalized === "imported"
  ) {
    return normalized;
  }
  return null;
}

/** Snoozed books and scheduled situational DNF pauses wait until their return date. */
export function isBookDeferred(book: {
  status: string;
  series_held?: boolean | null;
  defer_until?: string | null;
}): boolean {
  return (
    book.series_held === true ||
    book.status === "maybe_later" ||
    (book.status === "dnf" && Boolean(book.defer_until))
  );
}

/** Series-held books keep their saved status but are off the shortlist. */
export function isOnActiveShortlist(book: {
  status: string;
  series_held?: boolean | null;
}): boolean {
  return (book.status === "saved" || book.status === "imported") && !book.series_held;
}

export function addMonthsIso(months: number, baseDate: Date = new Date()): string {
  const year = baseDate.getFullYear();
  const monthIndex = baseDate.getMonth() + months;
  const lastDayOfTargetMonth = new Date(
    Date.UTC(year, monthIndex + 1, 0),
  ).getUTCDate();
  return utcIso(
    new Date(
      Date.UTC(year, monthIndex, Math.min(baseDate.getDate(), lastDayOfTargetMonth)),
    ),
  );
}

/** How long Snooze lasts; the engine accepts the same choices. */
export const SNOOZE_MONTHS_CHOICES = [1, 3, 6, 12] as const;
export type SnoozeMonths = (typeof SNOOZE_MONTHS_CHOICES)[number];
export const DEFAULT_SNOOZE_MONTHS: SnoozeMonths = 3;

export function normalizeSnoozeMonths(value: unknown): SnoozeMonths {
  return (
    SNOOZE_MONTHS_CHOICES.find((months) => months === Number(value)) ??
    DEFAULT_SNOOZE_MONTHS
  );
}

export function snoozeLengthLabel(months: SnoozeMonths): string {
  return months === 1 ? "1 month" : `${months} months`;
}

export type DeferralPreset = {
  key: string;
  label: string;
  deferUntil: string;
  deferReason: DeferReason;
};

export function deferralPresets(
  releaseDate?: string | null,
  baseDate: Date = new Date(),
): DeferralPreset[] {
  const today = localDayIso(0, baseDate);
  const presets: DeferralPreset[] = [
    {
      key: "1m",
      label: "1 month",
      deferUntil: addMonthsIso(1, baseDate),
      deferReason: "date",
    },
    {
      key: "3m",
      label: "3 months",
      deferUntil: addMonthsIso(3, baseDate),
      deferReason: "date",
    },
    {
      key: "6m",
      label: "6 months",
      deferUntil: addMonthsIso(6, baseDate),
      deferReason: "date",
    },
  ];
  const normalizedRelease = normalizeDeferUntil(releaseDate);
  if (normalizedRelease && normalizedRelease > today) {
    presets.unshift({
      key: "release",
      label: "Release date",
      deferUntil: normalizedRelease,
      deferReason: "release_date",
    });
  }
  return presets;
}

export function formatDeferUntilLabel(
  deferUntil: string | null | undefined,
): string {
  const normalized = normalizeDeferUntil(deferUntil);
  if (!normalized) return "";
  const [year, month, day] = normalized.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(date);
}

export function deferReasonSummary(
  deferUntil: string | null | undefined,
  deferReason: DeferReason | null | undefined,
  seriesHeld?: boolean | null,
): string {
  if (seriesHeld === true || deferReason === "series_complete") {
    return "Waiting for series to complete";
  }
  const dateLabel = formatDeferUntilLabel(deferUntil);
  if (deferReason === "release_date" && dateLabel) {
    return `Waiting for release (${dateLabel})`;
  }
  if (dateLabel) {
    return `Returns ${dateLabel}`;
  }
  return "Waiting";
}
