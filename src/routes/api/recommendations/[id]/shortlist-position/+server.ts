import type { RequestHandler } from "./$types";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { normalizeShortlistPosition } from "#lib/shortlist-picker.js";

type CandidateShortlistPositionResponse = {
  id: number;
  shortlist_position: number | null;
  status: string;
  positions?: Array<{ id: number; shortlist_position: number | null }>;
  job_id: string | null;
};

const SHORTLIST_POSITION_VALIDATION_MESSAGE =
  "Shortlist position must be a positive integer or null.";

const updateErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Shortlist position could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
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
  if (!Object.prototype.hasOwnProperty.call(record, "shortlist_position")) {
    return Response.json(
      { message: SHORTLIST_POSITION_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  const rawPos = record.shortlist_position;
  let nextPosition: number | null;
  if (rawPos === null) {
    nextPosition = null;
  } else if (
    typeof rawPos === "number" &&
    Number.isInteger(rawPos) &&
    rawPos >= 1
  ) {
    nextPosition = rawPos;
  } else {
    return Response.json(
      { message: SHORTLIST_POSITION_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  try {
    const updated = await engine<CandidateShortlistPositionResponse>(
      `/api/recommendations/${parsedId.value}/shortlist-position`,
      {
        method: "PUT",
        body: JSON.stringify({ shortlist_position: nextPosition }),
      },
    );
    const positions = Array.isArray(updated.positions)
      ? updated.positions
          .filter(
            (entry): entry is { id: number; shortlist_position: number | null } =>
              Boolean(entry) &&
              typeof entry.id === "number" &&
              Number.isInteger(entry.id) &&
              entry.id > 0,
          )
          .map((entry) => ({
            id: entry.id,
            shortlist_position: normalizeShortlistPosition(
              entry.shortlist_position,
            ),
          }))
      : [];
    return Response.json({
      id: updated.id,
      shortlist_position: normalizeShortlistPosition(updated.shortlist_position),
      status: updated.status,
      positions,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
