import type { RequestHandler } from "./$types";
import { normalizeCustomFieldDefinition } from "#lib/custom-fields.js";
import { engine, engineStatus } from "#lib/server/engine.js";

function parseFieldId(raw: string): number | null {
  if (!/^\d+$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export const PUT: RequestHandler = async ({ params, request }) => {
  const fieldId = parseFieldId(params.id);
  if (fieldId === null) {
    return Response.json(
      { message: "Invalid custom field ID." },
      { status: 400 },
    );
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
  if (Object.prototype.hasOwnProperty.call(record, "label")) {
    outbound.label = record.label;
  }
  if (Object.prototype.hasOwnProperty.call(record, "options")) {
    outbound.options = record.options;
  }
  try {
    const updated = await engine<unknown>(`/api/custom-fields/${fieldId}`, {
      method: "PUT",
      body: JSON.stringify(outbound),
    });
    return Response.json(normalizeCustomFieldDefinition(updated) ?? updated);
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error
            ? error.message
            : "Custom field could not be updated.",
      },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const fieldId = parseFieldId(params.id);
  if (fieldId === null) {
    return Response.json(
      { message: "Invalid custom field ID." },
      { status: 400 },
    );
  }
  try {
    const deleted = await engine<unknown>(`/api/custom-fields/${fieldId}`, {
      method: "DELETE",
    });
    return Response.json(deleted);
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error
            ? error.message
            : "Custom field could not be deleted.",
      },
      { status: engineStatus(error) },
    );
  }
};
