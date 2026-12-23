import type { RequestHandler } from "./$types";
import {
  normalizeBookRelationship,
  normalizeBookRelationships,
  parsePositiveRouteId,
  type BookRelationshipRecord,
} from "#lib/book-relationships.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type BookRelationshipsResponse = {
  relationships?: BookRelationshipRecord[];
};

const loadErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book relationships could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book relationship could not be created.";

export const GET: RequestHandler = async ({ url }) => {
  const candidateParam = url.searchParams.get("candidate_id");
  const readParam = url.searchParams.get("read_id");
  if (candidateParam !== null && readParam !== null) {
    return Response.json(
      { message: "Provide at most one of candidate_id or read_id." },
      { status: 400 },
    );
  }

  let path = "/api/relationships";
  if (candidateParam !== null) {
    const parsed = parsePositiveRouteId(candidateParam, "candidate_id");
    if (!parsed.ok) {
      return Response.json({ message: parsed.message }, { status: 400 });
    }
    path = `/api/relationships?candidate_id=${parsed.value}`;
  } else if (readParam !== null) {
    const parsed = parsePositiveRouteId(readParam, "read_id");
    if (!parsed.ok) {
      return Response.json({ message: parsed.message }, { status: 400 });
    }
    path = `/api/relationships?read_id=${parsed.value}`;
  }

  try {
    const payload = await engine<BookRelationshipsResponse>(path);
    return Response.json({
      relationships: normalizeBookRelationships(payload?.relationships),
    });
  } catch (error) {
    return Response.json(
      { message: loadErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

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
  try {
    const created = await engine<BookRelationshipRecord>("/api/relationships", {
      method: "POST",
      body: JSON.stringify({
        source_candidate_id: record.source_candidate_id ?? null,
        source_read_id: record.source_read_id ?? null,
        target_candidate_id: record.target_candidate_id ?? null,
        target_read_id: record.target_read_id ?? null,
        relationship_type: record.relationship_type,
        note: record.note ?? "",
      }),
    });
    return Response.json(normalizeBookRelationship(created) ?? created, {
      status: 201,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
