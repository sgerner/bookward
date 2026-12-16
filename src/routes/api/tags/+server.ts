import type { RequestHandler } from "./$types";
import {
  normalizePersonalTagSummaries,
  type PersonalTagSummary,
} from "#lib/personal-tags.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type TagsSummaryResponse = {
  tags?: PersonalTagSummary[];
};

const loadErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Personal tags could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const payload = await engine<TagsSummaryResponse>("/api/tags");
    return Response.json({
      tags: normalizePersonalTagSummaries(payload?.tags),
    });
  } catch (error) {
    return Response.json(
      { message: loadErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
