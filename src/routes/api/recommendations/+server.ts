import type { RequestHandler } from "./$types";
import { engineStatus, engineWithHeaders } from "#lib/server/engine.js";
import {
  toRecommendationsPage,
  type UpstreamRecommendationsPage,
} from "#lib/server/recommendations.js";
import {
  AWARD_HONOR_LEVEL_VALIDATION_MESSAGE,
  MAX_AWARD_NAME_LENGTH,
  VALID_HONOR_LEVELS,
} from "#lib/book-awards.js";
import {
  MOODS_VALUE_VALIDATION_MESSAGE,
  MOOD_STRICTNESS_VALIDATION_MESSAGE,
  PACE_VALIDATION_MESSAGE,
  VALID_MOODS,
  VALID_MOOD_STRICTNESS,
  VALID_PACES,
  normalizeMoods,
} from "#lib/mood-pace.js";
import { MAX_SETTING_FACET_LENGTH } from "#lib/setting-facets.js";
import {
  MAX_IMPRINT_LENGTH,
  MAX_PUBLISHER_LENGTH,
} from "#lib/publisher-metadata.js";
import { validateSimilarSeeds } from "#lib/similar-seeds.js";
import { z } from "zod";

const positiveIdSchema = z
  .string()
  .trim()
  .regex(/^[1-9]\d*$/)
  .transform((value) => Number(value))
  .pipe(z.number().int().positive().safe());

const similarSeedIdListSchema = z
  .array(positiveIdSchema)
  .max(20)
  .transform((values) => Array.from(new Set(values)))
  .default([]);

const MAX_INCLUDE_GENRES = 20;
const MAX_INCLUDE_GENRE_LENGTH = 100;
const MAX_EXCLUDE_GENRES = 20;
const MAX_EXCLUDE_GENRE_LENGTH = 100;
const MIN_PUBLICATION_YEAR = 1000;
const MAX_PUBLICATION_YEAR = 2100;

const PUBLICATION_YEAR_RANGE_MESSAGE =
  "Publication year filters must be four-digit years between 1000 and 2100.";
const PUBLICATION_YEAR_ORDER_MESSAGE =
  "published_after must be less than or equal to published_before.";

const publicationYearSchema = z
  .string()
  .trim()
  .regex(/^\d{4}$/, { message: PUBLICATION_YEAR_RANGE_MESSAGE })
  .transform((value) => Number(value))
  .pipe(
    z
      .number()
      .int()
      .min(MIN_PUBLICATION_YEAR, { message: PUBLICATION_YEAR_RANGE_MESSAGE })
      .max(MAX_PUBLICATION_YEAR, { message: PUBLICATION_YEAR_RANGE_MESSAGE }),
  );

const CHALLENGE_FILTER_VALIDATION_MESSAGE =
  "Invalid challenge filter. Choose all, any, none, or a challenge ID.";

