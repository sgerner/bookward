import type { RequestHandler } from "./$types";
import { normalizeCatalogQuality } from "#lib/catalog-quality.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export const GET: RequestHandler = async ({ request }) => {
  try {
    const raw = await engine<unknown>("/api/candidates/quality", {
      signal: request.signal,
    });
    return Response.json(normalizeCatalogQuality(raw));
  } catch (error) {
    return Response.json(
      { message: "Catalog audit status could not be loaded." },
      { status: engineStatus(error) },
    );
  }
};
