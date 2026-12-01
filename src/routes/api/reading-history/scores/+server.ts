import type { RequestHandler } from "./$types";
import { parseReadingHistoryScoreIds } from "#lib/page-state.js";
import { engineStatus, engine } from "#lib/server/engine.js";

type ReadingHistoryScore = {
  id: number;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Reading history scores could not be loaded.";

const MAX_SCORE_LIMIT = 200;

export const GET: RequestHandler = async ({ url }) => {
  const hasIds = url.searchParams.has("ids");
  const hasOffset = url.searchParams.has("offset");
  const hasLimit = url.searchParams.has("limit");

  if (hasIds) {
    const parsedIds = parseReadingHistoryScoreIds(
      url.searchParams.getAll("ids"),
      MAX_SCORE_LIMIT,
    );
    if (!parsedIds.ok) {
      return Response.json({ message: parsedIds.message }, { status: 400 });
    }
    if (hasOffset || hasLimit) {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? MAX_SCORE_LIMIT);
      if (
        !Number.isInteger(offset) ||
        offset < 0 ||
        !Number.isInteger(limit) ||
        limit < 1 ||
        limit > MAX_SCORE_LIMIT
      ) {
        return Response.json({ message: "Invalid reading history score range." }, { status: 400 });
      }
    }
    try {
      const scores = await engine<ReadingHistoryScore[]>(
        `/api/reading-history/scores?ids=${parsedIds.ids.join(",")}`,
      );
      return Response.json({ scores });
    } catch (error) {
      return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
    }
  }

  const offset = Number(url.searchParams.get("offset") ?? 0);
  const limit = Number(url.searchParams.get("limit") ?? MAX_SCORE_LIMIT);
  if (
    !Number.isInteger(offset) ||
    offset < 0 ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > MAX_SCORE_LIMIT
  ) {
    return Response.json({ message: "Invalid reading history score range." }, { status: 400 });
  }

  try {
    const scores = await engine<ReadingHistoryScore[]>(
      `/api/reading-history/scores?offset=${offset}&limit=${limit}`,
    );
    return Response.json({ scores });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
