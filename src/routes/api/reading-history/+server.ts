import type { RequestHandler } from "./$types";
import type { ReadCompletion } from "#lib/components/reader/types.js";
import type { ReviewDimensions } from "#lib/review-dimensions.js";
import { engineStatus, engine } from "#lib/server/engine.js";

type ReadingHistoryItem = {
  id: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
  review?: string;
  review_dimensions?: ReviewDimensions;
  tags?: string[];
  page_count: number | null;
  genres: string[];
  cover_url?: string | null;
  series_label?: string | null;
  series_name?: string | null;
  series_volume?: string | null;
  series_key?: string | null;
  completions?: ReadCompletion[];
  rank_score: number | null;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Reading history could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const items = await engine<ReadingHistoryItem[]>("/api/reading-history");
    return Response.json({ items });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