const challengeFilterSchema = z.preprocess(
  (value) =>
    typeof value === "string"
      ? value.trim().toLowerCase() || undefined
      : value,
  z
    .string({ message: CHALLENGE_FILTER_VALIDATION_MESSAGE })
    .refine(
      (value) => {
        if (value === "all" || value === "any" || value === "none") return true;
        if (!/^[1-9]\d*$/.test(value)) return false;
        const parsed = Number(value);
        return Number.isSafeInteger(parsed) && parsed > 0;
      },
      { message: CHALLENGE_FILTER_VALIDATION_MESSAGE },
    )
    .optional(),
);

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
        "waiting",
        "dnf",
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
    search_mode: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z.enum(["literal", "semantic"]).optional(),
    ),
    genre: z
      .array(z.string().trim().max(MAX_INCLUDE_GENRE_LENGTH))
      .max(MAX_INCLUDE_GENRES)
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
    series_mode: z.enum(["all", "standalone", "started_series", "series_starter"]).optional(),
    author_familiarity: z
      .enum(["all", "read_authors", "new_authors", "followed_authors"])
      .optional(),
    similar_to_read: similarSeedIdListSchema,
    similar_to_candidate: similarSeedIdListSchema,
    similar_to_list: positiveIdSchema.optional(),
    similar_to_favorites: z.preprocess(
      (value) => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "boolean") return value;
        if (typeof value === "string") {
          const cleaned = value.trim().toLowerCase();
          if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
            return true;
          }
          if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
            return false;
          }
        }
        return value;
      },
      z.boolean({ message: "similar_to_favorites must be a boolean." }).optional(),
    ),
    not_similar_to_read: similarSeedIdListSchema,
    not_similar_to_candidate: similarSeedIdListSchema,
    published_after: publicationYearSchema.optional(),
    published_before: publicationYearSchema.optional(),
    release_status: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(["all", "published", "upcoming"], {
          message: "Invalid release_status filter. Choose all, published, or upcoming.",
        })
        .optional(),
    ),
    owned_only: z.preprocess(
      (value) => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "boolean") return value;
        if (typeof value === "string") {
          const cleaned = value.trim().toLowerCase();
          if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
            return true;
          }
          if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
            return false;
          }
        }
        return value;
      },
      z.boolean({ message: "owned_only must be a boolean." }).optional(),
    ),
    book_format: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(["print", "ebook", "audiobook"], {
          message: "Invalid book_format filter. Choose print, ebook, or audiobook.",
        })
        .optional(),
    ),
    narrator: z.string().trim().max(300).optional(),
    translator: z.string().trim().max(300).optional(),
    award: z.string().trim().max(MAX_AWARD_NAME_LENGTH).optional(),
    honor_level: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(VALID_HONOR_LEVELS, {
          message: AWARD_HONOR_LEVEL_VALIDATION_MESSAGE,
        })
        .optional(),
    ),
    mood: z
      .array(
        z.preprocess(
          (value) =>
            typeof value === "string" ? value.trim().toLowerCase() : value,
          z.enum(VALID_MOODS, {
            message: MOODS_VALUE_VALIDATION_MESSAGE,
          }),
        ),
      )
      .max(VALID_MOODS.length * 2)
      .transform((values) => normalizeMoods(values))
      .default([]),
    pace: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(VALID_PACES, {
          message: PACE_VALIDATION_MESSAGE,
        })
        .optional(),
    ),
    mood_strictness: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(VALID_MOOD_STRICTNESS, {
          message: MOOD_STRICTNESS_VALIDATION_MESSAGE,
        })
        .optional(),
    ),
    challenge: challengeFilterSchema,
    translated_only: z.preprocess(
      (value) => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "boolean") return value;
        if (typeof value === "string") {
          const cleaned = value.trim().toLowerCase();
          if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
            return true;
          }
          if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
            return false;
          }
        }
        return value;
      },
      z.boolean({ message: "translated_only must be a boolean." }).optional(),
    ),
    original_language: z.string().trim().max(100).optional(),
    country: z.string().trim().max(100).optional(),
    publisher: z.string().trim().max(MAX_PUBLISHER_LENGTH).optional(),
    imprint: z.string().trim().max(MAX_IMPRINT_LENGTH).optional(),
    country_familiarity: z
      .enum(["all", "new_countries", "read_countries"], {
        message:
          "Invalid country_familiarity filter. Choose all, new_countries, or read_countries.",
      })
      .optional(),
    setting_place: z.string().trim().max(MAX_SETTING_FACET_LENGTH).optional(),
    setting_period: z.string().trim().max(MAX_SETTING_FACET_LENGTH).optional(),
    on_loan_only: z.preprocess(
      (value) => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "boolean") return value;
        if (typeof value === "string") {
          const cleaned = value.trim().toLowerCase();
          if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
            return true;
          }
          if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
            return false;
          }
        }
        return value;
      },
      z.boolean({ message: "on_loan_only must be a boolean." }).optional(),
    ),
    on_hold_only: z.preprocess(
      (value) => {
        if (value === undefined || value === null || value === "") return undefined;
        if (typeof value === "boolean") return value;
        if (typeof value === "string") {
          const cleaned = value.trim().toLowerCase();
          if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
            return true;
          }
          if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
            return false;
          }
        }
        return value;
      },
      z.boolean({ message: "on_hold_only must be a boolean." }).optional(),
    ),
    sort: z.preprocess(
      (value) =>
        typeof value === "string"
          ? value.trim().toLowerCase() || undefined
          : value,
      z
        .enum(["score", "release_asc", "contrast", "neutral"], {
          message:
            "Invalid sort order. Choose score, release_asc, contrast, or neutral.",
        })
        .optional(),
    ),
  })
  .superRefine((data, ctx) => {
    const validated = validateSimilarSeeds({
      similarToReads: data.similar_to_read,
      similarToCandidates: data.similar_to_candidate,
      notSimilarToReads: data.not_similar_to_read,
      notSimilarToCandidates: data.not_similar_to_candidate,
      similarToList: data.similar_to_list ?? null,
      similarToFavorites: data.similar_to_favorites === true,
    });
    if (!validated.ok) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["similar_to_read"],
        message: validated.message,
      });
    }
    const hasSimilarity =
      data.similar_to_favorites === true ||
      data.similar_to_list !== undefined ||
      data.similar_to_read.length > 0 ||
      data.similar_to_candidate.length > 0 ||
      data.not_similar_to_read.length > 0 ||
      data.not_similar_to_candidate.length > 0;
    if (data.search_mode === "semantic" && hasSimilarity) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["search_mode"],
        message:
          "Choose either semantic search or similar-book filtering, not both.",
      });
    }
    if (data.sort === "contrast" && hasSimilarity) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["sort"],
        message:
          "Choose either contrast sorting or similar-book filtering, not both.",
      });
    }
  })
  .refine(
    (data) =>
      !(
        data.published_after !== undefined &&
        data.published_before !== undefined &&
        data.published_after > data.published_before
      ),
    {
      path: ["published_after"],
      message: PUBLICATION_YEAR_ORDER_MESSAGE,
    },
  );

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Recommendations could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse({
    ...Object.fromEntries(url.searchParams),
    genre: url.searchParams.getAll("genre"),
    exclude_genre: url.searchParams.getAll("exclude_genre"),
    mood: url.searchParams.getAll("mood"),
    similar_to_read: url.searchParams.getAll("similar_to_read"),
    similar_to_candidate: url.searchParams.getAll("similar_to_candidate"),
    not_similar_to_read: url.searchParams.getAll("not_similar_to_read"),
    not_similar_to_candidate: url.searchParams.getAll("not_similar_to_candidate"),
  });
  if (!parsed.success) {
    const specificIssue = parsed.error.issues.find(
      (issue) =>
        issue.path[0] === "published_after" ||
        issue.path[0] === "published_before" ||
        issue.path[0] === "release_status" ||
        issue.path[0] === "owned_only" ||
        issue.path[0] === "book_format" ||
        issue.path[0] === "translated_only" ||
        issue.path[0] === "country_familiarity" ||
        issue.path[0] === "on_loan_only" ||
        issue.path[0] === "on_hold_only" ||
        issue.path[0] === "award" ||
        issue.path[0] === "honor_level" ||
        issue.path[0] === "mood" ||
        issue.path[0] === "pace" ||
        issue.path[0] === "mood_strictness" ||
        issue.path[0] === "challenge" ||
        issue.path[0] === "sort" ||
        issue.path[0] === "search_mode" ||
        issue.path[0] === "similar_to_favorites" ||
        (issue.code === "custom" && issue.path[0] === "similar_to_read"),
    );
    return Response.json(
      { message: specificIssue?.message ?? "Choose a valid recommendation page." },
      { status: 400 },
    );
  }

  const params = new URLSearchParams({
    status: parsed.data.status,
    limit: String(parsed.data.limit),
    offset: String(parsed.data.offset),
    ...(parsed.data.seed_run_id ? { seed_run_id: parsed.data.seed_run_id } : {}),
  });
  if (parsed.data.search) params.set("search", parsed.data.search);
  if (parsed.data.search_mode === "semantic") {
    params.set("search_mode", "semantic");
  }
  for (const genre of parsed.data.genre) {
    params.append("genre", genre);
  }
  for (const excluded of parsed.data.exclude_genre) {
    params.append("exclude_genre", excluded);
  }
  if (parsed.data.source_id !== undefined) {
    params.set("source_id", String(parsed.data.source_id));
  }
  if (parsed.data.length) {
    params.set("length", parsed.data.length);
  }
  if (parsed.data.series_mode && parsed.data.series_mode !== "all") {
    params.set("series_mode", parsed.data.series_mode);
  }
  if (
    parsed.data.author_familiarity &&
    parsed.data.author_familiarity !== "all"
  ) {
    params.set("author_familiarity", parsed.data.author_familiarity);
  }
  for (const readId of parsed.data.similar_to_read) {
    params.append("similar_to_read", String(readId));
  }
  for (const candidateId of parsed.data.similar_to_candidate) {
    params.append("similar_to_candidate", String(candidateId));
  }
  if (parsed.data.similar_to_list !== undefined) {
    params.set("similar_to_list", String(parsed.data.similar_to_list));
  }
  if (parsed.data.similar_to_favorites) {
    params.set("similar_to_favorites", "1");
  }
  for (const readId of parsed.data.not_similar_to_read) {
    params.append("not_similar_to_read", String(readId));
  }
  for (const candidateId of parsed.data.not_similar_to_candidate) {
    params.append("not_similar_to_candidate", String(candidateId));
  }
  if (parsed.data.published_after !== undefined) {
    params.set("published_after", String(parsed.data.published_after));
  }
  if (parsed.data.published_before !== undefined) {
    params.set("published_before", String(parsed.data.published_before));
  }
  if (parsed.data.release_status && parsed.data.release_status !== "all") {
    params.set("release_status", parsed.data.release_status);
  }
  if (parsed.data.owned_only) {
    params.set("owned_only", "true");
  }
  if (parsed.data.book_format) {
    params.set("book_format", parsed.data.book_format);
  }
  if (parsed.data.narrator) {
    params.set("narrator", parsed.data.narrator);
  }
  if (parsed.data.translator) {
    params.set("translator", parsed.data.translator);
  }
  if (parsed.data.award) {
    params.set("award", parsed.data.award);
  }
  if (parsed.data.honor_level) {
    params.set("honor_level", parsed.data.honor_level);
  }
  for (const moodSlug of parsed.data.mood) {
    params.append("mood", moodSlug);
  }
  if (parsed.data.pace) {
    params.set("pace", parsed.data.pace);
  }
  if (parsed.data.mood_strictness) {
    params.set("mood_strictness", parsed.data.mood_strictness);
  }
  if (parsed.data.challenge && parsed.data.challenge !== "all") {
    params.set("challenge", parsed.data.challenge);
  }
  if (parsed.data.translated_only) {
    params.set("translated_only", "true");
  }
  if (parsed.data.original_language) {
    params.set("original_language", parsed.data.original_language);
  }
  if (parsed.data.country) {
    params.set("country", parsed.data.country);
  }
  if (parsed.data.publisher) {
    params.set("publisher", parsed.data.publisher);
  }
  if (parsed.data.imprint) {
    params.set("imprint", parsed.data.imprint);
  }
  if (
    parsed.data.country_familiarity &&
    parsed.data.country_familiarity !== "all"
  ) {
    params.set("country_familiarity", parsed.data.country_familiarity);
  }
  if (parsed.data.setting_place) {
    params.set("setting_place", parsed.data.setting_place);
  }
  if (parsed.data.setting_period) {
    params.set("setting_period", parsed.data.setting_period);
  }
  if (parsed.data.on_loan_only) {
    params.set("on_loan_only", "true");
  }
  if (parsed.data.on_hold_only) {
    params.set("on_hold_only", "true");
  }
  if (parsed.data.sort && parsed.data.sort !== "score") {
    params.set("sort", parsed.data.sort);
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
    const upstreamSemanticSearch = headers.get("x-bookward-semantic-search")?.trim();
    if (upstreamSemanticSearch) {
      responseHeaders.set("X-Bookward-Semantic-Search", upstreamSemanticSearch);
    }
    return Response.json(page, { headers: responseHeaders });
  } catch (error) {
    return Response.json({ message: errorMessage(error) }, { status: engineStatus(error) });
  }
};
