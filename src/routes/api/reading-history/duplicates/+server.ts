import type { RequestHandler } from "./$types";
import type { DuplicateScanResponse } from "#lib/reading-history-duplicates.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const scanErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Duplicate reading history entries could not be scanned.";

export const GET: RequestHandler = async ({ url }) => {
  const includeDismissed =
    url.searchParams.get("include_dismissed") === "true" ||
    url.searchParams.get("include_dismissed") === "1";
  const path = includeDismissed
    ? "/api/reading-history/duplicates?include_dismissed=true"
    : "/api/reading-history/duplicates";
  try {
    const result = await engine<DuplicateScanResponse>(path);
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: scanErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
