import type { RequestHandler } from "./$types";
import {
  parseShelfLocationPath,
  parseShelfLocationPayload,
  SHELF_PATH_JOINER,
} from "#lib/shelf-acquisition.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export type ShelfLocationRenameResponse = {
  from_path: string;
  to_path: string;
  include_descendants: boolean;
  updated_copies: number;
  updated_reads: number;
  updated_candidates: number;
  total_updated: number;
};

const renameErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Shelf location rename could not be saved.";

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
  const parsedFrom = parseShelfLocationPayload(record.from_path);
  if (!parsedFrom.ok) {
    return Response.json({ message: parsedFrom.message }, { status: 400 });
  }
  const parsedTo = parseShelfLocationPayload(record.to_path);
  if (!parsedTo.ok) {
    return Response.json({ message: parsedTo.message }, { status: 400 });
  }
  const fromSegments = parseShelfLocationPath(parsedFrom.value);
  const toSegments = parseShelfLocationPath(parsedTo.value);
  if (fromSegments.length === 0 || toSegments.length === 0) {
    return Response.json(
      {
        message: "from_path and to_path must each be a non-empty shelf path.",
      },
      { status: 400 },
    );
  }

  let includeDescendants = true;
  if (record.include_descendants !== undefined) {
    if (typeof record.include_descendants !== "boolean") {
      return Response.json(
        { message: "include_descendants must be a boolean." },
        { status: 400 },
      );
    }
    includeDescendants = record.include_descendants;
  }

  try {
    const result = await engine<ShelfLocationRenameResponse>(
      "/api/shelf-locations/rename",
      {
        method: "POST",
        body: JSON.stringify({
          from_path: fromSegments.join(SHELF_PATH_JOINER),
          to_path: toSegments.join(SHELF_PATH_JOINER),
          include_descendants: includeDescendants,
        }),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: renameErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
