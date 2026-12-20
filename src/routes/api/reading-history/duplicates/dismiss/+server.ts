import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";

const dismissErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Duplicate pair dismissal could not be saved.";

export const POST: RequestHandler = async ({ request }) => {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const rawIds = record.read_ids;
  if (
    !Array.isArray(rawIds) ||
    rawIds.length < 2 ||
    !rawIds.every((id) => typeof id === "number" && Number.isInteger(id) && id > 0)
  ) {
    return Response.json(
      { message: "Provide at least two valid read_ids to keep separate." },
      { status: 400 },
    );
  }

  try {
    const result = await engine<{
      dismissed: boolean;
      dismissed_pairs_count: number;
    }>("/api/reading-history/duplicates/dismiss", {
      method: "POST",
      body: JSON.stringify({ read_ids: rawIds }),
    });
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: dismissErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
