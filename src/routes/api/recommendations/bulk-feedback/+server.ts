import type { RequestHandler } from "./$types";
import { parseBulkPositiveIds } from "#lib/bulk-curation.js";
import {
  normalizeDeferReason,
  normalizeDeferUntil,
} from "#lib/deferrals.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const ALLOWED_ACTIONS = new Set(["save", "reject", "restore", "maybe_later"]);

const feedbackErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Bulk shortlist action could not be saved.";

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
  const parsedIds = parseBulkPositiveIds(record.ids);
  if (!parsedIds.ok) {
    return Response.json({ message: parsedIds.message }, { status: 400 });
  }

  const action =
    typeof record.action === "string" ? record.action.trim() : "";
  if (!ALLOWED_ACTIONS.has(action)) {
    return Response.json(
      { message: "action must be 'save', 'reject', 'restore', or 'maybe_later'." },
      { status: 400 },
    );
  }

  const forwardPayload: Record<string, unknown> = {
    ids: parsedIds.value,
    action,
  };

  if (action === "maybe_later") {
    const deferUntil = normalizeDeferUntil(record.defer_until);
    if (!deferUntil) {
      return Response.json(
        { message: "Choose a valid return date to snooze selected books." },
        { status: 400 },
      );
    }
    forwardPayload.defer_until = deferUntil;
    const deferReason = normalizeDeferReason(record.defer_reason) ?? "date";
    forwardPayload.defer_reason = deferReason;
    if (typeof record.timezone === "string" && record.timezone.trim()) {
      forwardPayload.timezone = record.timezone.trim();
    }
  } else if (
    record.defer_until !== undefined ||
    record.defer_reason !== undefined
  ) {
    return Response.json(
      { message: "defer_until and defer_reason are only supported for maybe_later actions." },
      { status: 400 },
    );
  }

  try {
    const result = await engine<Record<string, unknown>>(
      "/api/recommendations/bulk-feedback",
      {
        method: "POST",
        body: JSON.stringify(forwardPayload),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: feedbackErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
