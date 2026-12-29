import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { BookQuoteLocationType } from "#lib/components/reader/types.js";

export type DigestPreviewItem = {
  id: number;
  title: string;
  author: string;
  score: number;
  source_name?: string | null;
};

export type DigestPreviewResurfacedQuote = {
  id: number;
  read_id: number;
  quote_text: string;
  book_title: string;
  book_author: string;
  location_type: BookQuoteLocationType | null;
  location_value: string | null;
  note: string;
};

export type DigestPreviewDeadline = {
  kind: "loan_due" | "hold_pickup" | "deferral_wakeup";
  id: number;
  title: string;
  author: string;
  date: string;
  days_until: number;
  overdue: boolean;
  counterparty: string | null;
  direction: "lent" | "borrowed" | "hold" | null;
  hold_status: "waiting" | "ready" | "suspended" | null;
};

export type DigestPreviewAnniversary = {
  completion_id: number;
  read_id: number;
  title: string;
  author: string;
  read_at: string;
  anniversary_date: string;
  day_offset: number;
  years_ago: number;
  rating: number | null;
  review_excerpt: string;
};

export type DigestPreviewResponse = {
  period: string;
  items: DigestPreviewItem[];
  count: number;
  channels: Array<"discord" | "email">;
  minimum_score: number;
  maximum_books: number;
  filter_preset_id?: string;
  filter_preset_name?: string | null;
  filter_preset_missing?: boolean;
  include_quote_resurface?: boolean;
  resurfaced_quote?: DigestPreviewResurfacedQuote | null;
  include_deadlines?: boolean;
  deadline_lookahead_days?: number;
  upcoming_deadlines?: DigestPreviewDeadline[];
  include_reading_anniversaries?: boolean;
  reading_anniversaries?: DigestPreviewAnniversary[];
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Could not load digest preview.";

function projectDeadline(raw: unknown): DigestPreviewDeadline | null {
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw as Record<string, unknown>;
  const rawKind = candidate.kind;
  const kind: DigestPreviewDeadline["kind"] | null =
    rawKind === "loan_due" ||
    rawKind === "hold_pickup" ||
    rawKind === "deferral_wakeup"
      ? rawKind
      : null;
  if (!kind) return null;
  const date = String(candidate.date ?? "").trim();
  if (!date) return null;
  const rawDirection = candidate.direction;
  const direction: DigestPreviewDeadline["direction"] =
    rawDirection === "lent" ||
    rawDirection === "borrowed" ||
    rawDirection === "hold"
      ? rawDirection
      : null;
  const rawHoldStatus = candidate.hold_status;
  const holdStatus: DigestPreviewDeadline["hold_status"] =
    rawHoldStatus === "waiting" ||
    rawHoldStatus === "ready" ||
    rawHoldStatus === "suspended"
      ? rawHoldStatus
      : null;
  const rawCounterparty = candidate.counterparty;
  const counterparty =
    typeof rawCounterparty === "string" && rawCounterparty.trim()
      ? rawCounterparty.trim()
      : null;
  return {
    kind,
    id: Number(candidate.id ?? 0),
    title: String(candidate.title ?? ""),
    author: String(candidate.author ?? ""),
    date,
    days_until: Number(candidate.days_until ?? 0),
    overdue: Boolean(candidate.overdue),
    counterparty,
    direction,
    hold_status: holdStatus,
  };
}

function projectResurfacedQuote(
  raw: unknown,
): DigestPreviewResurfacedQuote | null {
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw as Record<string, unknown>;
  const quoteText = String(candidate.quote_text ?? "").trim();
  if (!quoteText) return null;
  const rawLocType = candidate.location_type;
  const locType: BookQuoteLocationType | null =
    rawLocType === "page" || rawLocType === "chapter" || rawLocType === "percent"
      ? rawLocType
      : null;
  const rawLocValue = candidate.location_value;
  const locValue =
    typeof rawLocValue === "string" && rawLocValue.trim()
      ? rawLocValue.trim()
      : null;
  return {
    id: Number(candidate.id ?? 0),
    read_id: Number(candidate.read_id ?? 0),
    quote_text: quoteText,
    book_title: String(candidate.book_title ?? ""),
    book_author: String(candidate.book_author ?? ""),
    location_type: locType,
    location_value: locValue,
    note: String(candidate.note ?? ""),
  };
}

function projectAnniversary(raw: unknown): DigestPreviewAnniversary | null {
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw as Record<string, unknown>;
  const title = String(candidate.title ?? "").trim();
  const readAt = String(candidate.read_at ?? "").trim();
  if (!title || !readAt) return null;
  const rawRating = candidate.rating;
  const rating =
    typeof rawRating === "number" && Number.isFinite(rawRating)
      ? rawRating
      : null;
  return {
    completion_id: Number(candidate.completion_id ?? 0),
    read_id: Number(candidate.read_id ?? 0),
    title,
    author: String(candidate.author ?? ""),
    read_at: readAt,
    anniversary_date: String(candidate.anniversary_date ?? ""),
    day_offset: Number(candidate.day_offset ?? 0),
    years_ago: Number(candidate.years_ago ?? 0),
    rating,
    review_excerpt: String(candidate.review_excerpt ?? ""),
  };
}

export const GET: RequestHandler = async () => {
  try {
    const preview = await engine<DigestPreviewResponse>("/api/digest/preview");
    const items = Array.isArray(preview.items)
      ? preview.items.map((item) => ({
          id: Number(item.id),
          title: String(item.title ?? ""),
          author: String(item.author ?? ""),
          score: Number(item.score ?? 0),
          ...(item.source_name ? { source_name: String(item.source_name) } : {}),
        }))
      : [];
    const includeQuoteResurface = Boolean(preview.include_quote_resurface);
    const resurfacedQuote = includeQuoteResurface
      ? projectResurfacedQuote(preview.resurfaced_quote)
      : null;
    const includeDeadlines = Boolean(preview.include_deadlines);
    const deadlineLookaheadDays =
      typeof preview.deadline_lookahead_days === "number" &&
      Number.isFinite(preview.deadline_lookahead_days)
        ? Math.max(1, Math.min(90, Math.round(preview.deadline_lookahead_days)))
        : 14;
    const upcomingDeadlines =
      includeDeadlines && Array.isArray(preview.upcoming_deadlines)
        ? preview.upcoming_deadlines
            .map((entry) => projectDeadline(entry))
            .filter((entry): entry is DigestPreviewDeadline => entry !== null)
        : [];
    const includeReadingAnniversaries = Boolean(
      preview.include_reading_anniversaries,
    );
    const readingAnniversaries =
      includeReadingAnniversaries && Array.isArray(preview.reading_anniversaries)
        ? preview.reading_anniversaries
            .map((entry) => projectAnniversary(entry))
            .filter((entry): entry is DigestPreviewAnniversary => entry !== null)
        : [];
    return Response.json({
      period: String(preview.period ?? ""),
      items,
      count: typeof preview.count === "number" ? preview.count : items.length,
      channels: Array.isArray(preview.channels) ? preview.channels : [],
      minimum_score: Number(preview.minimum_score ?? 80),
      maximum_books: Number(preview.maximum_books ?? 5),
      filter_preset_id: String(preview.filter_preset_id ?? "").trim(),
      filter_preset_name:
        typeof preview.filter_preset_name === "string" &&
        preview.filter_preset_name.trim()
          ? preview.filter_preset_name.trim()
          : null,
      filter_preset_missing: Boolean(preview.filter_preset_missing),
      include_quote_resurface: includeQuoteResurface,
      resurfaced_quote: resurfacedQuote,
      include_deadlines: includeDeadlines,
      deadline_lookahead_days: deadlineLookaheadDays,
      upcoming_deadlines: upcomingDeadlines,
      include_reading_anniversaries: includeReadingAnniversaries,
      reading_anniversaries: readingAnniversaries,
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
