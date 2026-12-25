import type { RequestHandler } from "./$types";
import type { AlternateCoverOption } from "#lib/cover-url.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CoverSearchResponse = {
  query: string;
  results: AlternateCoverOption[];
};

const searchErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Alternate covers could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const q = (url.searchParams.get("q") ?? "").trim();
  const title = (url.searchParams.get("title") ?? "").trim();
  const author = (url.searchParams.get("author") ?? "").trim();
  const isbn = (url.searchParams.get("isbn") ?? "").trim();
  const openlibraryWorkId = (
    url.searchParams.get("openlibrary_work_id") ?? ""
  ).trim();
  const rawLimit = url.searchParams.get("limit");

  if (!q && !title && !isbn && !openlibraryWorkId) {
    return Response.json(
      {
        message:
          "Provide a title, author, ISBN, search query, or Open Library work ID.",
      },
      { status: 400 },
    );
  }

  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (title) params.set("title", title);
  if (author) params.set("author", author);
  if (isbn) params.set("isbn", isbn);
  if (openlibraryWorkId) params.set("openlibrary_work_id", openlibraryWorkId);
  if (rawLimit !== null && rawLimit.trim() !== "") {
    const parsedLimit = Number.parseInt(rawLimit, 10);
    if (!Number.isFinite(parsedLimit) || parsedLimit < 1 || parsedLimit > 24) {
      return Response.json(
        { message: "limit must be a whole number between 1 and 24." },
        { status: 400 },
      );
    }
    params.set("limit", String(parsedLimit));
  }

  try {
    const payload = await engine<CoverSearchResponse>(
      `/api/covers/search?${params.toString()}`,
    );
    return Response.json({
      query: payload.query ?? "",
      results: Array.isArray(payload.results) ? payload.results : [],
    });
  } catch (error) {
    return Response.json(
      { message: searchErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
