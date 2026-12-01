import type { RequestHandler } from "./$types";
import { normalizeCatalogQuality } from "#lib/catalog-quality.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Catalog quality status could not be loaded.";

export const GET: RequestHandler = async () => {
  try {
    const raw = await engine<unknown>("/api/candidates/quality");
    return Response.json(normalizeCatalogQuality(raw), {
      headers: {
        "cache-control": "private, no-store",
      },
    });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      {
        status: engineStatus(error),
        headers: {
          "cache-control": "private, no-store",
        },
      },
    );
  }
};
