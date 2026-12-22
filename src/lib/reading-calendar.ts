import {
  extractCompletionDatePrecision,
  resolveChronologicalCompletions,
  type WrapUpSourceItem,
} from "./reading-year-wrap-up.js";

export type CalendarBookEntry = {
  key: string;
  id?: number;
  title: string;
  author: string;
  coverUrl: string | null;
  titleInitials: string;
  rating: number | null;
  readAt: string;
  isReread: boolean;
};

export type CalendarDayCell = {
  date: string | null;
  dayOfMonth: number | null;
  inMonth: boolean;
  books: CalendarBookEntry[];
  overflowCount: number;
};

export type MonthlyCoverCalendar = {
  year: number;
  yearString: string;
  month: number;
  monthLabel: string;
  shortMonthLabel: string;
  daysInMonth: number;
  weekdayLabels: readonly string[];
  cells: CalendarDayCell[];
  dayDatedCount: number;
  monthOnlyCompletions: CalendarBookEntry[];
  yearOnlyCompletions: CalendarBookEntry[];
  totalMonthCompletions: number;
};

export const CALENDAR_WEEKDAY_LABELS = [
  "Sun",
  "Mon",
  "Tue",
  "Wed",
  "Thu",
  "Fri",
  "Sat",
] as const;

const CALENDAR_MONTHS: ReadonlyArray<{
  month: number;
  shortLabel: string;
  label: string;
}> = [
  { month: 1, shortLabel: "Jan", label: "January" },
  { month: 2, shortLabel: "Feb", label: "February" },
  { month: 3, shortLabel: "Mar", label: "March" },
  { month: 4, shortLabel: "Apr", label: "April" },
  { month: 5, shortLabel: "May", label: "May" },
  { month: 6, shortLabel: "Jun", label: "June" },
  { month: 7, shortLabel: "Jul", label: "July" },
  { month: 8, shortLabel: "Aug", label: "August" },
  { month: 9, shortLabel: "Sep", label: "September" },
  { month: 10, shortLabel: "Oct", label: "October" },
  { month: 11, shortLabel: "Nov", label: "November" },
  { month: 12, shortLabel: "Dec", label: "December" },
];

export function normalizeCalendarCoverUrl(
  raw: string | null | undefined,
): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const lower = trimmed.toLowerCase();
  if (
    lower.startsWith("https://") ||
    lower.startsWith("http://") ||
    lower.startsWith("data:image/")
  ) {
    return trimmed;
  }
  return null;
}

export function getTitleInitials(title: string): string {
  const words = title
    .trim()
    .split(/\s+/)
    .map((word) => word.replace(/^[^A-Za-z0-9]+|[^A-Za-z0-9]+$/g, ""))
    .filter(Boolean);

  if (words.length === 0) return "?";
  if (words.length === 1) {
    return words[0].slice(0, 2).toUpperCase();
  }
  return `${words[0][0]}${words[1][0]}`.toUpperCase();
}

export function getDaysInMonth(year: number, month: number): number {
  const safeMonth = Math.min(12, Math.max(1, Math.trunc(month)));
  return new Date(Date.UTC(year, safeMonth, 0)).getUTCDate();
}

export function getFirstWeekdayOfMonth(year: number, month: number): number {
  const safeMonth = Math.min(12, Math.max(1, Math.trunc(month)));
  return new Date(Date.UTC(year, safeMonth - 1, 1)).getUTCDay();
}

function compareCalendarBooks(
  left: CalendarBookEntry,
  right: CalendarBookEntry,
): number {
  const titleDiff = left.title.localeCompare(right.title);
  if (titleDiff !== 0) return titleDiff;
  const authorDiff = left.author.localeCompare(right.author);
  if (authorDiff !== 0) return authorDiff;
  return left.key.localeCompare(right.key);
}

/**
 * Picks the most recent month (1..12) in `year` that has a day-dated completion,
 * falling back to the most recent month-only completion in `year`, or January (1).
 */
export function selectDefaultCalendarMonth(
  items: readonly WrapUpSourceItem[],
  year: string,
): number {
  let latestDayMonth = 0;
  let latestMonthOnly = 0;

  for (const item of items) {
    const completions = resolveChronologicalCompletions(item);
    for (const entry of completions) {
      if (!entry.parsed || entry.parsed.year !== year) continue;
      if (entry.parsed.precision === "day" && entry.parsed.month !== null) {
        if (entry.parsed.month > latestDayMonth) {
          latestDayMonth = entry.parsed.month;
        }
      } else if (
        entry.parsed.precision === "month" &&
        entry.parsed.month !== null
      ) {
        if (entry.parsed.month > latestMonthOnly) {
          latestMonthOnly = entry.parsed.month;
        }
      }
    }
  }

  if (latestDayMonth > 0) return latestDayMonth;
  if (latestMonthOnly > 0) return latestMonthOnly;
  return 1;
}

