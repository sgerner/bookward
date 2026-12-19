import type { RequestHandler } from "./$types";
import {
  normalizeCustomListDetail,
  normalizeCustomListItem,
  parsePositiveRouteId,
} from "#lib/custom-lists.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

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
  const outbound: Record<string, unknown> = {};
  if (Object.prototype.hasOwnProperty.call(record, "note")) {
    outbound.note = record.note;
  }
  if (Object.prototype.hasOwnProperty.call(record, "position")) {
    outbound.position = record.position;
  }
  try {
    const payload = await engine<{ item?: unknown; list?: unknown }>(
      `/api/lists/${parsedListId.value}/items/${parsedItemId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(outbound),
      },
    );
    return Response.json({
      item: normalizeCustomListItem(payload?.item),
      list: normalizeCustomListDetail(payload?.list),
    });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error, "List item could not be updated.") },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedListId = parsePositiveRouteId(params.id, "List ID");
  if (!parsedListId.ok) {
    return Response.json({ message: parsedListId.message }, { status: 400 });
  }
  const parsedItemId = parsePositiveRouteId(params.itemId, "List item ID");
  if (!parsedItemId.ok) {
    return Response.json({ message: parsedItemId.message }, { status: 400 });
  }
  try {
    const payload = await engine<{
      deleted: boolean;
      id: number;
      list_id: number;
      positions?: Array<{ id: number; position: number }>;
    }>(`/api/lists/${parsedListId.value}/items/${parsedItemId.value}`, {
      method: "DELETE",
    });
    return Response.json(payload);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error, "List item could not be removed.") },
      { status: engineStatus(error) },
    );
  }
};
