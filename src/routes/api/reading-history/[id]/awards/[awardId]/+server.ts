import type { RequestHandler } from "./$types";
import {
  normalizeBookAward,
  normalizeBookAwards,
  parseBookAwardPayload,
  type BookAward,
} from "#lib/book-awards.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadAwardUpdateResponse = {
  id: number;
  award: BookAward;
  awards: BookAward[];
  job_id: string | null;
};

type ReadAwardDeleteResponse = {
  id: number;
  deleted_id: number;
  awards: BookAward[];
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book award could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book award could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedAwardId = parseReadingHistoryId(params.awardId);
  if (!parsedAwardId.ok) {
    return Response.json({ message: parsedAwardId.message }, { status: 400 });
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

  const parsedPayload = parseBookAwardPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const updated = await engine<ReadAwardUpdateResponse>(
      `/api/reading-history/${parsedReadId.value}/awards/${parsedAwardId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id ?? parsedReadId.value,
      award: normalizeBookAward(updated.award),
      awards: normalizeBookAwards(updated.awards),
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedAwardId = parseReadingHistoryId(params.awardId);
  if (!parsedAwardId.ok) {
    return Response.json({ message: parsedAwardId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<ReadAwardDeleteResponse>(
      `/api/reading-history/${parsedReadId.value}/awards/${parsedAwardId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: deleted.id ?? parsedReadId.value,
      deleted_id: deleted.deleted_id ?? parsedAwardId.value,
      awards: normalizeBookAwards(deleted.awards),
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
