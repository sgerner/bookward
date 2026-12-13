import type { RequestHandler } from "./$types";
import {
  CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE,
  parseCandidateId,
  parseCandidateNotePayload,
} from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateNoteResponse = {
  id: number;
  note: string;
  status: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Personal note could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }

  const record = body as Record<string, unknown>;
  if (!Object.prototype.hasOwnProperty.call(record, "note")) {
    return Response.json(
      { message: CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  const parsedNote = parseCandidateNotePayload(record.note);
  if (!parsedNote.ok) {
    return Response.json({ message: parsedNote.message }, { status: 400 });
  }

  try {
    const updated = await engine<CandidateNoteResponse>(
      `/api/recommendations/${parsedId.value}/note`,
      {
        method: "PUT",
        body: JSON.stringify({ note: parsedNote.value }),
      },
    );
    return Response.json({
      id: updated.id,
      note: typeof updated.note === "string" ? updated.note : "",
      status: updated.status,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
