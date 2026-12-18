import type { RequestHandler } from "./$types";
import {
  CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE,
  parseContentWarningsPayload,
} from "#lib/content-warnings.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateContentWarningsResponse = {
  id: number;
  content_warnings: string | null;
  status: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Content warning note could not be saved.";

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
  if (!Object.prototype.hasOwnProperty.call(record, "content_warnings")) {
    return Response.json(
      { message: CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  const parsedNote = parseContentWarningsPayload(record.content_warnings);
  if (!parsedNote.ok) {
    return Response.json({ message: parsedNote.message }, { status: 400 });
  }

  try {
    const updated = await engine<CandidateContentWarningsResponse>(
      `/api/recommendations/${parsedId.value}/content-warnings`,
      {
        method: "PUT",
        body: JSON.stringify({ content_warnings: parsedNote.value }),
      },
    );
    return Response.json({
      id: updated.id,
      content_warnings:
        typeof updated.content_warnings === "string" &&
        updated.content_warnings.trim()
          ? updated.content_warnings
          : null,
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
