import type { RequestHandler } from "./$types";
import {
  normalizeCustomListDetail,
  parsePositiveRouteId,
  type CustomListDetail,
} from "#lib/custom-lists.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parsePositiveRouteId(params.id, "List ID");
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }
  try {
    const detail = await engine<CustomListDetail>(`/api/lists/${parsedId.value}`);
    return Response.json(normalizeCustomListDetail(detail) ?? detail);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error, "Custom list could not be loaded.") },
      { status: engineStatus(error) },
    );
  }
};

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedId = parsePositiveRouteId(params.id, "List ID");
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
  const outbound: Record<string, unknown> = {};
  if (Object.prototype.hasOwnProperty.call(record, "name")) {
    outbound.name = record.name;
  }
  if (Object.prototype.hasOwnProperty.call(record, "description")) {
    outbound.description = record.description;
  }
  if (Object.prototype.hasOwnProperty.call(record, "list_kind")) {
    outbound.list_kind = record.list_kind;
  }
  if (Object.prototype.hasOwnProperty.call(record, "rules")) {
    outbound.rules = record.rules;
  }
  try {
    const updated = await engine<CustomListDetail>(
      `/api/lists/${parsedId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(outbound),
      },
    );
    return Response.json(normalizeCustomListDetail(updated) ?? updated);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error, "Custom list could not be updated.") },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedId = parsePositiveRouteId(params.id, "List ID");
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }
  try {
    const deleted = await engine<{ deleted: boolean; id: number }>(
      `/api/lists/${parsedId.value}`,
      { method: "DELETE" },
    );
    return Response.json(deleted);
  } catch (error) {
    return Response.json(
      { message: errorMessage(error, "Custom list could not be deleted.") },
      { status: engineStatus(error) },
    );
  }
};
