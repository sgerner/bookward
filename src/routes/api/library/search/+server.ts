import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import {
  LIBRARY_SEARCH_MAX_QUERY_LENGTH,
  createEmptyLibrarySearchResponse,
  parseLibrarySearchLimit,
  parseLibrarySearchTypes,
  type LibrarySearchResponse,
} from "#lib/library-search.js";

const searchErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Library could not be searched.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();

  const q = url.searchParams.get("q");
  if (q !== null) {
    if (q.trim().length > LIBRARY_SEARCH_MAX_QUERY_LENGTH) {
      return Response.json(
        {
          message: `q must be ${LIBRARY_SEARCH_MAX_QUERY_LENGTH} characters or fewer.`,
        },
        { status: 400 },
      );
    }
    params.set("q", q);
  }

  const typesParam = url.searchParams.get("types");
  if (typesParam !== null && typesParam.trim() !== "") {
    const parsedTypes = parseLibrarySearchTypes(typesParam);
    if (!parsedTypes.ok) {
      return Response.json({ message: parsedTypes.message }, { status: 400 });
    }
    params.set("types", parsedTypes.value.join(","));
  }

  const limitParam = url.searchParams.get("limit");
  if (limitParam !== null && limitParam.trim() !== "") {
    const parsedLimit = parseLibrarySearchLimit(limitParam);
    if (!parsedLimit.ok) {
      return Response.json({ message: parsedLimit.message }, { status: 400 });
    }
    if (parsedLimit.value !== null) {
      params.set("limit", String(parsedLimit.value));
    }
  }

  const queryString = params.toString();
  const path = queryString
    ? `/api/library/search?${queryString}`
    : "/api/library/search";

  try {
    const result = await engine<LibrarySearchResponse>(path);
    const fallback = createEmptyLibrarySearchResponse(
      typeof result?.query === "string" ? result.query : (q ?? "").trim(),
    );
    return Response.json({
      query: fallback.query,
      min_query_length:
        typeof result?.min_query_length === "number"
          ? result.min_query_length
          : fallback.min_query_length,
      groups: {
        books: result?.groups?.books ?? fallback.groups.books,
        quotes: result?.groups?.quotes ?? fallback.groups.quotes,
        notes: result?.groups?.notes ?? fallback.groups.notes,
        lists: result?.groups?.lists ?? fallback.groups.lists,
      },
      total: typeof result?.total === "number" ? result.total : 0,
    });
  } catch (error) {
    return Response.json(
      { message: searchErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
