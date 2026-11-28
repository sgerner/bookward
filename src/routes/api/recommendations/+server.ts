import type { RequestHandler } from "./$types";
import { engineStatus, engine } from "#lib/server/engine.js";
import { toPageBook, type Recommendation } from "#lib/server/recommendations.js";
import { z } from "zod";

const querySchema = z.object({
  status: z.enum([
    "recommended",
    "saved",
    "imported",
    "all",
    "decisions",
    "rejected",
    "maybe_later",
  ]).default("recommended"),
  limit: z.coerce.number().int().min(1).max(24).default(8),
  offset: z.coerce.number().int().min(0).max(1_000_000).default(0),
  search: z.string().trim().max(200).optional(),
  genre: z.string().trim().max(100).optional(),
});

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Recommendations could not be loaded.";

type EngineRecommendationsPage = {
  items: Recommendation[];
  has_more?: boolean;
  recommendation_run_id?: string;
};

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse(Object.fromEntries(url.searchParams));
  if (!parsed.success) return Response.json({ message: "Choose a valid recommendation page." }, { status: 400 });

  const params = new URLSearchParams({
    status: parsed.data.status,
    limit: String(parsed.data.limit),
    offset: String(parsed.data.offset),
  });
  if (parsed.data.search) params.set("search", parsed.data.search);
  if (parsed.data.genre) params.set("genre", parsed.data.genre);
  try {
    const page = await engine<EngineRecommendationsPage>(`/api/recommendations/page?${params.toString()}`);
    const runId = page.recommendation_run_id ?? "";
    const rawItems = Array.isArray(page.items) ? page.items : [];
    return Response.json({
      items: rawItems.slice(0, parsed.data.limit).map((item) =>
        toPageBook({
          ...item,
          recommendation_run_id: item.recommendation_run_id ?? runId,
        }),
      ),
      has_more: page.has_more === true,
      recommendation_run_id: runId,
    });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
