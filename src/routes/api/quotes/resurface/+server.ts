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

export const POST: RequestHandler = async ({ request }) => {
  let excludeId: number | null = null;
  const rawBody = (await request.text()).trim();
  if (rawBody !== "") {
    let body: unknown;
    try {
      body = JSON.parse(rawBody);
    } catch {
      return Response.json(
        { message: "Send a valid JSON request body." },
        { status: 400 },
      );
    }
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return Response.json(
        { message: "Send a valid JSON request body." },
        { status: 400 },
      );
    }
    const rawExcludeId = (body as Record<string, unknown>).exclude_id;
    if (rawExcludeId !== undefined && rawExcludeId !== null) {
      if (
        typeof rawExcludeId !== "number" ||
        !Number.isInteger(rawExcludeId) ||
        rawExcludeId <= 0
      ) {
        return Response.json(
          { message: "exclude_id must be a positive integer." },
          { status: 400 },
        );
      }
      excludeId = rawExcludeId;
    }
  }

  try {
    const result = await engine<QuoteResurfaceResponse>("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify(excludeId !== null ? { exclude_id: excludeId } : {}),
    });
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
