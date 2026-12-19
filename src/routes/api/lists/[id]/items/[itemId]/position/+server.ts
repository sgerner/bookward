import type { RequestHandler } from "./$types";
import { parsePositiveRouteId } from "#lib/custom-lists.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "List item position could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedListId = parsePositiveRouteId(params.id, "List ID");
  if (!parsedListId.ok) {
    return Response.json({ message: parsedListId.message }, { status: 400 });
  }
  const parsedItemId = parsePositiveRouteId(params.itemId, "List item ID");
  if (!parsedItemId.ok) {
    return Response.json({ message: parsedItemId.message }, { status: 400 });
  }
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
  const rawPos = record.position;
  if (typeof rawPos !== "number" || !Number.isInteger(rawPos) || rawPos < 1) {
    return Response.json(
      { message: "List item position must be a positive integer." },
      { status: 400 },
    );
  }
  try {
    const payload = await engine<{
      id: number;
      list_id: number;
      position: number;
      positions: Array<{ id: number; position: number }>;
    }>(
      `/api/lists/${parsedListId.value}/items/${parsedItemId.value}/position`,
      {
        method: "PUT",
        body: JSON.stringify({ position: rawPos }),
      },
    );
    return Response.json(payload);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
