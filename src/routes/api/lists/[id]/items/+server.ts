import type { RequestHandler } from "./$types";
import {
  normalizeCustomListDetail,
  normalizeCustomListItem,
  parsePositiveRouteId,
} from "#lib/custom-lists.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book could not be added to list.";

export const POST: RequestHandler = async ({ params, request }) => {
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
  const outbound: Record<string, unknown> = {
    note: record.note ?? "",
  };
  if (Object.prototype.hasOwnProperty.call(record, "candidate_id")) {
    outbound.candidate_id = record.candidate_id;
  }
  if (Object.prototype.hasOwnProperty.call(record, "read_id")) {
    outbound.read_id = record.read_id;
  }
  if (Object.prototype.hasOwnProperty.call(record, "position")) {
    outbound.position = record.position;
  }
  try {
    const payload = await engine<{ item?: unknown; list?: unknown }>(
      `/api/lists/${parsedId.value}/items`,
      {
        method: "POST",
        body: JSON.stringify(outbound),
      },
    );
    return Response.json(
      {
        item: normalizeCustomListItem(payload?.item),
        list: normalizeCustomListDetail(payload?.list),
      },
      { status: 201 },
    );
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
