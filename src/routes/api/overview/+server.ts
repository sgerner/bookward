import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import {
  buildEngineOverviewPath,
  mapOverviewSlicePayload,
  type EngineOverviewSlicePayload,
} from "#lib/server/overview.js";
import { z } from "zod";

const querySchema = z.object({
  view: z.enum(["discover", "saved", "decisions", "sources", "settings"]),
  filter: z.enum(["all", "maybe_later", "rejected", "dnf", "read"]).optional(),
});

const RESPONSE_HEADERS = {
  "cache-control": "private, no-store",
} as const;

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Overview slice could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse(Object.fromEntries(url.searchParams));
  if (!parsed.success) {
    return Response.json(
      { message: "Choose a valid overview slice." },
      { status: 400, headers: RESPONSE_HEADERS },
    );
  }
  const { view, filter } = parsed.data;
  try {
    const overview = await engine<EngineOverviewSlicePayload>(
      buildEngineOverviewPath({
        view,
        filter: view === "decisions" ? filter : undefined,
        recommendationLimit: 24,
        decisionLimit: 24,
        sliceOnly: true,
      }),
    );
    return Response.json(mapOverviewSlicePayload(overview), {
      headers: RESPONSE_HEADERS,
    });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error), headers: RESPONSE_HEADERS },
    );
  }
};
