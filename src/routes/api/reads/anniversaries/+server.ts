import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

export type ReadingAnniversaryItem = {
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

export type ReadingAnniversariesResponse = {
  reference_date: string;
  window: "day" | "week";
  items: ReadingAnniversaryItem[];
  count: number;
};

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Could not load reading anniversaries.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();

  const rawDate = url.searchParams.get("date");
  if (rawDate !== null && rawDate.trim() !== "") {
    const trimmed = rawDate.trim();
    if (!ISO_DATE_RE.test(trimmed)) {
      return Response.json(
        { message: "date must be in YYYY-MM-DD format." },
        { status: 400 },
      );
    }
    params.set("date", trimmed);
  }

  const rawWindow = url.searchParams.get("window");
  if (rawWindow !== null && rawWindow.trim() !== "") {
    const normalized = rawWindow.trim().toLowerCase();
    if (normalized !== "day" && normalized !== "week") {
      return Response.json(
        { message: "window must be 'day' or 'week'." },
        { status: 400 },
      );
    }
    params.set("window", normalized);
  }

  const qs = params.toString();
  const path = qs
    ? `/api/reads/anniversaries?${qs}`
    : "/api/reads/anniversaries";

  try {
    const result = await engine<ReadingAnniversariesResponse>(path);
    const items = Array.isArray(result.items)
      ? result.items.map((item) => ({
          completion_id: Number(item.completion_id ?? 0),
          read_id: Number(item.read_id ?? 0),
          title: String(item.title ?? ""),
          author: String(item.author ?? ""),
          read_at: String(item.read_at ?? ""),
          anniversary_date: String(item.anniversary_date ?? ""),
          day_offset: Number(item.day_offset ?? 0),
          years_ago: Number(item.years_ago ?? 0),
          rating:
            typeof item.rating === "number" && Number.isFinite(item.rating)
              ? item.rating
              : null,
          review_excerpt: String(item.review_excerpt ?? ""),
        }))
      : [];
    const windowValue: "day" | "week" =
      result.window === "day" ? "day" : "week";
    return Response.json({
      reference_date: String(result.reference_date ?? ""),
      window: windowValue,
      items,
      count: typeof result.count === "number" ? result.count : items.length,
    });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