export function buildMonthlyCoverCalendar(
  items: readonly WrapUpSourceItem[],
  year: string | number,
  month: number,
): MonthlyCoverCalendar {
  const yearString = String(year).trim();
  const parsedYear = Number.parseInt(yearString, 10);
  const safeYear = Number.isFinite(parsedYear) ? parsedYear : 1970;
  const safeMonth = Math.min(12, Math.max(1, Math.trunc(month)));
  const monthDef = CALENDAR_MONTHS[safeMonth - 1];
  const monthPadded = String(safeMonth).padStart(2, "0");

  const booksByDay = new Map<number, CalendarBookEntry[]>();
  const monthOnlyCompletions: CalendarBookEntry[] = [];
  const yearOnlyCompletions: CalendarBookEntry[] = [];

  for (let itemIndex = 0; itemIndex < items.length; itemIndex += 1) {
    const item = items[itemIndex];
    const orderedCompletions = resolveChronologicalCompletions(item);
    const coverUrl = normalizeCalendarCoverUrl(item.cover_url);
    const titleInitials = getTitleInitials(item.title);

    for (let index = 0; index < orderedCompletions.length; index += 1) {
      const entry = orderedCompletions[index];
      const parsed =
        entry.parsed ??
        (index === 0 ? extractCompletionDatePrecision(item.read_at) : null);
      if (!parsed || parsed.year !== yearString) continue;

      const bookEntry: CalendarBookEntry = {
        key: `${item.id ?? `idx-${itemIndex}`}-${entry.originalIndex}-${parsed.sortKey}-${index}`,
        id: item.id,
        title: item.title,
        author: item.author,
        coverUrl,
        titleInitials,
        rating: entry.rating,
        readAt:
          parsed.precision === "day"
            ? parsed.sortKey
            : parsed.precision === "month" && parsed.month !== null
              ? `${yearString}-${String(parsed.month).padStart(2, "0")}`
              : yearString,
        isReread: index > 0,
      };

      if (
        parsed.precision === "day" &&
        parsed.month === safeMonth &&
        parsed.day !== null
      ) {
        const list = booksByDay.get(parsed.day);
        if (list) {
          list.push(bookEntry);
        } else {
          booksByDay.set(parsed.day, [bookEntry]);
        }
      } else if (
        parsed.precision === "month" &&
        parsed.month === safeMonth
      ) {
        monthOnlyCompletions.push(bookEntry);
      } else if (parsed.precision === "year") {
        yearOnlyCompletions.push(bookEntry);
      }
    }
  }

  monthOnlyCompletions.sort(compareCalendarBooks);
  yearOnlyCompletions.sort(compareCalendarBooks);

  const daysInMonth = getDaysInMonth(safeYear, safeMonth);
  const firstWeekday = getFirstWeekdayOfMonth(safeYear, safeMonth);
  const cells: CalendarDayCell[] = [];

  for (let i = 0; i < firstWeekday; i += 1) {
    cells.push({
      date: null,
      dayOfMonth: null,
      inMonth: false,
      books: [],
      overflowCount: 0,
    });
  }

  let dayDatedCount = 0;
  for (let day = 1; day <= daysInMonth; day += 1) {
    const books = (booksByDay.get(day) ?? []).sort(compareCalendarBooks);
    dayDatedCount += books.length;
    cells.push({
      date: `${yearString}-${monthPadded}-${String(day).padStart(2, "0")}`,
      dayOfMonth: day,
      inMonth: true,
      books,
      overflowCount: Math.max(0, books.length - 1),
    });
  }

  const trailingPadding = (7 - (cells.length % 7)) % 7;
  for (let i = 0; i < trailingPadding; i += 1) {
    cells.push({
      date: null,
      dayOfMonth: null,
      inMonth: false,
      books: [],
      overflowCount: 0,
    });
  }

  return {
    year: safeYear,
    yearString,
    month: safeMonth,
    monthLabel: monthDef.label,
    shortMonthLabel: monthDef.shortLabel,
    daysInMonth,
    weekdayLabels: CALENDAR_WEEKDAY_LABELS,
    cells,
    dayDatedCount,
    monthOnlyCompletions,
    yearOnlyCompletions,
    totalMonthCompletions: dayDatedCount + monthOnlyCompletions.length,
  };
}
