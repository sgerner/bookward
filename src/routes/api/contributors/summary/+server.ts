import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type {
  AuthorSummaryCandidateItem,
  AuthorSummaryReadItem,
} from "../../authors/summary/+server.js";

export type ContributorRole = "narrator" | "translator";

export type ContributorSummaryReadItem = AuthorSummaryReadItem;

export type ContributorSummaryCandidateItem = AuthorSummaryCandidateItem;

export type ContributorSummaryResponse = {
  role: ContributorRole;
  display_name: string;
  canonical_key: string;
  note?: string;
  note_updated_at?: string | null;
  read_count: number;
  average_rating: number | null;
  counts: {
    read: number;
    shortlist: number;
    discover: number;
    past_decisions: number;
  };
  read: ContributorSummaryReadItem[];
  shortlist: ContributorSummaryCandidateItem[];
  discover: ContributorSummaryCandidateItem[];
  past_decisions: ContributorSummaryCandidateItem[];
};

const MAX_CONTRIBUTOR_QUERY_LENGTH = 256;

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Contributor profile could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const rawRole = url.searchParams.get("role")?.trim().toLowerCase() ?? "";
  if (rawRole !== "narrator" && rawRole !== "translator") {
    return Response.json(
      { message: "Contributor role must be 'narrator' or 'translator'." },
      { status: 400 },
    );
  }
  const name = url.searchParams.get("name")?.trim() ?? "";
  const key = url.searchParams.get("key")?.trim() ?? "";
  if (!name && !key) {
    return Response.json(
      { message: "Contributor name or key is required." },
      { status: 400 },
    );
  }
  if (
    name.length > MAX_CONTRIBUTOR_QUERY_LENGTH ||
    key.length > MAX_CONTRIBUTOR_QUERY_LENGTH
  ) {
    return Response.json(
      { message: "Contributor query is too long." },
      { status: 400 },
    );
  }
  const params = new URLSearchParams({ role: rawRole });
  if (name) params.set("name", name);
  if (key) params.set("key", key);
  try {
    const summary = await engine<ContributorSummaryResponse>(
      `/api/contributors/summary?${params.toString()}`,
    );
    return Response.json(summary);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
