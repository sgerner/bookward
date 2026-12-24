import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { QuoteThemeTagCount } from "#lib/components/reader/types.js";

type QuoteTagsResponse = {
  tags: QuoteThemeTagCount[];
  total: number;
};

const tagsErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quote theme tags could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const result = await engine<QuoteTagsResponse>("/api/quotes/tags");
    const tags = Array.isArray(result.tags) ? result.tags : [];
    return Response.json({
      tags,
      total: typeof result.total === "number" ? result.total : tags.length,
    });
  } catch (error) {
    return Response.json(
      { message: tagsErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
