import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { BookQuoteSearchResult } from "#lib/components/reader/types.js";

type QuoteResurfaceResponse = {
  quote: BookQuoteSearchResult | null;
  total: number;
};

const resurfaceErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Could not load a saved quote.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();

  const excludeIdParam = url.searchParams.get("exclude_id");
  if (excludeIdParam !== null && excludeIdParam.trim() !== "") {
    const trimmed = excludeIdParam.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) {
      return Response.json(
        { message: "exclude_id must be a positive integer." },
        { status: 400 },
      );
    }
    params.set("exclude_id", trimmed);
  }

  const markSurfacedParam = url.searchParams.get("mark_surfaced");
  if (markSurfacedParam !== null && markSurfacedParam.trim() !== "") {
    const normalized = markSurfacedParam.trim().toLowerCase();
    if (normalized === "1" || normalized === "true") {
      params.set("mark_surfaced", "true");
    } else if (normalized === "0" || normalized === "false") {
      params.set("mark_surfaced", "false");
    } else {
      return Response.json(
        { message: "mark_surfaced must be a boolean." },
        { status: 400 },
      );
    }
  }

  const queryString = params.toString();
  const path = queryString
    ? `/api/quotes/resurface?${queryString}`
    : "/api/quotes/resurface";

  try {
    const result = await engine<QuoteResurfaceResponse>(path);
    return Response.json({
      quote: result.quote ?? null,
      total: typeof result.total === "number" ? result.total : result.quote ? 1 : 0,
    });
  } catch (error) {
    return Response.json(
      { message: resurfaceErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
