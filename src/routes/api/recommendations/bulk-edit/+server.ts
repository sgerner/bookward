import type { RequestHandler } from "./$types";
import { parseBookFormatPayload } from "#lib/book-format.js";
import { parseShelfLocationPayload } from "#lib/shelf-acquisition.js";
import {
  type BulkCandidateEditResponse,
  normalizeBulkCandidateEditResponse,
  parseBulkCandidateRestoreItems,
  parseBulkPositiveIds,
  parseBulkTagDeltaPayload,
} from "#lib/bulk-curation.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const editErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Bulk shortlist edit could not be saved.";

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
    const parsedRestore = parseBulkCandidateRestoreItems(record.restore_items);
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

    let owned: boolean | undefined;
    if (record.owned !== undefined && record.owned !== null) {
      if (typeof record.owned !== "boolean") {
        return Response.json(
          { message: "owned must be a boolean." },
          { status: 400 },
        );
      }
      owned = record.owned;
    }

    const hasBookFormat = Object.prototype.hasOwnProperty.call(
      record,
      "book_format",
    );
    let bookFormat: string | null | undefined;
    if (hasBookFormat) {
      const parsedFormat = parseBookFormatPayload(record.book_format);
      if (!parsedFormat.ok) {
        return Response.json({ message: parsedFormat.message }, { status: 400 });
      }
      bookFormat = parsedFormat.value;
    }

    const hasShelfLocation = Object.prototype.hasOwnProperty.call(
      record,
      "shelf_location",
    );
    let shelfLocation: string | null | undefined;
    if (hasShelfLocation) {
      const parsedShelf = parseShelfLocationPayload(record.shelf_location);
      if (!parsedShelf.ok) {
        return Response.json({ message: parsedShelf.message }, { status: 400 });
      }
      shelfLocation = parsedShelf.value;
    }

    let addToListId: number | undefined;
    if (record.add_to_list_id !== undefined && record.add_to_list_id !== null) {
      if (
        typeof record.add_to_list_id !== "number" ||
        !Number.isInteger(record.add_to_list_id) ||
        record.add_to_list_id <= 0
      ) {
        return Response.json(
          { message: "add_to_list_id must be a positive integer." },
          { status: 400 },
        );
      }
      addToListId = record.add_to_list_id;
    }

    if (
      parsedAdd.value.length === 0 &&
      parsedRemove.value.length === 0 &&
      owned === undefined &&
      !hasBookFormat &&
      !hasShelfLocation &&
      addToListId === undefined
    ) {
      return Response.json(
        {
          message:
            "Provide add_tags, remove_tags, owned, book_format, shelf_location, or add_to_list_id to update.",
        },
        { status: 400 },
      );
    }

    forwardPayload = {
      ids: parsedIds.value,
      add_tags: parsedAdd.value,
      remove_tags: parsedRemove.value,
      ...(owned !== undefined ? { owned } : {}),
      ...(hasBookFormat ? { book_format: bookFormat } : {}),
      ...(hasShelfLocation ? { shelf_location: shelfLocation } : {}),
      ...(addToListId !== undefined ? { add_to_list_id: addToListId } : {}),
    };
  }

  try {
    const updated = await engine<BulkCandidateEditResponse>(
      "/api/recommendations/bulk-edit",
      {
        method: "POST",
        body: JSON.stringify(forwardPayload),
      },
    );
    return Response.json(normalizeBulkCandidateEditResponse(updated));
  } catch (error) {
    return Response.json(
      { message: editErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
