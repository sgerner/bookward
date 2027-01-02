import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { AuthorBacklistLocalStatus } from "../../authors/backlist/+server.js";
import type { StartedSeriesVolumeRole } from "../../reading-history/started-series/+server.js";

export type SeriesBacklistWorkItem = {
  work_id: string;
  title: string;
  author: string;
  first_publication_year: number | null;
  openlibrary_url: string;
  series_name: string;
  series_volume: string | null;
  series_role: StartedSeriesVolumeRole | null;
  local_status: AuthorBacklistLocalStatus;
  local_candidate_id: number | null;
  fills_missing_volume: boolean;
};

export type SeriesBacklistResponse = {
  status: "ok" | "not_found";
  series: string;
  canonical_key: string;
  author: string;
  missing_volumes: string[];
  total_works: number;
  offset: number;
  limit: number;
  has_more: boolean;
  next_offset: number | null;
  cached: boolean;
  unread_count: number;
  works: SeriesBacklistWorkItem[];
};

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Open Library series backlist could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const series = url.searchParams.get("series")?.trim() ?? "";
  const key = url.searchParams.get("key")?.trim() ?? "";
  if (!series && !key) {
    return Response.json(
      { message: "Series name or key is required." },
      { status: 400 },
    );
  }

  const params = new URLSearchParams();
  if (series) params.set("series", series);
  if (key) params.set("key", key);
  const author = url.searchParams.get("author")?.trim();
  const offset = url.searchParams.get("offset")?.trim();
  const limit = url.searchParams.get("limit")?.trim();
  if (author) params.set("author", author);
  if (offset) params.set("offset", offset);
  if (limit) params.set("limit", limit);

  try {
    const payload = await engine<SeriesBacklistResponse>(
      `/api/series/backlist?${params.toString()}`,
    );
    return Response.json(payload);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
