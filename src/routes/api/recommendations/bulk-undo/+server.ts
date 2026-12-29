import type { RequestHandler } from "./$types";
import { MAX_BULK_CURATION_IDS } from "#lib/bulk-curation.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const undoErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Bulk shortlist action could not be undone.";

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
  if (
    !Array.isArray(record.decisions) ||
    record.decisions.length === 0 ||
    record.decisions.length > MAX_BULK_CURATION_IDS
  ) {
    return Response.json(
      {
        message: `Select between 1 and ${MAX_BULK_CURATION_IDS} decisions to undo.`,
      },
      { status: 400 },
    );
  }

  const decisions: Array<{ id: number; decision_id: number }> = [];
  for (const entry of record.decisions) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      return Response.json(
        { message: "Invalid decisions entry." },
        { status: 400 },
      );
    }
    const item = entry as Record<string, unknown>;
    if (
      typeof item.id !== "number" ||
      !Number.isInteger(item.id) ||
      item.id <= 0 ||
      typeof item.decision_id !== "number" ||
      !Number.isInteger(item.decision_id) ||
      item.decision_id <= 0
    ) {
      return Response.json(
        { message: "Decision IDs must be positive integers." },
        { status: 400 },
      );
    }
    decisions.push({ id: item.id, decision_id: item.decision_id });
  }

  try {
    const result = await engine<Record<string, unknown>>(
      "/api/recommendations/bulk-undo",
      {
        method: "POST",
        body: JSON.stringify({ decisions }),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: undoErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
