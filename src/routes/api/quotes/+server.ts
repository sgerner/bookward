import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { BookQuoteSearchResult } from "#lib/components/reader/types.js";
import {
  MAX_BOOK_QUOTE_TAG_LENGTH,
  QUOTE_TAG_LENGTH_MESSAGE,
  normalizeBookQuoteTag,
  parseBookQuoteReviewStateFilter,
} from "#lib/reading-history-quotes.js";

type QuoteSearchResponse = {
  quotes: BookQuoteSearchResult[];
  total: number;
};

const searchErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quotes could not be searched.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();
  const q = url.searchParams.get("q");
  if (q !== null) {
    params.set("q", q);
  }

  const readIdParam = url.searchParams.get("read_id");
  if (readIdParam !== null && readIdParam.trim() !== "") {
    const trimmed = readIdParam.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) {
      return Response.json(
        { message: "read_id must be a positive integer." },
        { status: 400 },
      );
    }
    params.set("read_id", trimmed);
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

  const reviewStateParam = url.searchParams.get("review_state");
  if (reviewStateParam !== null && reviewStateParam.trim() !== "") {
    const parsedReviewState = parseBookQuoteReviewStateFilter(reviewStateParam);
    if (!parsedReviewState.ok) {
      return Response.json(
        { message: parsedReviewState.message },
        { status: 400 },
      );
    }
    if (parsedReviewState.value) {
      params.set("review_state", parsedReviewState.value);
    }
  }

  const limitParam = url.searchParams.get("limit");
  if (limitParam !== null && limitParam.trim() !== "") {
    const trimmed = limitParam.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) {
      return Response.json(
        { message: "limit must be between 1 and 200." },
        { status: 400 },
      );
    }
    const parsedLimit = Number(trimmed);
    if (!Number.isSafeInteger(parsedLimit) || parsedLimit < 1 || parsedLimit > 200) {
      return Response.json(
        { message: "limit must be between 1 and 200." },
        { status: 400 },
      );
    }
    params.set("limit", String(parsedLimit));
  }

  const queryString = params.toString();
  const path = queryString ? `/api/quotes?${queryString}` : "/api/quotes";

  try {
    const result = await engine<QuoteSearchResponse>(path);
    return Response.json({
      quotes: result.quotes ?? [],
      total: result.total ?? (result.quotes?.length ?? 0),
    });
  } catch (error) {
    return Response.json(
      { message: searchErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
