import type { RequestHandler } from "./$types";
import type { DigestDeliverySummary } from "#lib/digest-ui.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Could not load digest delivery history.";

export const GET: RequestHandler = async () => {
  try {
    const raw = await engine<{ deliveries?: DigestDeliverySummary[] }>(
      "/api/digest/deliveries",
    );
    const deliveries = Array.isArray(raw?.deliveries) ? raw.deliveries : [];
    return Response.json(
      { deliveries },
      {
        headers: {
          "cache-control": "private, no-store",
        },
      },
    );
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
