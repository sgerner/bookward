import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { AuthorBacklistShortlistResponse } from "../../../authors/backlist/shortlist/+server.js";

export type SeriesBacklistShortlistResponse = AuthorBacklistShortlistResponse;

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book could not be added to your Shortlist.";

export const POST: RequestHandler = async ({ request }) => {
  let body: Record<string, unknown> | null = null;
  try {
    const parsed = await request.json();
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      body = parsed as Record<string, unknown>;
    }
  } catch {
    body = null;
  }

  const title = typeof body?.title === "string" ? body.title.trim() : "";
  const author = typeof body?.author === "string" ? body.author.trim() : "";
  if (!title || !author) {
    return Response.json(
      { message: "Book title and author are required." },
      { status: 400 },
    );
  }

  const workId =
    typeof body?.work_id === "string" && body.work_id.trim()
      ? body.work_id.trim()
      : null;
  const firstPublicationYear =
    typeof body?.first_publication_year === "number" &&
    Number.isInteger(body.first_publication_year)
      ? body.first_publication_year
      : null;
  const seriesName =
    typeof body?.series_name === "string" && body.series_name.trim()
      ? body.series_name.trim()
      : null;
  const seriesVolume =
    typeof body?.series_volume === "string" && body.series_volume.trim()
      ? body.series_volume.trim()
      : null;

  try {
    const result = await engine<SeriesBacklistShortlistResponse>(
      "/api/series/backlist/shortlist",
      {
        method: "POST",
        body: JSON.stringify({
          title,
          author,
          work_id: workId,
          first_publication_year: firstPublicationYear,
          series_name: seriesName,
          series_volume: seriesVolume,
        }),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
