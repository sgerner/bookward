import type { RequestHandler } from "./$types";
import { engineStatus, engine } from "#lib/server/engine.js";

export type StartedSeriesApiItem = {
  series_key: string;
  display_name: string;
  author: string;
  read_volumes: string[];
  latest_volume: string | null;
  read_count: number;
  discover_count: number;
  shortlist_count: number;
  upcoming_count: number;
  next_candidate_title: string | null;
  next_candidate_volume: string | null;
  note?: string;
  note_updated_at?: string | null;
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Started series could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const items = await engine<StartedSeriesApiItem[]>(
      "/api/reading-history/started-series",
    );
    return Response.json({ items });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
