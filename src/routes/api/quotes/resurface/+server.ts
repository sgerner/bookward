import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type {
  BookQuoteReviewAction,
  BookQuoteSearchResult,
} from "#lib/components/reader/types.js";
import {
  MAX_BOOK_QUOTE_TAG_LENGTH,
  QUOTE_TAG_LENGTH_MESSAGE,
  normalizeBookQuoteTag,
  parseBookQuoteReviewAction,
} from "#lib/reading-history-quotes.js";

type QuoteResurfaceResponse = {
  quote: BookQuoteSearchResult | null;
  total: number;
  due_count?: number;
  retired_count?: number;
  mastered_count?: number;
  archived_count?: number;
  is_due?: boolean;
  next_due_at?: string;
  reviewed_quote?: BookQuoteSearchResult | null;
};

function normalizeResurfaceResponse(
  result: QuoteResurfaceResponse,
): Record<string, unknown> {
  const quote = result.quote ?? null;
  const total = typeof result.total === "number" ? result.total : quote ? 1 : 0;
  const dueCount = typeof result.due_count === "number" ? result.due_count : total;
  const masteredCount =
    typeof result.mastered_count === "number" ? result.mastered_count : 0;
  const archivedCount =
    typeof result.archived_count === "number" ? result.archived_count : 0;
  const retiredCount =
    typeof result.retired_count === "number"
      ? result.retired_count
      : masteredCount + archivedCount;
  const isDue =
    typeof result.is_due === "boolean"
      ? result.is_due
      : Boolean(quote && dueCount > 0);
  const payload: Record<string, unknown> = {
    quote,
    total,
    due_count: dueCount,
    retired_count: retiredCount,
    mastered_count: masteredCount,
    archived_count: archivedCount,
    is_due: isDue,
  };
  if (typeof result.next_due_at === "string") {
    payload.next_due_at = result.next_due_at;
  }
  if (result.reviewed_quote !== undefined) {
    payload.reviewed_quote = result.reviewed_quote;
  }
  return payload;
}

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

  const tagParam = url.searchParams.get("tag");
  if (tagParam !== null && tagParam.trim() !== "") {
    const normalizedTag = normalizeBookQuoteTag(tagParam);
    if (normalizedTag.length > MAX_BOOK_QUOTE_TAG_LENGTH) {
      return Response.json(
        { message: QUOTE_TAG_LENGTH_MESSAGE },
        { status: 400 },
      );
    }
    if (normalizedTag) {
      params.set("tag", normalizedTag);
    }
  }

  const queryString = params.toString();
  const path = queryString
    ? `/api/quotes/resurface?${queryString}`
    : "/api/quotes/resurface";

  try {
    const result = await engine<QuoteResurfaceResponse>(path);
    return Response.json(normalizeResurfaceResponse(result));
  } catch (error) {
    return Response.json(
      { message: resurfaceErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const POST: RequestHandler = async ({ request, url }) => {
  let excludeId: number | null = null;
  let tag: string | null = null;
  let quoteId: number | null = null;
  let action: BookQuoteReviewAction | null = null;
  let reviewCount: number | null = null;
  const queryTag = url.searchParams.get("tag");
  if (queryTag !== null && queryTag.trim() !== "") {
    const normalizedQueryTag = normalizeBookQuoteTag(queryTag);
    if (normalizedQueryTag.length > MAX_BOOK_QUOTE_TAG_LENGTH) {
      return Response.json(
        { message: QUOTE_TAG_LENGTH_MESSAGE },
        { status: 400 },
      );
    }
    tag = normalizedQueryTag || null;
  }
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
    const record = body as Record<string, unknown>;
    const rawExcludeId = record.exclude_id;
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
    const rawTag = record.tag;
    if (rawTag !== undefined && rawTag !== null) {
      if (typeof rawTag !== "string") {
        return Response.json(
          { message: "tag must be a string." },
          { status: 400 },
        );
      }
      const normalizedTag = normalizeBookQuoteTag(rawTag);
      if (normalizedTag.length > MAX_BOOK_QUOTE_TAG_LENGTH) {
        return Response.json(
          { message: QUOTE_TAG_LENGTH_MESSAGE },
          { status: 400 },
        );
      }
      tag = normalizedTag || null;
    }
    const rawQuoteId = record.quote_id;
    if (rawQuoteId !== undefined && rawQuoteId !== null) {
      if (
        typeof rawQuoteId !== "number" ||
        !Number.isInteger(rawQuoteId) ||
        rawQuoteId <= 0
      ) {
        return Response.json(
          { message: "quote_id must be a positive integer." },
          { status: 400 },
        );
      }
      quoteId = rawQuoteId;
    }
    const rawReviewCount = record.review_count;
    if (rawReviewCount !== undefined && rawReviewCount !== null) {
      if (
        typeof rawReviewCount !== "number" ||
        !Number.isInteger(rawReviewCount) ||
        rawReviewCount < 0
      ) {
        return Response.json(
          { message: "review_count must be a non-negative integer." },
          { status: 400 },
        );
      }
      reviewCount = rawReviewCount;
    }
    const rawAction = record.action;
    if (rawAction !== undefined && rawAction !== null && rawAction !== "") {
      const parsedAction = parseBookQuoteReviewAction(rawAction);
      if (!parsedAction.ok) {
        return Response.json({ message: parsedAction.message }, { status: 400 });
      }
      action = parsedAction.value;
    }
  }

  if (action !== null && quoteId === null) {
    return Response.json(
      { message: "quote_id must be a positive integer when action is provided." },
      { status: 400 },
    );
  }
  if (quoteId !== null && action === null) {
    return Response.json(
      { message: "action is required when quote_id is provided." },
      { status: 400 },
    );
  }

  const requestBody: Record<string, unknown> = {};
  if (excludeId !== null) {
    requestBody.exclude_id = excludeId;
  }
  if (tag !== null) {
    requestBody.tag = tag;
  }
  if (quoteId !== null) {
    requestBody.quote_id = quoteId;
  }
  if (action !== null) {
    requestBody.action = action;
  }
  if (reviewCount !== null) {
    requestBody.review_count = reviewCount;
  }

  try {
    const result = await engine<QuoteResurfaceResponse>("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify(requestBody),
    });
    return Response.json(normalizeResurfaceResponse(result));
  } catch (error) {
    return Response.json(
      { message: resurfaceErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
