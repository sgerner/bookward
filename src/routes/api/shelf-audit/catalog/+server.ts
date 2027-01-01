import type { RequestHandler } from "./$types";
import {
  parseShelfLocationPath,
  parseShelfLocationPayload,
  SHELF_PATH_JOINER,
} from "#lib/shelf-acquisition.js";
import type { ShelfAuditCatalogResponse } from "#lib/shelf-audit.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const catalogErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Shelf audit catalog could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const rawShelfPath = url.searchParams.get("shelf_path");
  const parsed = parseShelfLocationPayload(rawShelfPath ?? "");
  if (!parsed.ok) {
    return Response.json({ message: parsed.message }, { status: 400 });
  }
  const segments = parseShelfLocationPath(parsed.value);
  if (segments.length === 0) {
    return Response.json(
      { message: "shelf_path must be a non-empty shelf path." },
      { status: 400 },
    );
  }
  const normalizedPath = segments.join(SHELF_PATH_JOINER);

  try {
    const result = await engine<ShelfAuditCatalogResponse>(
      `/api/shelf-audit/catalog?shelf_path=${encodeURIComponent(normalizedPath)}`,
      { method: "GET" },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: catalogErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
