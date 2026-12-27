import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

export type ProfileRole = "author" | "narrator" | "translator";

export type AuthorSummaryReadItem = {
  id: number;
  title: string;
  author: string;
  additional_authors: string | null;
  rating: number | null;
  read_at: string | null;
  series_label: string | null;
  series_name: string | null;
  series_volume: string | null;
  exclude_from_recommendations: boolean;
  tags: string[];
};

export type AuthorSummaryCandidateItem = {
  id: number;
  title: string;
  author: string;
  status: string;
  release_date: string | null;
  date_kind: string | null;
  first_publication_year: number | null;
  release_status: "published" | "upcoming" | null;
  series_label: string | null;
  series_name: string | null;
  series_volume: string | null;
  series_continuation: boolean;
  score: number | null;
  cover_url: string | null;
  source_name: string | null;
  recommendation_run_id: number | null;
};

export type AuthorSummaryResponse = {
  display_name: string;
  canonical_key: string;
  followed: boolean;
  muted: boolean;
  note?: string;
  note_updated_at?: string | null;
  read_count: number;
  average_rating: number | null;
  upcoming_count: number;
  counts: {
    read: number;
    shortlist: number;
    discover: number;
    past_decisions: number;
  };
  read: AuthorSummaryReadItem[];
  shortlist: AuthorSummaryCandidateItem[];
  discover: AuthorSummaryCandidateItem[];
  past_decisions: AuthorSummaryCandidateItem[];
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Author backlist could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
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
  const role = url.searchParams.get("role");
  if (role) params.set("role", role);
  try {
    const summary = await engine<AuthorSummaryResponse>(
      `/api/authors/summary?${params.toString()}`,
    );
    return Response.json(summary);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
