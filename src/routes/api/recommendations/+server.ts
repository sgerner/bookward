import type { RequestHandler } from "./$types";
import { engineStatus, engineWithHeaders } from "#lib/server/engine.js";
import {
  toRecommendationsPage,
  type UpstreamRecommendationsPage,
} from "#lib/server/recommendations.js";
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
  seed_run_id: z
    .string()
    .trim()
    .regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/)
    .optional(),
  search: z.string().trim().max(200).optional(),
  genre: z.string().trim().max(100).optional(),
  source_id: z
    .string()
    .trim()
    .regex(/^[1-9]\d*$/)
    .transform((value) => Number(value))
    .pipe(z.number().int().positive().safe())
    .optional(),
});

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Recommendations could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse(Object.fromEntries(url.searchParams));
  if (!parsed.success) return Response.json({ message: "Choose a valid recommendation page." }, { status: 400 });

  const params = new URLSearchParams({
    status: parsed.data.status,
    limit: String(parsed.data.limit),
    offset: String(parsed.data.offset),
    ...(parsed.data.seed_run_id ? { seed_run_id: parsed.data.seed_run_id } : {}),
  });
  if (parsed.data.search) params.set("search", parsed.data.search);
  if (parsed.data.genre) params.set("genre", parsed.data.genre);
  if (parsed.data.source_id !== undefined) {
    params.set("source_id", String(parsed.data.source_id));
  }
  try {
    const { data, headers } = await engineWithHeaders<UpstreamRecommendationsPage>(
      `/api/recommendations?${params.toString()}`,
    );
    const page = toRecommendationsPage({
      data,
      headers,
      limit: parsed.data.limit,
    });
    const responseHeaders = new Headers();
    const upstreamHasMore = headers
      .get("x-bookward-has-more")
      ?.trim()
      .toLowerCase();
    if (upstreamHasMore === "true" || upstreamHasMore === "false") {
      responseHeaders.set(
        "X-Bookward-Has-More",
        page.has_more ? "true" : "false",
      );
    }
    if (page.recommendation_run_id) {
      responseHeaders.set(
        "X-Bookward-Recommendation-Run",
        page.recommendation_run_id,
      );
    }
    return Response.json(page, { headers: responseHeaders });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
