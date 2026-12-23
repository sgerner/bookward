import type { RequestHandler } from "./$types";
import {
  type BulkReadingHistoryEditResponse,
  normalizeBulkReadingHistoryResponse,
  parseBulkPositiveIds,
  parseBulkReadingHistoryRestoreItems,
  parseBulkTagDeltaPayload,
} from "#lib/bulk-curation.js";
import {
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "#lib/world-coverage.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const editErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Bulk reading history edit could not be saved.";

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
    const parsedRestore = parseBulkReadingHistoryRestoreItems(record.restore_items);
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
    let exclude: boolean | undefined;
    if (
      record.exclude_from_recommendations !== undefined &&
      record.exclude_from_recommendations !== null
    ) {
      if (typeof record.exclude_from_recommendations !== "boolean") {
        return Response.json(
          { message: "exclude_from_recommendations must be a boolean." },
          { status: 400 },
        );
      }
      exclude = record.exclude_from_recommendations;
    }
    const hasOriginalLanguage = Object.prototype.hasOwnProperty.call(
      record,
      "original_language",
    );
    const hasCountry = Object.prototype.hasOwnProperty.call(record, "country");
    let originalLanguage: string | null | undefined;
    let country: string | null | undefined;
    if (hasOriginalLanguage) {
      const parsedLang = parseOriginalLanguagePayload(record.original_language);
      if (!parsedLang.ok) {
        return Response.json({ message: parsedLang.message }, { status: 400 });
      }
      originalLanguage = parsedLang.value;
    }
    if (hasCountry) {
      const parsedCountry = parseCountryPayload(record.country);
      if (!parsedCountry.ok) {
        return Response.json({ message: parsedCountry.message }, { status: 400 });
      }
      country = parsedCountry.value;
    }
    if (
      parsedAdd.value.length === 0 &&
      parsedRemove.value.length === 0 &&
      exclude === undefined &&
      !hasOriginalLanguage &&
      !hasCountry
    ) {
      return Response.json(
        {
          message:
            "Provide add_tags, remove_tags, exclude_from_recommendations, original_language, or country to update.",
        },
        { status: 400 },
      );
    }
    forwardPayload = {
      ids: parsedIds.value,
      add_tags: parsedAdd.value,
      remove_tags: parsedRemove.value,
      ...(exclude !== undefined ? { exclude_from_recommendations: exclude } : {}),
      ...(hasOriginalLanguage ? { original_language: originalLanguage } : {}),
      ...(hasCountry ? { country } : {}),
    };
  }

  try {
    const updated = await engine<BulkReadingHistoryEditResponse>(
      "/api/reading-history/bulk-edit",
      {
        method: "POST",
        body: JSON.stringify(forwardPayload),
      },
    );
    return Response.json(normalizeBulkReadingHistoryResponse(updated));
  } catch (error) {
    return Response.json(
      { message: editErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
