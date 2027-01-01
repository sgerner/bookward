import type { RequestHandler } from "./$types";
import {
  MAX_CUSTOM_FIELD_DEFINITIONS,
  normalizeCustomFieldDefinitions,
} from "#lib/custom-fields.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReorderResponse = {
  definitions?: unknown;
  max_definitions?: number;
};

export const PUT: RequestHandler = async ({ request }) => {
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
    const result = await engine<ReorderResponse>("/api/custom-fields/reorder", {
      method: "PUT",
      body: JSON.stringify({ ordered_ids: record.ordered_ids }),
    });
    return Response.json({
      definitions: normalizeCustomFieldDefinitions(result?.definitions),
      max_definitions:
        typeof result?.max_definitions === "number"
          ? result.max_definitions
          : MAX_CUSTOM_FIELD_DEFINITIONS,
    });
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error
            ? error.message
            : "Custom fields could not be reordered.",
      },
      { status: engineStatus(error) },
    );
  }
};
