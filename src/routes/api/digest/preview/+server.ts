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
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Could not load digest preview.";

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
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
