export const COMPLETION_DATE_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).";
export const COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE =
  "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD), or null to clear.";
export const COMPLETION_DATE_FUTURE_MESSAGE = "Completion date cannot be in the future.";

export type ParsedDateValue<T> =
  | { ok: true; value: T }
  | { ok: false; message: string };

const IANA_TIMEZONE_RE = /^[A-Za-z0-9_+.-]+(?:\/[A-Za-z0-9_+.-]+)*$/;

export function resolveCurrentIsoDate(
  options: { timeZone?: string; now?: Date; nowUtcIsoDate?: string } = {},
): string {
  if (options.nowUtcIsoDate) {
    return options.nowUtcIsoDate;
  }
  const current = options.now ?? new Date();
  const tz = options.timeZone?.trim();
  if (tz && tz.length <= 64 && !tz.includes("..") && IANA_TIMEZONE_RE.test(tz)) {
    try {
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: tz,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).formatToParts(current);
      const year = parts.find((part) => part.type === "year")?.value;
      const month = parts.find((part) => part.type === "month")?.value;
      const day = parts.find((part) => part.type === "day")?.value;
      if (year && month && day) {
        return `${year}-${month}-${day}`;
      }
    } catch {
      // Fall back to UTC date below when timezone identifier is unsupported.
    }
  }
  return current.toISOString().slice(0, 10);
}

export function parseCompletionDateInput(
  raw: unknown,
  options: {
    allowNull?: boolean;
    allowEmpty?: boolean;
    invalidMessage?: string;
    nowUtcIsoDate?: string;
    timeZone?: string;
    now?: Date;
  } = {},
): ParsedDateValue<string | null> {
  const invalidMessage =
    options.invalidMessage ??
    (options.allowNull
      ? COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE
      : COMPLETION_DATE_VALIDATION_MESSAGE);
  if (raw === null) {
    return options.allowNull
      ? { ok: true, value: null }
      : { ok: false, message: invalidMessage };
  }
  if (typeof raw !== "string") {
    return { ok: false, message: invalidMessage };
  }
  const cleaned = raw.trim();
  if (!cleaned) {
    return options.allowEmpty
      ? { ok: true, value: null }
      : { ok: false, message: invalidMessage };
  }

  const maxIsoDate = resolveCurrentIsoDate(options);
  const currentYear = Number(maxIsoDate.slice(0, 4));
  const currentYearMonth = maxIsoDate.slice(0, 7);

  if (/^\d{4}$/.test(cleaned)) {
    const year = Number(cleaned);
    if (year < 1000 || year > 9999) {
      return { ok: false, message: invalidMessage };
    }
    if (year > currentYear) {
      return { ok: false, message: COMPLETION_DATE_FUTURE_MESSAGE };
    }
    return { ok: true, value: cleaned };
  }

  const yearMonthMatch = cleaned.match(/^(\d{4})[-/](\d{2})$/);
  if (yearMonthMatch) {
    const year = Number(yearMonthMatch[1]);
    const month = Number(yearMonthMatch[2]);
    if (year < 1000 || year > 9999 || month < 1 || month > 12) {
      return { ok: false, message: invalidMessage };
    }
    const normalized = `${yearMonthMatch[1]}-${yearMonthMatch[2]}`;
    if (normalized > currentYearMonth) {
      return { ok: false, message: COMPLETION_DATE_FUTURE_MESSAGE };
    }
    return { ok: true, value: normalized };
  }

  const fullDateMatch = cleaned.match(/^(\d{4})[-/](\d{2})[-/](\d{2})$/);
  if (!fullDateMatch) {
    return { ok: false, message: invalidMessage };
  }
  const year = Number(fullDateMatch[1]);
  const month = Number(fullDateMatch[2]);
  const day = Number(fullDateMatch[3]);
  if (year < 1000 || year > 9999) {
    return { ok: false, message: invalidMessage };
  }
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (
    Number.isNaN(parsed.valueOf()) ||
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() + 1 !== month ||
    parsed.getUTCDate() !== day
  ) {
    return { ok: false, message: invalidMessage };
  }
  const normalized = `${fullDateMatch[1]}-${fullDateMatch[2]}-${fullDateMatch[3]}`;
  if (normalized > maxIsoDate) {
    return { ok: false, message: COMPLETION_DATE_FUTURE_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function toDateInputValue(value: string | null | undefined): string {
  if (!value) return "";
  const normalized = value.trim().replace(/\//g, "-");
  const fullMatch = normalized.match(/^(\d{4}-\d{2}-\d{2})/);
  if (fullMatch) return fullMatch[1];
  const monthMatch = normalized.match(/^(\d{4}-\d{2})$/);
  if (monthMatch) return monthMatch[1];
  if (/^\d{4}$/.test(normalized)) return normalized;
  return "";
}

export function formatHistoryDate(
  value: string | null | undefined,
  options: { locale?: Intl.LocalesArgument; timeZone?: string } = {},
): string {
  if (!value) return "Not provided";
  const trimmed = value.trim();
  if (!trimmed) return "Not provided";
  if (/^\d{4}$/.test(trimmed)) return trimmed;
  const monthMatch = trimmed.match(/^(\d{4})[-/](\d{2})$/);
  if (monthMatch) {
    const year = Number(monthMatch[1]);
    const month = Number(monthMatch[2]);
    if (month >= 1 && month <= 12) {
      const monthDate = new Date(Date.UTC(year, month - 1, 1));
      if (!Number.isNaN(monthDate.valueOf())) {
        return monthDate.toLocaleDateString(options.locale, {
          year: "numeric",
          month: "short",
          timeZone: "UTC",
        });
      }
    }
    return trimmed;
  }
  const fullMatch = trimmed.match(/^(\d{4})[-/](\d{2})[-/](\d{2})$/);
  if (fullMatch) {
    const year = Number(fullMatch[1]);
    const month = Number(fullMatch[2]);
    const day = Number(fullMatch[3]);
    const dayDate = new Date(Date.UTC(year, month - 1, day));
    if (
      !Number.isNaN(dayDate.valueOf()) &&
      dayDate.getUTCFullYear() === year &&
      dayDate.getUTCMonth() + 1 === month &&
      dayDate.getUTCDate() === day
    ) {
      return dayDate.toLocaleDateString(options.locale, {
        year: "numeric",
        month: "short",
        day: "numeric",
        timeZone: "UTC",
      });
    }
    return trimmed;
  }
  const date = new Date(trimmed);
  if (Number.isNaN(date.valueOf())) return value;
  return date.toLocaleDateString(options.locale, {
    year: "numeric",
    month: "short",
    day: "numeric",
    ...(options.timeZone ? { timeZone: options.timeZone } : {}),
  });
}

export function parseHistoryTimestamp(rawValue: string): number {
  const trimmed = rawValue.trim();
  if (/^\d{4}$/.test(trimmed)) {
    return Date.UTC(Number(trimmed), 0, 1);
  }
  const yearMonth = trimmed.match(/^(\d{4})[-/](\d{2})$/);
  if (yearMonth) {
    return Date.UTC(Number(yearMonth[1]), Number(yearMonth[2]) - 1, 1);
  }
  const fullDate = trimmed.match(/^(\d{4})[-/](\d{2})[-/](\d{2})$/);
  if (fullDate) {
    return Date.UTC(
      Number(fullDate[1]),
      Number(fullDate[2]) - 1,
      Number(fullDate[3]),
    );
  }
  const timestamp = Date.parse(trimmed);
  return Number.isFinite(timestamp) ? timestamp : 0;
}
