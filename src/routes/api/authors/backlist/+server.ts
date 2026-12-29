import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

export type AuthorBacklistLocalStatus =
  | "unread"
  | "read"
  | "shortlist"
  | "discover"
  | "past_decisions";

export type AuthorBacklistWorkItem = {
  work_id: string;
  title: string;
  author: string;
  first_publication_year: number | null;
  openlibrary_url: string;
  local_status: AuthorBacklistLocalStatus;
  local_candidate_id: number | null;
};

export type AuthorBacklistResponse = {
  status: "ok" | "not_found";
  author: string;
  canonical_key: string;
  ol_author_id: string;
  ol_author_name: string;
  resolution_source: "verified_work" | "author_search" | "";
  total_works: number;
  offset: number;
  limit: number;
  has_more: boolean;
  next_offset: number | null;
  cached: boolean;
  unread_count: number;
  works: AuthorBacklistWorkItem[];
};

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Open Library backlist could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const role = (url.searchParams.get("role") ?? "author").trim().toLowerCase();
  if (role && role !== "author") {
    return Response.json(
      { message: "External backlist lookup is only available for authors." },
      { status: 400 },
    );
  }

  const author = url.searchParams.get("author")?.trim() ?? "";
  const key = url.searchParams.get("key")?.trim() ?? "";
  if (!author && !key) {
    return Response.json(
      { message: "Author name or key is required." },
      { status: 400 },
    );
  }

  const params = new URLSearchParams();
  if (author) params.set("author", author);
  if (key) params.set("key", key);
  const offset = url.searchParams.get("offset")?.trim();
  const limit = url.searchParams.get("limit")?.trim();
  if (offset) params.set("offset", offset);
  if (limit) params.set("limit", limit);

  try {
    const payload = await engine<AuthorBacklistResponse>(
      `/api/authors/backlist?${params.toString()}`,
    );
    return Response.json(payload);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
