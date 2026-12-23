import type { RequestHandler } from "./$types";
import {
  normalizeBookAward,
  normalizeBookAwards,
  parseBookAwardPayload,
  type BookAward,
} from "#lib/book-awards.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateAwardUpdateResponse = {
  id: number;
  award: BookAward;
  awards: BookAward[];
  status?: string;
  job_id: string | null;
};

type CandidateAwardDeleteResponse = {
  id: number;
  deleted_id: number;
  awards: BookAward[];
  status?: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book award could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book award could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json({ message: parsedCandidateId.message }, { status: 400 });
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
    const updated = await engine<CandidateAwardUpdateResponse>(
      `/api/recommendations/${parsedCandidateId.value}/awards/${parsedAwardId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id ?? parsedCandidateId.value,
      award: normalizeBookAward(updated.award),
      awards: normalizeBookAwards(updated.awards),
      ...(updated.status ? { status: updated.status } : {}),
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
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json({ message: parsedCandidateId.message }, { status: 400 });
  }
  const parsedAwardId = parseReadingHistoryId(params.awardId);
  if (!parsedAwardId.ok) {
    return Response.json({ message: parsedAwardId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<CandidateAwardDeleteResponse>(
      `/api/recommendations/${parsedCandidateId.value}/awards/${parsedAwardId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: deleted.id ?? parsedCandidateId.value,
      deleted_id: deleted.deleted_id ?? parsedAwardId.value,
      awards: normalizeBookAwards(deleted.awards),
      ...(deleted.status ? { status: deleted.status } : {}),
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
