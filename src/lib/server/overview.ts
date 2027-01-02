import {
  normalizeOverviewJobs,
  type OverviewJobSnapshot,
} from "#lib/job-tracker.js";
import {
  normalizeExcludeGenres,
  normalizeHydratedSlices,
  type DecisionFilter,
  type HydratedOverviewSlices,
  type View,
} from "#lib/page-state.js";
import {
  toPageBook,
  type PageBook,
  type Recommendation,
} from "#lib/server/recommendations.js";

export type OverviewHistoryItem = {
  id: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  country?: string | null;
  shelf_location?: string | null;
  source?: string;
  created_at?: string;
};

export type EngineOverviewCounts = {
  reads?: number;
  favorite_reads?: number;
  candidates?: number;
  sources?: number;
  accepted_candidates?: number;
  recommended_candidates?: number;
  decision_candidates?: number;
  shortlist_candidates?: number;
};

export type EngineOverviewPreparation = {
  active?: boolean;
  scanning?: boolean;
  scoring?: boolean;
};

export type EngineOverviewSlicePayload = {
  counts?: EngineOverviewCounts;
  preparation?: EngineOverviewPreparation;
  jobs?: unknown;
  hydrated?: Partial<HydratedOverviewSlices>;
  recommendation_run_id?: string;
  recommendations: Recommendation[];
  recommendations_has_more?: boolean;
  recommendation_genres?: string[];
  decisions?: Recommendation[];
  decisions_has_more?: boolean;
  decision_genres?: string[];
  history: OverviewHistoryItem[];
  read_countries?: string[];
};

export type MappedOverviewSlicePayload = {
  recommendation_run_id: string;
  books: PageBook[];
  recommendations_has_more: boolean;
  recommendation_genres: string[];
  decisions: PageBook[];
  decisions_has_more: boolean;
  decision_genres: string[];
  history: OverviewHistoryItem[];
  read_countries: string[];
  readCount: number;
  favoriteReadCount: number;
  shortlistCount: number;
  candidateCount: number;
  acceptedCandidateCount: number;
  recommendedCandidateCount: number;
  priorDecisionCount: number;
  preparation: {
    active: boolean;
    scanning: boolean;
    scoring: boolean;
  };
  overviewJobs: OverviewJobSnapshot;
  hydrated: HydratedOverviewSlices;
};

export function distinctOverviewGenres(
  items: ReadonlyArray<{ genres?: readonly string[] }>,
): string[] {
  const seen = new Map<string, string>();
  for (const item of items) {
    for (const raw of item.genres ?? []) {
      const cleaned = String(raw ?? "").trim();
      if (cleaned && !seen.has(cleaned.toLowerCase())) {
        seen.set(cleaned.toLowerCase(), cleaned);
      }
    }
  }
  return [...seen.values()].sort((left, right) => left.localeCompare(right));
}

export function buildEngineOverviewPath(
  options: {
    view?: View;
    filter?: DecisionFilter;
    excludeGenres?: readonly string[];
    recommendationLimit?: number;
    decisionLimit?: number;
    trackImpressions?: boolean;
    trackRecommendations?: boolean;
    sliceOnly?: boolean;
    includeRecommendationGenres?: boolean;
  } = {},
): string {
  const params = new URLSearchParams({
    recommendation_limit: String(options.recommendationLimit ?? 24),
    decision_limit: String(options.decisionLimit ?? 24),
  });
  if (options.view) {
    params.set("view", options.view);
    if (options.view === "decisions" && options.filter) {
      params.set("filter", options.filter);
    }
  }
  for (const genre of normalizeExcludeGenres(options.excludeGenres)) {
    params.append("exclude_genre", genre);
  }
  if (options.trackImpressions === false) {
    params.set("track_impressions", "false");
  }
  if (options.trackRecommendations === false) {
    params.set("track_recommendations", "false");
  }
  if (options.sliceOnly) {
    params.set("slice_only", "true");
  }
  if (options.includeRecommendationGenres) {
    params.set("include_recommendation_genres", "true");
  }
  return `/api/overview?${params.toString()}`;
}

