import type { RequestHandler } from "./$types";
import {
  MAX_CUSTOM_FIELD_DEFINITIONS,
  normalizeCustomFieldBookValuesIndex,
  normalizeCustomFieldDefinition,
  normalizeCustomFieldDefinitions,
} from "#lib/custom-fields.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CustomFieldsListResponse = {
  definitions?: unknown;
  max_definitions?: number;
  values?: unknown;
};

const loadErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Custom fields could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Custom field could not be created.";

export const GET: RequestHandler = async ({ url }) => {
  const includeValues =
    url.searchParams.get("include_values") === "1" ||
    url.searchParams.get("include_values") === "true";
  const path = includeValues
    ? "/api/custom-fields?include_values=true"
    : "/api/custom-fields";
  try {
    const payload = await engine<CustomFieldsListResponse>(path);
    const response: Record<string, unknown> = {
      definitions: normalizeCustomFieldDefinitions(payload?.definitions),
      max_definitions:
        typeof payload?.max_definitions === "number"
          ? payload.max_definitions
          : MAX_CUSTOM_FIELD_DEFINITIONS,
    };
    if (includeValues) {
      response.values = normalizeCustomFieldBookValuesIndex(payload?.values);
    }
    return Response.json(response);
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
  const outbound: Record<string, unknown> = {
    label: record.label,
    field_type: record.field_type,
  };
  if (Object.prototype.hasOwnProperty.call(record, "options")) {
    outbound.options = record.options;
  }
  try {
    const created = await engine<unknown>("/api/custom-fields", {
      method: "POST",
      body: JSON.stringify(outbound),
    });
    return Response.json(
      normalizeCustomFieldDefinition(created) ?? created,
      { status: 201 },
    );
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
