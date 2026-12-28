import type { RequestHandler } from "./$types";
import {
  normalizeCustomListDetail,
  normalizeCustomLists,
  type CustomListDetail,
  type CustomListSummary,
} from "#lib/custom-lists.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CustomListsResponse = {
  lists?: CustomListSummary[];
};

const loadErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Custom lists could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Custom list could not be created.";

export const GET: RequestHandler = async () => {
  try {
    const payload = await engine<CustomListsResponse>("/api/lists");
    return Response.json({
      lists: normalizeCustomLists(payload?.lists),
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
  const outbound: Record<string, unknown> = {
    name: record.name,
    description: record.description ?? "",
  };
  if (Object.prototype.hasOwnProperty.call(record, "list_kind")) {
    outbound.list_kind = record.list_kind;
  }
  if (Object.prototype.hasOwnProperty.call(record, "rules")) {
    outbound.rules = record.rules;
  }
  try {
    const created = await engine<CustomListDetail>("/api/lists", {
      method: "POST",
      body: JSON.stringify(outbound),
    });
    return Response.json(normalizeCustomListDetail(created) ?? created, {
      status: 201,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
