import type { RequestHandler } from "./$types";
import { engineStatus, engineWithHeaders } from "#lib/server/engine.js";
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
  seed_run_id: z
    .string()
    .trim()
    .regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/)
    .optional(),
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
  if (parsed.data.seed_run_id) params.set("seed_run_id", parsed.data.seed_run_id);
  if (parsed.data.search) params.set("search", parsed.data.search);
  if (parsed.data.genre) params.set("genre", parsed.data.genre);
  try {
    const { data, headers } = await engineWithHeaders<
      EngineRecommendationsPage | Recommendation[]
    >(`/api/recommendations/page?${params.toString()}`);
    const isEnvelope = !Array.isArray(data);
    const rawItems = Array.isArray(data)
      ? data
      : Array.isArray(data.items)
        ? data.items
        : [];
    const headerHasMore = headers.get("x-bookward-has-more")?.trim().toLowerCase();
    const hasMore =
      headerHasMore === "true"
        ? true
        : headerHasMore === "false"
          ? false
          : isEnvelope && data.has_more === true;
    const headerRunId = headers.get("x-bookward-recommendation-run")?.trim() ?? "";
    const envelopeRunId = isEnvelope ? (data.recommendation_run_id?.trim() ?? "") : "";
    const items = rawItems.slice(0, parsed.data.limit).map((item) => {
      const itemRunId =
        item.status === "recommended"
          ? (item.recommendation_run_id?.trim() || headerRunId || envelopeRunId)
          : "";
      return toPageBook({
        ...item,
        recommendation_run_id: itemRunId,
      });
    });
    const runId =
      headerRunId ||
      envelopeRunId ||
      items.find((item) => item.status === "recommended" && item.recommendation_run_id)
        ?.recommendation_run_id ||
      "";
    const responseHeaders = new Headers({
      "X-Bookward-Has-More": hasMore ? "true" : "false",
    });
    if (runId) {
      responseHeaders.set("X-Bookward-Recommendation-Run", runId);
    }
    return Response.json(
      {
        items,
        has_more: hasMore,
        recommendation_run_id: runId,
      },
      { headers: responseHeaders },
    );
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
