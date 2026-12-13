import type { RequestHandler } from "./$types";
import { engineStatus, engineWithHeaders } from "#lib/server/engine.js";
import {
  toRecommendationsPage,
  type UpstreamRecommendationsPage,
} from "#lib/server/recommendations.js";
import { z } from "zod";

const positiveIdSchema = z
  .string()
  .trim()
  .regex(/^[1-9]\d*$/)
  .transform((value) => Number(value))
  .pipe(z.number().int().positive().safe());

const MAX_EXCLUDE_GENRES = 20;
const MAX_EXCLUDE_GENRE_LENGTH = 100;

const querySchema = z
  .object({
    status: z
      .enum([
        "recommended",
        "saved",
        "imported",
        "all",
        "decisions",
        "rejected",
        "maybe_later",
      ])
      .default("recommended"),
    limit: z.coerce.number().int().min(1).max(24).default(8),
    offset: z.coerce.number().int().min(0).max(1_000_000).default(0),
    seed_run_id: z
      .string()
      .trim()
      .regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/)
      .optional(),
    search: z.string().trim().max(200).optional(),
    genre: z.string().trim().max(100).optional(),
    exclude_genre: z
      .array(z.string().trim().max(MAX_EXCLUDE_GENRE_LENGTH))
      .max(MAX_EXCLUDE_GENRES)
      .transform((values) => {
        const seen = new Set<string>();
        const cleaned: string[] = [];
        for (const value of values) {
          if (!value) continue;
          const key = value.toLowerCase();
          if (seen.has(key)) continue;
          seen.add(key);
          cleaned.push(value);
        }
        return cleaned;
      })
      .default([]),
    source_id: positiveIdSchema.optional(),
    length: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z.enum(["short", "medium", "long"]).optional(),
    ),
    similar_to_read: positiveIdSchema.optional(),
    similar_to_candidate: positiveIdSchema.optional(),
  })
  .refine(
    (data) =>
      !(
        data.similar_to_read !== undefined &&
        data.similar_to_candidate !== undefined
      ),
    {
      message: "Choose either similar_to_read or similar_to_candidate, not both.",
    },
  );

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Recommendations could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse({
    ...Object.fromEntries(url.searchParams),
    exclude_genre: url.searchParams.getAll("exclude_genre"),
  });
  if (!parsed.success) return Response.json({ message: "Choose a valid recommendation page." }, { status: 400 });

  const params = new URLSearchParams({
    status: parsed.data.status,
    limit: String(parsed.data.limit),
    offset: String(parsed.data.offset),
    ...(parsed.data.seed_run_id ? { seed_run_id: parsed.data.seed_run_id } : {}),
  });
  if (parsed.data.search) params.set("search", parsed.data.search);
  if (parsed.data.genre) params.set("genre", parsed.data.genre);
  for (const excluded of parsed.data.exclude_genre) {
    params.append("exclude_genre", excluded);
  }
  if (parsed.data.source_id !== undefined) {
    params.set("source_id", String(parsed.data.source_id));
  }
  if (parsed.data.length) {
    params.set("length", parsed.data.length);
  }
  if (parsed.data.similar_to_read !== undefined) {
    params.set("similar_to_read", String(parsed.data.similar_to_read));
  }
  if (parsed.data.similar_to_candidate !== undefined) {
    params.set("similar_to_candidate", String(parsed.data.similar_to_candidate));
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
    const upstreamSimilarAnchor = headers.get("x-bookward-similar-anchor")?.trim();
    if (upstreamSimilarAnchor) {
      responseHeaders.set("X-Bookward-Similar-Anchor", upstreamSimilarAnchor);
    }
    return Response.json(page, { headers: responseHeaders });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