export function mapOverviewSlicePayload(
  overview: EngineOverviewSlicePayload,
  options: {
    trackDiscoverRun?: boolean;
  } = {},
): MappedOverviewSlicePayload {
  const tracked = options.trackDiscoverRun !== false;
  const rawRunId = tracked ? overview.recommendation_run_id?.trim() ?? "" : "";
  const books = (overview.recommendations ?? []).map((book) => {
    const itemRunId =
      (book as { recommendation_run_id?: string }).recommendation_run_id?.trim() ??
      "";
    const resolvedRunId =
      book.status === "recommended"
        ? tracked
          ? itemRunId || rawRunId
          : ""
        : book.status === "saved" || book.status === "imported"
          ? itemRunId
          : "";
    const pageBook = toPageBook({
      ...book,
      recommendation_run_id: resolvedRunId,
    });
    return {
      ...pageBook,
      recommendation_run_id:
        pageBook.status === "recommended"
          ? tracked
            ? pageBook.recommendation_run_id.trim() || rawRunId
            : ""
          : pageBook.status === "saved" || pageBook.status === "imported"
            ? pageBook.recommendation_run_id.trim()
            : "",
    };
  });
  const hasEligibleExposure = books.some((book) => book.status === "recommended");
  const runId = hasEligibleExposure
    ? rawRunId || books.find(
        (book) => book.status === "recommended" && book.recommendation_run_id,
      )?.recommendation_run_id || ""
    : "";
  const decisions = (overview.decisions ?? []).map((book) =>
    toPageBook({ ...book, recommendation_run_id: "" }),
  );
  const recommendationGenres = Array.isArray(overview.recommendation_genres)
    ? distinctOverviewGenres([{ genres: overview.recommendation_genres }])
    : distinctOverviewGenres(
        books.filter((book) => book.status === "recommended"),
      );
  const decisionGenres = Array.isArray(overview.decision_genres)
    ? distinctOverviewGenres([{ genres: overview.decision_genres }])
    : distinctOverviewGenres(decisions);
  const shortlistBooksCount = books.filter(
    (book) => book.status === "saved" || book.status === "imported",
  ).length;
  const shortlistCount =
    typeof overview.counts?.shortlist_candidates === "number"
      ? overview.counts.shortlist_candidates
      : shortlistBooksCount;
  const fallbackDecisionCount = shortlistCount + decisions.length;
  const candidateCount =
    typeof overview.counts?.candidates === "number"
      ? overview.counts.candidates
      : books.length + decisions.length;
  const acceptedCandidateCount =
    typeof overview.counts?.accepted_candidates === "number"
      ? overview.counts.accepted_candidates
      : books.length + decisions.length;
  const recommendedCandidateCount =
    typeof overview.counts?.recommended_candidates === "number"
      ? overview.counts.recommended_candidates
      : books.filter((book) => book.status === "recommended").length;
  const priorDecisionCount =
    typeof overview.counts?.decision_candidates === "number"
      ? overview.counts.decision_candidates
      : fallbackDecisionCount;
  const history = Array.isArray(overview.history) ? overview.history : [];
  const readCountries = Array.isArray(overview.read_countries)
    ? overview.read_countries.filter((item): item is string => typeof item === "string" && item.trim() !== "")
    : [];
  const readCount = overview.counts?.reads ?? history.length;
  const favoriteReadCount =
    typeof overview.counts?.favorite_reads === "number"
      ? overview.counts.favorite_reads
      : 0;
  const preparationScanning = Boolean(overview.preparation?.scanning);
  const preparationScoring = Boolean(overview.preparation?.scoring);
  const preparation = {
    active: Boolean(
      overview.preparation?.active || preparationScanning || preparationScoring,
    ),
    scanning: preparationScanning,
    scoring: preparationScoring,
  };
  const hydrated = normalizeHydratedSlices(overview.hydrated);

  return {
    recommendation_run_id: runId,
    books,
    recommendations_has_more: overview.recommendations_has_more === true,
    recommendation_genres: recommendationGenres,
    decisions,
    decisions_has_more: overview.decisions_has_more === true,
    decision_genres: decisionGenres,
    history,
    read_countries: readCountries,
    readCount,
    favoriteReadCount,
    shortlistCount,
    candidateCount,
    acceptedCandidateCount,
    recommendedCandidateCount,
    priorDecisionCount,
    preparation,
    overviewJobs: normalizeOverviewJobs(overview.jobs),
    hydrated,
  };
}
