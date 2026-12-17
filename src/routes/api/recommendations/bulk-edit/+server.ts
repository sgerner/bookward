import type { RequestHandler } from "./$types";
import {
  type BulkRecommendationsEditResponse,
  normalizeBulkRecommendationResponse,
  parseBulkPositiveIds,
  parseBulkRecommendationRestoreItems,
  parseBulkTagDeltaPayload,
} from "#lib/bulk-curation.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const editErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Bulk shortlist edit could not be saved.";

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
  const hasRestoreItems =
    Object.prototype.hasOwnProperty.call(record, "restore_items") &&
    record.restore_items !== undefined &&
    record.restore_items !== null;

  let forwardPayload: Record<string, unknown>;
  if (hasRestoreItems) {
    const parsedRestore = parseBulkRecommendationRestoreItems(record.restore_items);
    if (!parsedRestore.ok) {
      return Response.json({ message: parsedRestore.message }, { status: 400 });
    }
    forwardPayload = { restore_items: parsedRestore.value };
  } else {
    const parsedIds = parseBulkPositiveIds(record.ids);
    if (!parsedIds.ok) {
      return Response.json({ message: parsedIds.message }, { status: 400 });
    }
    const parsedAdd = parseBulkTagDeltaPayload(record.add_tags);
    if (!parsedAdd.ok) {
      return Response.json({ message: parsedAdd.message }, { status: 400 });
    }
    const parsedRemove = parseBulkTagDeltaPayload(record.remove_tags);
    if (!parsedRemove.ok) {
      return Response.json({ message: parsedRemove.message }, { status: 400 });
    }
    if (
      record.remove_from_shortlist !== undefined &&
      typeof record.remove_from_shortlist !== "boolean"
    ) {
      return Response.json(
        { message: "remove_from_shortlist must be a boolean." },
        { status: 400 },
      );
    }
    const removeFromShortlist = Boolean(record.remove_from_shortlist);
    if (
      parsedAdd.value.length === 0 &&
      parsedRemove.value.length === 0 &&
      !removeFromShortlist
    ) {
      return Response.json(
        {
          message:
            "Provide add_tags, remove_tags, or remove_from_shortlist to update.",
        },
        { status: 400 },
      );
    }
    forwardPayload = {
      ids: parsedIds.value,
      add_tags: parsedAdd.value,
      remove_tags: parsedRemove.value,
      remove_from_shortlist: removeFromShortlist,
    };
  }

  try {
    const updated = await engine<BulkRecommendationsEditResponse>(
      "/api/recommendations/bulk-edit",
      {
        method: "POST",
        body: JSON.stringify(forwardPayload),
      },
    );
    return Response.json(normalizeBulkRecommendationResponse(updated));
  } catch (error) {
    return Response.json(
      { message: editErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
