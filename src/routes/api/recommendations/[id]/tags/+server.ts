import type { RequestHandler } from "./$types";
import {
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  normalizePersonalTags,
  parsePersonalTagsPayload,
} from "#lib/personal-tags.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateTagsResponse = {
  id: number;
  tags: string[];
  status: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Personal tags could not be saved.";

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
  if (!Object.prototype.hasOwnProperty.call(record, "tags")) {
    return Response.json(
      { message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  const parsedTags = parsePersonalTagsPayload(record.tags);
  if (!parsedTags.ok) {
    return Response.json({ message: parsedTags.message }, { status: 400 });
  }

  try {
    const updated = await engine<CandidateTagsResponse>(
      `/api/recommendations/${parsedId.value}/tags`,
      {
        method: "PUT",
        body: JSON.stringify({ tags: parsedTags.value }),
      },
    );
    return Response.json({
      id: updated.id,
      tags: normalizePersonalTags(updated.tags),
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
