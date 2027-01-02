import { fail as kitFail, redirect } from "@sveltejs/kit";
import type { Actions, PageServerLoad } from "./$types";
import {
  normalizeCatalogQuality,
  type CatalogAuditStatus,
  type CatalogQuality,
} from "#lib/catalog-quality.js";
import {
  normalizeExternalLinkTemplates,
  validateExternalLinkTemplate,
  type ExternalLinkTemplate,
} from "#lib/external-links.js";
import {
  normalizeSavedFilterPresets,
  validateNewFilterPreset,
  validateUpdatedFilterPreset,
  type SavedFilterPreset,
} from "#lib/filter-presets.js";
import {
  MAX_COUNTRY_LENGTH,
  MAX_ORIGINAL_LANGUAGE_LENGTH,
  normalizeCountry,
} from "#lib/world-coverage.js";
import {
  MAX_IMPRINT_LENGTH,
  MAX_PUBLISHER_LENGTH,
} from "#lib/publisher-metadata.js";
import { MAX_SETTING_FACET_LENGTH } from "#lib/setting-facets.js";
import {
  hasAnySimilarSeeds,
  readUrlSimilarSeeds,
} from "#lib/similar-seeds.js";
import {
  MAX_AWARD_NAME_LENGTH,
  normalizeHonorLevelFilter,
  type HonorLevelFilter,
} from "#lib/book-awards.js";
import {
  DEFAULT_MOOD_STRICTNESS,
  normalizeMoodStrictness,
  normalizeMoods,
  normalizePaceFilter,
  type BookMood,
  type BookPaceFilter,
  type MoodStrictness,
} from "#lib/mood-pace.js";
import {
  normalizeReadingGoals,
  validateReadingGoalInput,
  type ReadingGoal,
  type ReadingGoalsMap,
} from "#lib/reading-goals.js";
import {
  normalizeChallengeShortlistOptions,
  normalizeReadingChallenges,
  validateChallengeInput,
  validateChallengeLayoutInput,
  validatePromptTitleInput,
  type ChallengeShortlistOption,
  type ReadingChallenge,
} from "#lib/reading-challenges.js";
import {
  normalizePersonalTags,
  parsePersonalTagsPayload,
} from "#lib/personal-tags.js";
import { parseBookFormatPayload } from "#lib/book-format.js";
import {
  parseAcquisitionSourcePayload,
  parseShelfLocationPayload,
} from "#lib/shelf-acquisition.js";
import {
  MAX_BATCH_ISBN_QUEUE_SIZE,
  normalizeBookBatchIsbn,
  type BatchIsbnCommitItemResult,
  type BatchIsbnDestination,
} from "#lib/batch-isbn-queue.js";
import {
  normalizeReviewDimensions,
  parseReviewDimensionsFormValue,
  type ReviewDimensions,
} from "#lib/review-dimensions.js";
import {
  canonicalGenreKey,
  type MutedGenre,
} from "#lib/muted-genres.js";
import {
  canonicalContentWarningKey,
  normalizeContentWarningMode,
  type ContentWarningMode,
  type ContentWarningTerm,
} from "#lib/content-warnings.js";
import {
  canonicalSeriesKey,
  type MutedSeries,
} from "#lib/muted-series.js";
import {
  SESSION_COOKIE,
  sessionCookieDeleteOptions,
} from "#lib/server/cookies.js";
import {
  EngineError,
  GOODREADS_CSV_LIMIT_MESSAGE,
  GOODREADS_CSV_MAX_BYTES,
  OPML_LIMIT_MESSAGE,
  OPML_MAX_BYTES,
  engine,
  engineWithHeaders,
  engineStatus,
  isPayloadTooLarge,
  resolveDeferredSessionUser,
  sanitizeJobError,
  throwEngineUnavailable,
} from "#lib/server/engine.js";
import { formatReadingSourceProvider } from "#lib/reading-sources.js";
import {
  canonicalIsbn,
  looksLikeIsbnQuery,
} from "#lib/reading-history-metadata.js";
import {
  RESTORE_FENCE_DETAIL,
  isRestoreFenceMessage,
} from "#lib/restore-fence.js";
import {
  MAX_EXCLUDE_GENRE_LENGTH,
  MAX_URL_SEARCH_QUERY_LENGTH,
  normalizeBookLength,
  normalizePublicationYearBounds,
  readAuthorFamiliarity,
  readBookCheckQuery,
  readCountryFamiliarity,
  readDecisionFilter,
  readDiscoverSort,
  readDiscoverSourceId,
  readExcludeGenres,
  readIncludeGenres,
  readReleaseStatus,
  readSeriesMode,
  readView,
  type AuthorFamiliarity,
  type BookLengthBucket,
  type CandidateEligibilityPatch,
  type CountryFamiliarity,
  type DiscoverSort,
  type HydratedOverviewSlices,
  type ReleaseStatus,
  type SeriesMode,
} from "#lib/page-state.js";
import {
  RATING_VALIDATION_MESSAGE,
  isQuarterStarRating,
  parseStarRating,
} from "#lib/reading-history-ratings.js";
import { parseReadReviewFormValue } from "#lib/reading-history-reviews.js";
import {
  normalizeIanaTimeZone,
  parseOptionalReadAtInput,
} from "#lib/reading-history-dates.js";
import {
  buildEngineOverviewPath,
  mapOverviewSlicePayload,
} from "#lib/server/overview.js";
import {
  DNF_REASON_PRESETS,
  MAX_DNF_STOPPED_AT_LENGTH,
  defaultDnfAffectsTaste,
  normalizeDnfAffectsTaste,
  normalizeDnfReason,
  normalizeDnfStoppedAt,
} from "#lib/dnf-reasons.js";
import {
  formatDeferUntilLabel,
  normalizeDeferReason,
  normalizeDeferReturnStatus,
  normalizeDeferUntil,
  type DeferReason,
  DEFAULT_SNOOZE_MONTHS,
  SNOOZE_MONTHS_CHOICES,
  normalizeSnoozeMonths,
  snoozeLengthLabel,
  type SnoozeMonths,
} from "#lib/deferrals.js";
import {
  toPageBook,
  toRecommendationsPage,
  type SimilarAnchor,
  type UpstreamRecommendationsPage,
} from "#lib/server/recommendations.js";
import { hasCachedFormData, requestFormData } from "#lib/server/request-context.js";
import { z } from "zod";
import {
  DEFAULT_API_TOKEN_EXPIRATION,
  DEFAULT_API_TOKEN_SCOPE,
  validateCustomApiTokenDate,
  type ApiTokenScope,
} from "#lib/api-tokens.js";
import { fallbackBackupStatus, type BackupStatus } from "#lib/backup-status.js";
import {
  normalizeMuteRuleLabelText,
  normalizeMuteRuleMode,
  type FollowedAuthor,
  type MutedAuthor,
} from "#lib/muted-authors.js";
import {
  INVALID_LLM_RERANK_MODE_MESSAGE,
  parseLlmRerankMode,
} from "#lib/llm-rerank.js";
import { IDLE_OVERVIEW_JOBS } from "#lib/job-tracker.js";

type SourceFilters = {
  include_genres: string[];
  exclude_genres: string[];
};

type Overview = {
  counts?: {
    reads?: number;
    favorite_reads?: number;
    candidates?: number;
    sources?: number;
    accepted_candidates?: number;
    recommended_candidates?: number;
    decision_candidates?: number;
    shortlist_candidates?: number;
  };
  hydrated?: Partial<HydratedOverviewSlices>;
  preparation?: {
    active?: boolean;
    scanning?: boolean;
    scoring?: boolean;
  };
  jobs?: unknown;
  recommendation_run_id?: string;
  recommendations_has_more?: boolean;
  recommendations: Array<{
    id: number;
    recommendation_run_id?: string;
    title: string;
    author: string;
    description: string;
    cover_url: string;
    source_url: string;
    release_date: string | null;
    date_kind: string;
    genres: string[];
    series_label?: string | null;
    series_name?: string | null;
    series_volume?: string | null;
    is_standalone?: boolean;
    is_series_starter?: boolean;
    series_continuation?: boolean;
    series_context?: string | null;
    known_author?: boolean;
    score: number;
    metadata_confidence: number;
    explanation: string[];
    status: string;
    source_id?: number | null;
    source_name: string | null;
    source_enabled?: boolean;
    quality_status?: string | null;
  }>;
  recommendation_genres?: string[];
  decisions?: Overview["recommendations"];
  decisions_has_more?: boolean;
  decision_genres?: string[];
  history: Array<{
    id: number;
    title: string;
    author: string;
    rating: number | null;
    read_at: string | null;
    source?: string;
    created_at?: string;
  }>;
  sources: Array<{
    id: number;
    name: string;
    url: string;
    enabled: number;
    kind: string;
    is_default: number;
    is_custom?: boolean;
    lifecycle: "permanent" | "one_time";
    filters: SourceFilters;
    last_status: string | null;
    last_scanned_at: string | null;
    last_attempted_at?: string | null;
  }>;
  settings: {
    community_ratings_enabled?: boolean;
    embedding_backend: string;
    embedding_model: string;
    embedding_url: string;
    embedding_api_key_set: boolean;
    embedding_last_status?: string;
    embedding_last_attempt_at?: string;
    embedding_last_success_at?: string;
    embedding_last_error?: string;
    embedding_failure_count?: number;
    embedding_next_retry_at?: string;
    embedding_last_failed_job_kind?: string;
    librarr_url: string;
    librarr_api_key_set: boolean;
    librarr_delivery_last_status?: string;
    librarr_delivery_last_attempt_at?: string;
    librarr_delivery_last_success_at?: string;
    librarr_delivery_last_error?: string;
    librarr_delivery_failure_count?: number;
    librarr_delivery_next_retry_at?: string;
    nyt_api_key_set?: boolean;
    goodreads_rss_url?: string;
    goodreads_rss_last_sync_at?: string;
    goodreads_rss_last_status?: string;
    goodreads_rss_last_attempt_at?: string;
    goodreads_rss_last_error?: string;
    librarr_media_type: "ebook" | "audiobook";
    google_books_api_key_set?: boolean;
    google_books_key_source?: "profile" | "install" | "none";
    google_books_install_key_set?: boolean;
    google_books_install_key_unreadable?: boolean;
    associations?: {
      openlibrary_enabled: boolean;
      openlibrary_contact: string;
      librarything_enabled: boolean;
      librarything_api_key_set: boolean;
      google_books_api_key_set: boolean;
    };
    source_sync_interval_hours: number;
    digest: DigestSettings;
    llm_rerank?: {
      enabled: boolean;
      pairwise_enabled?: boolean;
      mode?: string;
      provider: string;
      api_url: string;
      model: string;
      api_key_set: boolean;
      last_status?: string;
      last_error?: string;
      last_attempt_at?: string;
      last_success_at?: string;
      cooldown_until?: string;
    };
    llm_scoring?: {
      enabled?: boolean;
      model?: string;
      api_key_set?: boolean;
      monthly_budget_usd?: number;
      month_spend_usd?: number;
      last_status?: string;
      last_error?: string;
      last_attempt_at?: string;
      last_success_at?: string;
      retry_count?: number;
      max_retries?: number;
      next_retry_at?: string;
      hold_until?: string;
    };
    api_tokens: Array<{
      id: number;
      name: string;
      token_prefix: string;
      scope?: "read" | "read_write";
      expires_at?: string | null;
      created_at: string;
      last_used_at: string | null;
      revoked_at: string | null;
    }>;
    feed_tokens?: Array<{
      id: number;
      name: string;
      token_prefix: string;
      expires_at?: string | null;
      created_at: string;
      last_used_at: string | null;
      revoked_at: string | null;
    }>;
    muted_authors?: MutedAuthor[];
    followed_authors?: FollowedAuthor[];
    muted_series?: MutedSeries[];
    muted_genres?: MutedGenre[];
    content_warning_terms?: ContentWarningTerm[];
    content_warning_mode?: ContentWarningMode;
    snooze_months?: SnoozeMonths;
    external_link_templates?: ExternalLinkTemplate[];
    saved_filter_presets?: SavedFilterPreset[];
    reading_goals?: ReadingGoalsMap;
    unreadable_secrets?: string[];
  };
};

type DigestDelivery = {
  id: string;
  period_key: string;
  channel: "discord" | "email";
  status: "pending" | "sent" | "failed";
  error: string | null;
  created_at: string;
  updated_at: string;
  sent_at: string | null;
};

type DigestSettings = {
  enabled: boolean;
  channels: Array<"discord" | "email" | "webhook">;
  day: number;
  time: string;
  timezone: string;
  minimum_score: number;
  maximum_books: number;
  only_new: boolean;
  include_quote_resurface?: boolean;
  include_deadlines?: boolean;
  deadline_lookahead_days?: number;
  include_reading_anniversaries?: boolean;
  filter_preset_id?: string;
  filter_preset_name?: string | null;
  filter_preset_missing?: boolean;
  app_url: string;
  discord_webhook_set: boolean;
  email_to: string;
  email_from: string;
  smtp_host: string;
  smtp_port: number;
  smtp_security: "none" | "starttls" | "ssl";
  smtp_username_set: boolean;
  smtp_password_set: boolean;
  webhook_url_set?: boolean;
  webhook_format?: "json" | "text";
  webhook_auth_header_set?: boolean;
  webhook_secret_set?: boolean;
  last_period: string;
  last_delivery: DigestDelivery | null;
  channel_deliveries?: {
    discord: DigestDelivery | null;
    email: DigestDelivery | null;
    webhook?: DigestDelivery | null;
  };
};

const toProfileLlmRerank = (
  raw: Overview["settings"]["llm_rerank"] | undefined,
  fallback?: {
    enabled?: boolean;
    pairwise_enabled?: boolean;
    mode?: string;
    provider?: string;
    api_url?: string;
    model?: string;
    api_key_set?: boolean;
    last_status?: string;
  },
) => ({
  enabled: raw?.enabled ?? fallback?.enabled ?? false,
  pairwise_enabled: raw?.pairwise_enabled ?? fallback?.pairwise_enabled ?? false,
  mode: raw?.mode ?? fallback?.mode ?? "",
  provider: raw?.provider ?? fallback?.provider ?? "",
  api_url:
    raw?.api_url ??
    fallback?.api_url ??
    "https://api.openai.com/v1/chat/completions",
  model: raw?.model ?? fallback?.model ?? "gpt-4o-mini",
  api_key_set: raw?.api_key_set ?? fallback?.api_key_set ?? false,
  last_status: raw?.last_status ?? fallback?.last_status ?? "",
  last_error: raw?.last_error ?? "",
  last_attempt_at: raw?.last_attempt_at ?? "",
  last_success_at: raw?.last_success_at ?? "",
  cooldown_until: raw?.cooldown_until ?? "",
});

const toProfileLlmScoring = (
  raw: Overview["settings"]["llm_scoring"] | undefined,
) => ({
  enabled: raw?.enabled ?? false,
  model: raw?.model ?? "",
  api_key_set: raw?.api_key_set ?? false,
  monthly_budget_usd:
    typeof raw?.monthly_budget_usd === "number" && Number.isFinite(raw.monthly_budget_usd)
      ? raw.monthly_budget_usd
      : 0,
  month_spend_usd:
    typeof raw?.month_spend_usd === "number" && Number.isFinite(raw.month_spend_usd)
      ? raw.month_spend_usd
      : 0,
  last_status: raw?.last_status ?? "",
  last_error: raw?.last_error ?? "",
  last_attempt_at: raw?.last_attempt_at ?? "",
  last_success_at: raw?.last_success_at ?? "",
  retry_count:
    typeof raw?.retry_count === "number" && Number.isFinite(raw.retry_count)
      ? raw.retry_count
      : 0,
  max_retries:
    typeof raw?.max_retries === "number" && Number.isFinite(raw.max_retries)
      ? raw.max_retries
      : 3,
  next_retry_at: raw?.next_retry_at ?? "",
  hold_until: raw?.hold_until ?? "",
});

const NON_DISCOVER_VIEWS = new Set(["saved", "decisions", "sources", "settings"]);

async function resolveExplicitLoadView(
  url: URL,
  request: Request | undefined,
): Promise<string | null> {
  const explicitView = url.searchParams.get("view")?.trim() || null;
  if (explicitView) return explicitView;
  if (readBookCheckQuery(url.searchParams)) return "sources";
  if (request?.method === "POST") {
    const contentType = request.headers?.get("content-type") || "";
    const isFormBody =
      contentType.includes("multipart/form-data") ||
      contentType.includes("application/x-www-form-urlencoded");
    if (isFormBody && (!request.bodyUsed || hasCachedFormData(request))) {
      try {
        const form = await requestFormData(request);
        const submittedView = form.get("view");
        if (typeof submittedView === "string" && submittedView.trim()) {
          return submittedView.trim();
        }
      } catch {
        return null;
      }
    }
  }
  return null;
}

function shouldTrackDiscoverImpressions(
  explicitView: string | null,
  url: URL,
  request: Request | undefined,
): boolean {
  const isInvalidatedDataRequest = (() => {
    if (url.searchParams.has("x-sveltekit-invalidated")) return true;
    if (request?.headers?.get("x-sveltekit-invalidated")?.trim()) return true;
    if (!request?.url) return false;
    try {
      return new URL(request.url).searchParams.has("x-sveltekit-invalidated");
    } catch {
      return false;
    }
  })();
  const isMutationOrRevalidation =
    Boolean(request?.method && !["GET", "HEAD"].includes(request.method)) ||
    isInvalidatedDataRequest;
  if (explicitView) {
    if (explicitView === "discover") return true;
    if (NON_DISCOVER_VIEWS.has(explicitView)) return false;
    return !isMutationOrRevalidation;
  }
  return !isMutationOrRevalidation;
}

export const load: PageServerLoad = async ({ url, request, isDataRequest, locals, cookies }) => {
  if (locals?.engineUnavailable) {
    throwEngineUnavailable(locals.engineUnavailableReason);
  }
  if ((await resolveDeferredSessionUser(locals)) === "failed") {
    if (locals?.user?.must_change_password) {
      throw redirect(303, "/account?force_password_change=1");
    }
    throwEngineUnavailable(locals?.engineUnavailableReason);
  }
  type DigestReviewResponse = {
    ids?: unknown[];
    items?: Overview["recommendations"];
    found?: boolean;
    recommendation_run_id?: string;
  };
  type DigestPreviewResponse = {
    period?: string;
    items?: Overview["recommendations"];
    count?: number;
    minimum_score?: number;
    maximum_books?: number;
  };
  const explicitView = await resolveExplicitLoadView(url, request);
  const activeView = readView(explicitView);
  const trackImpressions = shouldTrackDiscoverImpressions(
    explicitView,
    url,
    request,
  );
  const decisionFilter =
    activeView === "decisions"
      ? readDecisionFilter(url.searchParams.get("filter"))
      : undefined;
  const initialDecisionStatus =
    activeView === "decisions" &&
    (decisionFilter === "waiting" ||
      decisionFilter === "rejected" ||
      decisionFilter === "dnf")
      ? decisionFilter
      : null;
  const decisionSliceRequest = initialDecisionStatus
    ? engineWithHeaders<UpstreamRecommendationsPage>(
        `/api/recommendations?status=${initialDecisionStatus}&limit=24&offset=0`,
      ).catch(() => null)
    : Promise.resolve(null);
  const isInitialGetLoad =
    !request?.method || request.method === "GET" || request.method === "HEAD";
  const requestedBookCheck =
    activeView === "sources" && isInitialGetLoad
      ? readBookCheckQuery(url.searchParams)
      : null;
  type CheckBookSearchMatch = {
    title: string;
    author: string;
    description: string;
    cover_url: string;
    genres: string[];
    release_date: string | null;
    date_kind?: string;
    publish_year: number | null;
    isbn13: string;
    isbn10: string;
    provider: string;
    provider_id: string;
    openlibrary_work_id?: string;
    library_status?:
      | "read"
      | "currently-reading"
      | "did-not-finish"
      | "to-read"
      | "saved"
      | "imported"
      | "maybe_later"
      | "rejected"
      | null;
    library_rating?: number | null;
    candidate_id?: number | null;
  };
  type InitialBookCheckSearchPayload = {
    query: string;
    results: CheckBookSearchMatch[];
    attempted: boolean;
    error: string | null;
  };
  const initialBookCheckSearchRequest: Promise<InitialBookCheckSearchPayload | null> =
    (() => {
      if (!requestedBookCheck) return Promise.resolve(null);
      if (requestedBookCheck.kind === "isbn") {
        const normalizedIsbn = canonicalIsbn(requestedBookCheck.value);
        if (!normalizedIsbn) {
          return Promise.resolve({
            query: requestedBookCheck.value,
            results: [],
            attempted: false,
            error: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
          });
        }
        return engine<{ query: string; results: CheckBookSearchMatch[] }>(
          `/api/check-book/search?q=${encodeURIComponent(normalizedIsbn)}&limit=5`,
        )
          .then((result) => ({
            query: result.query || normalizedIsbn,
            results: Array.isArray(result.results) ? result.results : [],
            attempted: true,
            error: null,
          }))
          .catch((error) => ({
            query: normalizedIsbn,
            results: [],
            attempted: false,
            error: message(error),
          }));
      }
      if (
        looksLikeIsbnQuery(requestedBookCheck.value) &&
        !canonicalIsbn(requestedBookCheck.value)
      ) {
        return Promise.resolve({
          query: requestedBookCheck.value,
          results: [],
          attempted: false,
          error: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
        });
      }
      return engine<{ query: string; results: CheckBookSearchMatch[] }>(
        `/api/check-book/search?q=${encodeURIComponent(requestedBookCheck.value)}&limit=5`,
      )
        .then((result) => ({
          query: result.query || requestedBookCheck.value,
          results: Array.isArray(result.results) ? result.results : [],
          attempted: true,
          error: null,
        }))
        .catch((error) => ({
          query: requestedBookCheck.value,
          results: [],
          attempted: false,
          error: message(error),
        }));
    })();
  const fetchBackupStatus = () =>
    engine<BackupStatus>("/api/backups")
      .then((status) => ({
        ...fallbackBackupStatus,
        ...status,
        recovery_hold: Boolean(status.recovery_hold),
        recovery_hold_at: status.recovery_hold_at ?? null,
        retention_paused: Boolean(status.retention_paused ?? status.recovery_hold),
      }))
      .catch(() => fallbackBackupStatus);
  const digestFlagged = url.searchParams.get("digest") === "1";
  const rawDigestPeriod = url.searchParams.get("digest_period")?.trim() ?? "";
  let digestPeriod =
    rawDigestPeriod && (activeView === "discover" || digestFlagged)
      ? rawDigestPeriod
      : null;
  let review: DigestReviewResponse | null = null;
  const shouldTrackDigestReview = !isDataRequest && trackImpressions;
  if (digestPeriod) {
    review = await engine<DigestReviewResponse>(
      `/api/digest/review?period=${encodeURIComponent(digestPeriod)}${shouldTrackDigestReview ? "" : "&track_impressions=false"}`,
    ).catch(() => null);
    if (!review || review.found === false) {
      digestPeriod = null;
    }
  }
  const hasDigestReview = Boolean(digestPeriod && review);
  const hasDigestReviewOnDiscover = activeView === "discover" && hasDigestReview;
  const isDigestThresholdPreview =
    activeView === "discover" &&
    url.searchParams.get("digest") === "1" &&
    !url.searchParams.has("digest_period");
  const isDiscoverFilterEligible =
    activeView === "discover" &&
    !hasDigestReviewOnDiscover &&
    !isDigestThresholdPreview;
  const requestedDiscoverSearch = isDiscoverFilterEligible
    ? (url.searchParams.get("q")?.trim() ?? "").slice(
        0,
        MAX_URL_SEARCH_QUERY_LENGTH,
      )
    : "";
  const requestedDiscoverSearchMode: "literal" | "semantic" =
    isDiscoverFilterEligible &&
    url.searchParams.get("search_mode")?.trim().toLowerCase() === "semantic"
      ? "semantic"
      : "literal";
  const requestedDiscoverGenres = isDiscoverFilterEligible
    ? readIncludeGenres(url.searchParams)
    : [];
  const requestedDiscoverGenre = requestedDiscoverGenres[0] ?? "";
  const requestedDiscoverSourceId = isDiscoverFilterEligible
    ? readDiscoverSourceId(url.searchParams.get("source"))
    : null;
  const requestedSimilarSeeds = isDiscoverFilterEligible
    ? readUrlSimilarSeeds(url.searchParams)
    : {
        similarToReads: [],
        similarToCandidates: [],
        notSimilarToReads: [],
        notSimilarToCandidates: [],
        similarToList: null,
        similarToFavorites: false,
      };
  const requestedSimilarToReads = requestedSimilarSeeds.similarToReads;
  const requestedSimilarToCandidates = requestedSimilarSeeds.similarToCandidates;
  const requestedNotSimilarToReads = requestedSimilarSeeds.notSimilarToReads;
  const requestedNotSimilarToCandidates =
    requestedSimilarSeeds.notSimilarToCandidates;
  const requestedSimilarToRead = requestedSimilarToReads[0] ?? null;
  const requestedSimilarToCandidate = requestedSimilarToCandidates[0] ?? null;
  const requestedSimilarToList = requestedSimilarSeeds.similarToList;
  const requestedSimilarToFavorites = requestedSimilarSeeds.similarToFavorites;
  const hasRequestedSimilarFilter = hasAnySimilarSeeds(requestedSimilarSeeds);
  const requestedDiscoverExcludeGenres = isDiscoverFilterEligible
    ? readExcludeGenres(url.searchParams)
    : [];
  const requestedDiscoverLength: BookLengthBucket = isDiscoverFilterEligible
    ? normalizeBookLength(url.searchParams.get("length"))
    : "";
  const {
    publishedAfter: requestedDiscoverPublishedAfter,
    publishedBefore: requestedDiscoverPublishedBefore,
  } = isDiscoverFilterEligible
    ? normalizePublicationYearBounds(
        url.searchParams.get("published_after"),
        url.searchParams.get("published_before"),
      )
    : { publishedAfter: null, publishedBefore: null };
  const requestedDiscoverSeriesMode: SeriesMode = isDiscoverFilterEligible
    ? readSeriesMode(url.searchParams.get("series"))
    : "all";
  const requestedDiscoverAuthorFamiliarity: AuthorFamiliarity =
    isDiscoverFilterEligible
      ? readAuthorFamiliarity(url.searchParams.get("author_familiarity"))
      : "all";
  const requestedDiscoverReleaseStatus: ReleaseStatus = isDiscoverFilterEligible
    ? readReleaseStatus(url.searchParams.get("release_status"))
    : "all";
  const requestedDiscoverAward = isDiscoverFilterEligible
    ? (url.searchParams.get("award")?.trim() ?? "").slice(0, MAX_AWARD_NAME_LENGTH)
    : "";
  const requestedDiscoverHonorLevel: HonorLevelFilter = isDiscoverFilterEligible
    ? normalizeHonorLevelFilter(url.searchParams.get("honor_level"))
    : "";
  const requestedDiscoverTranslatedOnly =
    isDiscoverFilterEligible &&
    url.searchParams.get("translated_only") === "true";
  const requestedDiscoverOriginalLanguage = isDiscoverFilterEligible
    ? (url.searchParams.get("original_language")?.trim() ?? "").slice(
        0,
        MAX_ORIGINAL_LANGUAGE_LENGTH,
      )
    : "";
  const requestedDiscoverCountry = isDiscoverFilterEligible
    ? (url.searchParams.get("country")?.trim() ?? "").slice(0, MAX_COUNTRY_LENGTH)
    : "";
  const requestedDiscoverPublisher = isDiscoverFilterEligible
    ? (url.searchParams.get("publisher")?.trim() ?? "").slice(0, MAX_PUBLISHER_LENGTH)
    : "";
  const requestedDiscoverImprint = isDiscoverFilterEligible
    ? (url.searchParams.get("imprint")?.trim() ?? "").slice(0, MAX_IMPRINT_LENGTH)
    : "";
  const requestedDiscoverCountryFamiliarity: CountryFamiliarity =
    isDiscoverFilterEligible
      ? readCountryFamiliarity(url.searchParams.get("country_familiarity"))
      : "all";
  const requestedDiscoverSettingPlace = isDiscoverFilterEligible
    ? (url.searchParams.get("setting_place")?.trim() ?? "").slice(0, MAX_SETTING_FACET_LENGTH)
    : "";
  const requestedDiscoverSettingPeriod = isDiscoverFilterEligible
    ? (url.searchParams.get("setting_period")?.trim() ?? "").slice(0, MAX_SETTING_FACET_LENGTH)
    : "";
  const requestedDiscoverMoods: BookMood[] = isDiscoverFilterEligible
    ? normalizeMoods(
        url.searchParams.getAll("mood").flatMap((entry) => entry.split(",")),
      )
    : [];
  const requestedDiscoverPace: BookPaceFilter = isDiscoverFilterEligible
    ? normalizePaceFilter(url.searchParams.get("pace"))
    : "";
  const requestedDiscoverMoodStrictness: MoodStrictness = isDiscoverFilterEligible
    ? normalizeMoodStrictness(url.searchParams.get("mood_strictness"))
    : DEFAULT_MOOD_STRICTNESS;
  const requestedDiscoverEffectiveMoodStrictness: MoodStrictness | undefined =
    requestedDiscoverMoods.length > 0 ||
    requestedDiscoverPace !== "" ||
    requestedDiscoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS
      ? requestedDiscoverMoodStrictness
      : undefined;
  const rawRequestedDiscoverSort: DiscoverSort = isDiscoverFilterEligible
    ? readDiscoverSort(url.searchParams.get("sort"))
    : "score";
  const requestedDiscoverSort: DiscoverSort =
    rawRequestedDiscoverSort === "contrast" && hasRequestedSimilarFilter
      ? "score"
      : rawRequestedDiscoverSort;
  const hasRequestedDiscoverUrlFilter =
    requestedDiscoverSearch !== "" ||
    requestedDiscoverGenre !== "" ||
    requestedDiscoverSourceId !== null ||
    hasRequestedSimilarFilter ||
    requestedDiscoverExcludeGenres.length > 0 ||
    requestedDiscoverLength !== "" ||
    requestedDiscoverPublishedAfter !== null ||
    requestedDiscoverPublishedBefore !== null ||
    requestedDiscoverSeriesMode !== "all" ||
    requestedDiscoverAuthorFamiliarity !== "all" ||
    requestedDiscoverReleaseStatus !== "all" ||
    requestedDiscoverAward !== "" ||
    requestedDiscoverHonorLevel !== "" ||
    requestedDiscoverTranslatedOnly ||
    requestedDiscoverOriginalLanguage !== "" ||
    requestedDiscoverCountry !== "" ||
    requestedDiscoverPublisher !== "" ||
    requestedDiscoverImprint !== "" ||
    requestedDiscoverCountryFamiliarity !== "all" ||
    requestedDiscoverSettingPlace !== "" ||
    requestedDiscoverSettingPeriod !== "" ||
    requestedDiscoverMoods.length > 0 ||
    requestedDiscoverPace !== "" ||
    requestedDiscoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS ||
    requestedDiscoverSort !== "score";
  const discoverFilteredSliceRequest = hasRequestedDiscoverUrlFilter
    ? (() => {
        const params =
          requestedDiscoverSourceId !== null && !hasRequestedSimilarFilter
            ? new URLSearchParams({
                status: "recommended",
                source_id: String(requestedDiscoverSourceId),
                limit: "24",
                offset: "0",
              })
            : new URLSearchParams({
                status: "recommended",
                limit: "24",
                offset: "0",
              });
        if (requestedDiscoverSearch) {
          params.set("search", requestedDiscoverSearch);
          if (
            requestedDiscoverSearchMode === "semantic" &&
            !hasRequestedSimilarFilter
          ) {
            params.set("search_mode", "semantic");
          }
        }
        for (const genre of requestedDiscoverGenres) {
          params.append("genre", genre);
        }
        if (requestedDiscoverSourceId !== null && hasRequestedSimilarFilter) {
          params.set("source_id", String(requestedDiscoverSourceId));
        }
        if (requestedSimilarToFavorites) {
          params.set("similar_to_favorites", "1");
        } else if (requestedSimilarToList !== null) {
          params.set("similar_to_list", String(requestedSimilarToList));
        } else {
          for (const readId of requestedSimilarToReads) {
            params.append("similar_to_read", String(readId));
          }
          for (const candidateId of requestedSimilarToCandidates) {
            params.append("similar_to_candidate", String(candidateId));
          }
          for (const readId of requestedNotSimilarToReads) {
            params.append("not_similar_to_read", String(readId));
          }
          for (const candidateId of requestedNotSimilarToCandidates) {
            params.append("not_similar_to_candidate", String(candidateId));
          }
        }
        for (const genre of requestedDiscoverExcludeGenres) {
          params.append("exclude_genre", genre);
        }
        if (requestedDiscoverLength) {
          params.set("length", requestedDiscoverLength);
        }
        if (requestedDiscoverPublishedAfter !== null) {
          params.set("published_after", String(requestedDiscoverPublishedAfter));
        }
        if (requestedDiscoverPublishedBefore !== null) {
          params.set("published_before", String(requestedDiscoverPublishedBefore));
        }
        if (requestedDiscoverSeriesMode !== "all") {
          params.set("series_mode", requestedDiscoverSeriesMode);
        }
        if (requestedDiscoverAuthorFamiliarity !== "all") {
          params.set(
            "author_familiarity",
            requestedDiscoverAuthorFamiliarity,
          );
        }
        if (requestedDiscoverReleaseStatus !== "all") {
          params.set("release_status", requestedDiscoverReleaseStatus);
        }
        if (requestedDiscoverAward) {
          params.set("award", requestedDiscoverAward);
        }
        if (requestedDiscoverHonorLevel) {
          params.set("honor_level", requestedDiscoverHonorLevel);
        }
        if (requestedDiscoverTranslatedOnly) {
          params.set("translated_only", "true");
        }
        if (requestedDiscoverOriginalLanguage) {
          params.set("original_language", requestedDiscoverOriginalLanguage);
        }
        if (requestedDiscoverCountry) {
          params.set("country", requestedDiscoverCountry);
        }
        if (requestedDiscoverPublisher) {
          params.set("publisher", requestedDiscoverPublisher);
        }
        if (requestedDiscoverImprint) {
          params.set("imprint", requestedDiscoverImprint);
        }
        if (requestedDiscoverCountryFamiliarity !== "all") {
          params.set(
            "country_familiarity",
            requestedDiscoverCountryFamiliarity,
          );
        }
        if (requestedDiscoverSettingPlace) {
          params.set("setting_place", requestedDiscoverSettingPlace);
        }
        if (requestedDiscoverSettingPeriod) {
          params.set("setting_period", requestedDiscoverSettingPeriod);
        }
        for (const mood of requestedDiscoverMoods) {
          params.append("mood", mood);
        }
        if (requestedDiscoverPace) {
          params.set("pace", requestedDiscoverPace);
        }
        if (requestedDiscoverEffectiveMoodStrictness) {
          params.set("mood_strictness", requestedDiscoverEffectiveMoodStrictness);
        }
        if (requestedDiscoverSort !== "score") {
          params.set("sort", requestedDiscoverSort);
        }
        return engineWithHeaders<UpstreamRecommendationsPage>(
          `/api/recommendations?${params.toString()}`,
        ).catch(() => null);
      })()
    : Promise.resolve(null);
  const shouldTrackDiscoverRun =
    activeView === "discover" &&
    !hasRequestedDiscoverUrlFilter &&
    !hasDigestReviewOnDiscover &&
    !isDigestThresholdPreview &&
    !isDataRequest &&
    trackImpressions;
  const isUntrackedDiscoverLoad =
    activeView === "discover" &&
    !hasDigestReviewOnDiscover &&
    !isDigestThresholdPreview &&
    !shouldTrackDiscoverRun;
  const overviewPath = buildEngineOverviewPath({
    view: isUntrackedDiscoverLoad ? "sources" : activeView,
    filter: decisionFilter,
    recommendationLimit: 24,
    decisionLimit: 24,
    trackImpressions:
      activeView === "discover" && !hasDigestReviewOnDiscover
        ? shouldTrackDiscoverRun
        : undefined,
    trackRecommendations: !hasDigestReview,
    includeRecommendationGenres:
      isUntrackedDiscoverLoad && hasRequestedDiscoverUrlFilter ? true : undefined,
  });
  const overviewRequest = engine<Overview>(overviewPath);
  const isDigestPreviewRequested =
    digestFlagged && !url.searchParams.has("digest_period");
  const digestPreviewRequest = isDigestPreviewRequested
    ? engine<DigestPreviewResponse>("/api/digest/preview").catch(() => null)
    : Promise.resolve(null);
  const isSettings = activeView === "settings";
  const backupStatusRequest = isSettings
    ? fetchBackupStatus()
    : Promise.resolve(null);
  const catalogQualityRequest = isSettings
    ? engine<unknown>("/api/candidates/quality").catch(() => null)
    : Promise.resolve(null);
  const digestDeliveriesRequest = isSettings
    ? engine<{ deliveries?: DigestDelivery[] }>("/api/digest/deliveries").catch(
        () => null,
      )
    : Promise.resolve(null);
  let overview: Overview;
  try {
    overview = await overviewRequest;
  } catch (error) {
    if (error instanceof EngineError && error.status === 401) {
      cookies?.delete(SESSION_COOKIE, sessionCookieDeleteOptions(url));
      const next = `${url.pathname}${url.search}`;
      throw redirect(303, `/login?next=${encodeURIComponent(next)}`);
    }
    if (
      error instanceof EngineError &&
      error.status === 503 &&
      isRestoreFenceMessage(error.message)
    ) {
      const [initialBackupStatus] = await Promise.all([
        backupStatusRequest,
        catalogQualityRequest,
        digestDeliveriesRequest,
        digestPreviewRequest,
        decisionSliceRequest,
        discoverFilteredSliceRequest,
      ]);
      const backupStatus = initialBackupStatus ?? (await fetchBackupStatus());
      const defaultDigest: DigestSettings = {
        enabled: false,
        channels: [],
        day: 1,
        time: "09:00",
        timezone: "UTC",
        minimum_score: 70,
        maximum_books: 5,
        only_new: true,
        include_quote_resurface: false,
        include_deadlines: false,
        deadline_lookahead_days: 14,
        include_reading_anniversaries: false,
        app_url: url.origin,
        discord_webhook_set: false,
        email_to: "",
        email_from: "",
        smtp_host: "",
        smtp_port: 587,
        smtp_security: "starttls",
        smtp_username_set: false,
        smtp_password_set: false,
        webhook_url_set: false,
        webhook_format: "json",
        webhook_auth_header_set: false,
        webhook_secret_set: false,
        last_period: "",
        last_delivery: null,
      };
      return {
        user: locals.user,
        restoreFenced: true,
        restoreFenceDetail: RESTORE_FENCE_DETAIL,
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: [],
        decisions: [],
        decisions_has_more: false,
        decision_genres: [],
        decision_slice: null,
        discover_source_slice: null,
        discover_source_notice: null,
        discover_similar_slice: null,
        discover_filtered_slice: null,
        discover_exclude_slice: null,
        initialBookCheckSearch: null as InitialBookCheckSearchPayload | null,
        history: [],
        read_countries: [] as string[],
        readCount: 0,
        favoriteReadCount: 0,
        shortlistCount: 0,
        overviewJobs: IDLE_OVERVIEW_JOBS,
        hydrated: {
          discover: false,
          saved: false,
          decisions: false,
          history: false,
        },
        backupStatus,
        catalogQuality: normalizeCatalogQuality(null),
        digestDeliveries: [] as DigestDelivery[],
        digestReview: {
          requested: false,
          ids: [] as number[],
          books: [],
        },
        digestPreview: {
          requested: false,
          ids: [] as number[],
          books: [],
        },
        sources: [],
        readingChallenges: [] as ReadingChallenge[],
        challengeShortlistBooks: [] as ChallengeShortlistOption[],
        readingChallengesLoaded: false,
        profile: {
          goodreads_url: "",
          goodreads_rss_last_sync_at: "",
          goodreads_rss_last_status: "",
          goodreads_rss_last_attempt_at: "",
          goodreads_rss_last_error: "",
          default_source_id: null as number | null,
          default_source_enabled: 1,
          librar_url: "",
          librar_connected: 0,
          community_ratings_enabled: false,
          embedding_backend: "local",
          embedding_model: "",
          embedding_url: "",
          embedding_api_key_set: false,
          librarr_url: "",
          librarr_api_key_set: false,
          nyt_api_key_set: false,
          librarr_media_type: "audiobook" as const,
          google_books_api_key_set: false,
          google_books_key_source: "none" as "profile" | "install" | "none",
          google_books_install_key_set: false,
          google_books_install_key_unreadable: false,
          source_sync_interval_hours: 24,
          digest: defaultDigest,
          llm_rerank: toProfileLlmRerank(undefined),
          llm_scoring: toProfileLlmScoring(undefined),
          api_tokens: [],
          feed_tokens: [],
          muted_authors: [] as MutedAuthor[],
          followed_authors: [] as FollowedAuthor[],
          muted_series: [] as MutedSeries[],
          muted_genres: [] as MutedGenre[],
          content_warning_terms: [] as ContentWarningTerm[],
          content_warning_mode: "flag" as ContentWarningMode,
          snooze_months: DEFAULT_SNOOZE_MONTHS,
          external_link_templates: [] as ExternalLinkTemplate[],
          saved_filter_presets: [] as SavedFilterPreset[],
          reading_goals: {} as ReadingGoalsMap,
          unreadable_secrets: [] as string[],
        },
      };
    }
    throwEngineUnavailable(error);
  }
  const [
    rawBackupStatus,
    rawCatalogQuality,
    rawDigestDeliveries,
    rawDigestPreview,
    rawDecisionSlice,
    rawDiscoverFilteredSlice,
    initialBookCheckSearch,
  ] = await Promise.all([
    backupStatusRequest,
    catalogQualityRequest,
    digestDeliveriesRequest,
    digestPreviewRequest,
    decisionSliceRequest,
    discoverFilteredSliceRequest,
    initialBookCheckSearchRequest,
  ]);
  const readingChallenges: ReadingChallenge[] = [];
  const challengeShortlistBooks: ChallengeShortlistOption[] = [];
  const backupStatus: BackupStatus | null = rawBackupStatus
    ? {
        ...rawBackupStatus,
        recovery_hold: Boolean(rawBackupStatus.recovery_hold),
        recovery_hold_at: rawBackupStatus.recovery_hold_at ?? null,
      }
    : null;
  const catalogQuality = isSettings ? normalizeCatalogQuality(rawCatalogQuality) : null;
  const digestDeliveries: DigestDelivery[] | null = isSettings
    ? Array.isArray(rawDigestDeliveries?.deliveries)
      ? rawDigestDeliveries.deliveries
      : []
    : null;
  const builtIn = overview.sources.find((source) => source.is_default);
  const mappedOverview = mapOverviewSlicePayload(overview, {
    trackDiscoverRun: shouldTrackDiscoverRun,
  });
  const { books } = mappedOverview;
  const mappedDecisionSlice =
    initialDecisionStatus && rawDecisionSlice
      ? toRecommendationsPage({
          data: rawDecisionSlice.data,
          headers: rawDecisionSlice.headers,
          limit: 24,
        })
      : null;
  const decisionSlice = mappedDecisionSlice
    ? {
        status: initialDecisionStatus!,
        items: mappedDecisionSlice.items,
        has_more: mappedDecisionSlice.has_more,
      }
    : null;
  type DiscoverSourceNotice = {
    reason: "paused" | "missing";
    source_id: number;
    label: string | null;
  };
  let discoverSourceSlice: {
    source_id: number;
    q: string;
    genre: string;
    genres?: string[];
    exclude_genres: string[];
    length: BookLengthBucket;
    published_after: number | null;
    published_before: number | null;
    series_mode: SeriesMode;
    author_familiarity: AuthorFamiliarity;
    release_status: ReleaseStatus;
    award: string;
    honor_level: HonorLevelFilter;
    translated_only: boolean;
    original_language: string;
    country: string;
    publisher: string;
    imprint: string;
    country_familiarity: CountryFamiliarity;
    setting_place: string;
    setting_period: string;
    moods: BookMood[];
    pace: BookPaceFilter;
    mood_strictness?: MoodStrictness;
    sort: DiscoverSort;
    items: typeof books;
    has_more: boolean;
    recommendation_run_id: string;
  } | null = null;
  let discoverSourceNotice: DiscoverSourceNotice | null = null;
  if (requestedDiscoverSourceId !== null) {
    const matchedBuiltIn =
      builtIn && builtIn.id === requestedDiscoverSourceId ? builtIn : null;
    const matchedSource = matchedBuiltIn
      ? null
      : (overview.sources.find(
          (source) => !source.is_default && source.id === requestedDiscoverSourceId,
        ) ?? null);
    if (matchedBuiltIn) {
      if (Boolean(matchedBuiltIn.enabled)) {
        if (!hasRequestedSimilarFilter && rawDiscoverFilteredSlice) {
          const mappedSourceSlice = toRecommendationsPage({
            data: rawDiscoverFilteredSlice.data,
            headers: rawDiscoverFilteredSlice.headers,
            limit: 24,
          });
          discoverSourceSlice = {
            source_id: requestedDiscoverSourceId,
            q: requestedDiscoverSearch,
            genre: requestedDiscoverGenre,
            ...(requestedDiscoverGenres.length > 0
              ? { genres: requestedDiscoverGenres }
              : {}),
            exclude_genres: requestedDiscoverExcludeGenres,
            length: requestedDiscoverLength,
            published_after: requestedDiscoverPublishedAfter,
            published_before: requestedDiscoverPublishedBefore,
            series_mode: requestedDiscoverSeriesMode,
            author_familiarity: requestedDiscoverAuthorFamiliarity,
            release_status: requestedDiscoverReleaseStatus,
            award: requestedDiscoverAward,
            honor_level: requestedDiscoverHonorLevel,
            translated_only: requestedDiscoverTranslatedOnly,
            original_language: requestedDiscoverOriginalLanguage,
            country: requestedDiscoverCountry,
            publisher: requestedDiscoverPublisher,
            imprint: requestedDiscoverImprint,
            country_familiarity: requestedDiscoverCountryFamiliarity,
            setting_place: requestedDiscoverSettingPlace,
            setting_period: requestedDiscoverSettingPeriod,
            moods: requestedDiscoverMoods,
            pace: requestedDiscoverPace,
            ...(requestedDiscoverEffectiveMoodStrictness
              ? { mood_strictness: requestedDiscoverEffectiveMoodStrictness }
              : {}),
            sort: requestedDiscoverSort,
            items: mappedSourceSlice.items,
            has_more: mappedSourceSlice.has_more,
            recommendation_run_id: mappedSourceSlice.recommendation_run_id,
          };
        }
      } else {
        discoverSourceNotice = {
          reason: "paused",
          source_id: requestedDiscoverSourceId,
          label: matchedBuiltIn.name?.trim() || "Bookward demo books",
        };
      }
    } else if (matchedSource) {
      if (Boolean(matchedSource.enabled)) {
        if (!hasRequestedSimilarFilter && rawDiscoverFilteredSlice) {
          const mappedSourceSlice = toRecommendationsPage({
            data: rawDiscoverFilteredSlice.data,
            headers: rawDiscoverFilteredSlice.headers,
            limit: 24,
          });
          discoverSourceSlice = {
            source_id: requestedDiscoverSourceId,
            q: requestedDiscoverSearch,
            genre: requestedDiscoverGenre,
            ...(requestedDiscoverGenres.length > 0
              ? { genres: requestedDiscoverGenres }
              : {}),
            exclude_genres: requestedDiscoverExcludeGenres,
            length: requestedDiscoverLength,
            published_after: requestedDiscoverPublishedAfter,
            published_before: requestedDiscoverPublishedBefore,
            series_mode: requestedDiscoverSeriesMode,
            author_familiarity: requestedDiscoverAuthorFamiliarity,
            release_status: requestedDiscoverReleaseStatus,
            award: requestedDiscoverAward,
            honor_level: requestedDiscoverHonorLevel,
            translated_only: requestedDiscoverTranslatedOnly,
            original_language: requestedDiscoverOriginalLanguage,
            country: requestedDiscoverCountry,
            publisher: requestedDiscoverPublisher,
            imprint: requestedDiscoverImprint,
            country_familiarity: requestedDiscoverCountryFamiliarity,
            setting_place: requestedDiscoverSettingPlace,
            setting_period: requestedDiscoverSettingPeriod,
            moods: requestedDiscoverMoods,
            pace: requestedDiscoverPace,
            ...(requestedDiscoverEffectiveMoodStrictness
              ? { mood_strictness: requestedDiscoverEffectiveMoodStrictness }
              : {}),
            sort: requestedDiscoverSort,
            items: mappedSourceSlice.items,
            has_more: mappedSourceSlice.has_more,
            recommendation_run_id: mappedSourceSlice.recommendation_run_id,
          };
        }
      } else {
        discoverSourceNotice = {
          reason: "paused",
          source_id: requestedDiscoverSourceId,
          label: matchedSource.name?.trim() || null,
        };
      }
    } else {
      discoverSourceNotice = {
        reason: "missing",
        source_id: requestedDiscoverSourceId,
        label: null,
      };
    }
  }
  let discoverSimilarSlice: {
    similar_to_read: number | null;
    similar_to_candidate: number | null;
    similar_to_list: number | null;
    similar_to_favorites?: boolean;
    similar_to_reads?: number[];
    similar_to_candidates?: number[];
    not_similar_to_reads?: number[];
    not_similar_to_candidates?: number[];
    source_id: number | null;
    q: string;
    genre: string;
    genres?: string[];
    exclude_genres: string[];
    length: BookLengthBucket;
    published_after: number | null;
    published_before: number | null;
    series_mode: SeriesMode;
    author_familiarity: AuthorFamiliarity;
    release_status: ReleaseStatus;
    award: string;
    honor_level: HonorLevelFilter;
    translated_only: boolean;
    original_language: string;
    country: string;
    publisher: string;
    imprint: string;
    country_familiarity: CountryFamiliarity;
    setting_place: string;
    setting_period: string;
    moods: BookMood[];
    pace: BookPaceFilter;
    mood_strictness?: MoodStrictness;
    sort: DiscoverSort;
    items: typeof books;
    has_more: boolean;
    similar_anchor: SimilarAnchor | null;
  } | null = null;
  if (hasRequestedSimilarFilter && rawDiscoverFilteredSlice) {
    const mappedSimilarSlice = toRecommendationsPage({
      data: rawDiscoverFilteredSlice.data,
      headers: rawDiscoverFilteredSlice.headers,
      limit: 24,
    });
    discoverSimilarSlice = {
      similar_to_read: requestedSimilarToRead,
      similar_to_candidate: requestedSimilarToCandidate,
      similar_to_list: requestedSimilarToList,
      ...(requestedSimilarToFavorites ? { similar_to_favorites: true } : {}),
      ...(requestedSimilarToReads.length > 0
        ? { similar_to_reads: requestedSimilarToReads }
        : {}),
      ...(requestedSimilarToCandidates.length > 0
        ? { similar_to_candidates: requestedSimilarToCandidates }
        : {}),
      ...(requestedNotSimilarToReads.length > 0
        ? { not_similar_to_reads: requestedNotSimilarToReads }
        : {}),
      ...(requestedNotSimilarToCandidates.length > 0
        ? { not_similar_to_candidates: requestedNotSimilarToCandidates }
        : {}),
      source_id: discoverSourceNotice ? null : requestedDiscoverSourceId,
      q: requestedDiscoverSearch,
      genre: requestedDiscoverGenre,
      ...(requestedDiscoverGenres.length > 0
        ? { genres: requestedDiscoverGenres }
        : {}),
      exclude_genres: requestedDiscoverExcludeGenres,
      length: requestedDiscoverLength,
      published_after: requestedDiscoverPublishedAfter,
      published_before: requestedDiscoverPublishedBefore,
      series_mode: requestedDiscoverSeriesMode,
      author_familiarity: requestedDiscoverAuthorFamiliarity,
      release_status: requestedDiscoverReleaseStatus,
      award: requestedDiscoverAward,
      honor_level: requestedDiscoverHonorLevel,
      translated_only: requestedDiscoverTranslatedOnly,
      original_language: requestedDiscoverOriginalLanguage,
      country: requestedDiscoverCountry,
      publisher: requestedDiscoverPublisher,
      imprint: requestedDiscoverImprint,
      country_familiarity: requestedDiscoverCountryFamiliarity,
      setting_place: requestedDiscoverSettingPlace,
      setting_period: requestedDiscoverSettingPeriod,
      moods: requestedDiscoverMoods,
      pace: requestedDiscoverPace,
      ...(requestedDiscoverEffectiveMoodStrictness
        ? { mood_strictness: requestedDiscoverEffectiveMoodStrictness }
        : {}),
      sort: requestedDiscoverSort,
      items: mappedSimilarSlice.items,
      has_more: mappedSimilarSlice.has_more,
      similar_anchor: mappedSimilarSlice.similar_anchor ?? null,
    };
  }
  let discoverFilteredSlice: {
    q: string;
    search_mode?: "literal" | "semantic";
    semantic_search?: import("#lib/server/recommendations.js").SemanticSearchMeta | null;
    genre: string;
    genres?: string[];
    exclude_genres: string[];
    length: BookLengthBucket;
    published_after: number | null;
    published_before: number | null;
    series_mode: SeriesMode;
    author_familiarity: AuthorFamiliarity;
    release_status: ReleaseStatus;
    award: string;
    honor_level: HonorLevelFilter;
    translated_only: boolean;
    original_language: string;
    country: string;
    publisher: string;
    imprint: string;
    country_familiarity: CountryFamiliarity;
    setting_place: string;
    setting_period: string;
    moods: BookMood[];
    pace: BookPaceFilter;
    mood_strictness?: MoodStrictness;
    sort: DiscoverSort;
    items: typeof books;
    has_more: boolean;
    recommendation_run_id: string;
  } | null = null;
  if (
    hasRequestedDiscoverUrlFilter &&
    !hasRequestedSimilarFilter &&
    requestedDiscoverSourceId === null &&
    rawDiscoverFilteredSlice
  ) {
    const mappedFilteredSlice = toRecommendationsPage({
      data: rawDiscoverFilteredSlice.data,
      headers: rawDiscoverFilteredSlice.headers,
      limit: 24,
    });
    discoverFilteredSlice = {
      q: requestedDiscoverSearch,
      ...(requestedDiscoverSearchMode === "semantic" && requestedDiscoverSearch
        ? { search_mode: "semantic" as const }
        : {}),
      ...(mappedFilteredSlice.semantic_search
        ? { semantic_search: mappedFilteredSlice.semantic_search }
        : {}),
      genre: requestedDiscoverGenre,
      ...(requestedDiscoverGenres.length > 0
        ? { genres: requestedDiscoverGenres }
        : {}),
      exclude_genres: requestedDiscoverExcludeGenres,
      length: requestedDiscoverLength,
      published_after: requestedDiscoverPublishedAfter,
      published_before: requestedDiscoverPublishedBefore,
      series_mode: requestedDiscoverSeriesMode,
      author_familiarity: requestedDiscoverAuthorFamiliarity,
      release_status: requestedDiscoverReleaseStatus,
      award: requestedDiscoverAward,
      honor_level: requestedDiscoverHonorLevel,
      translated_only: requestedDiscoverTranslatedOnly,
      original_language: requestedDiscoverOriginalLanguage,
      country: requestedDiscoverCountry,
      publisher: requestedDiscoverPublisher,
      imprint: requestedDiscoverImprint,
      country_familiarity: requestedDiscoverCountryFamiliarity,
      setting_place: requestedDiscoverSettingPlace,
      setting_period: requestedDiscoverSettingPeriod,
      moods: requestedDiscoverMoods,
      pace: requestedDiscoverPace,
      ...(requestedDiscoverEffectiveMoodStrictness
        ? { mood_strictness: requestedDiscoverEffectiveMoodStrictness }
        : {}),
      sort: requestedDiscoverSort,
      items: mappedFilteredSlice.items,
      has_more: mappedFilteredSlice.has_more,
      recommendation_run_id: mappedFilteredSlice.recommendation_run_id,
    };
  }
  const discoverExcludeSlice = null as {
    q?: string;
    genre?: string;
    genres?: string[];
    exclude_genres: string[];
    length?: BookLengthBucket;
    published_after?: number | null;
    published_before?: number | null;
    series_mode?: SeriesMode;
    author_familiarity?: AuthorFamiliarity;
    release_status?: ReleaseStatus;
    award?: string;
    honor_level?: HonorLevelFilter;
    translated_only?: boolean;
    original_language?: string;
    country?: string;
    publisher?: string;
    imprint?: string;
    country_familiarity?: CountryFamiliarity;
    setting_place?: string;
    setting_period?: string;
    moods?: BookMood[];
    pace?: BookPaceFilter;
    mood_strictness?: MoodStrictness;
    sort?: DiscoverSort;
    items: typeof books;
    has_more: boolean;
    recommendation_run_id: string;
  } | null;
  const overviewBooksById = new Map(books.map((book) => [book.id, book]));
  let digestReviewIds: number[] = [];
  let digestReviewBooks: typeof books = [];
  if (digestPeriod && review) {
    digestReviewIds = Array.isArray(review.ids)
      ? review.ids.filter((value): value is number => Number.isInteger(value))
      : [];
    const digestRunId =
      typeof review.recommendation_run_id === "string"
        ? review.recommendation_run_id.trim()
        : "";
    if (Array.isArray(review.items)) {
      digestReviewBooks = review.items.map((item) =>
        toPageBook({
          ...item,
          recommendation_run_id:
            item.status === "recommended"
              ? item.recommendation_run_id?.trim() || digestRunId
              : "",
        }),
      );
    } else {
      digestReviewBooks = digestReviewIds
        .map((id) => overviewBooksById.get(id))
        .filter((item): item is (typeof books)[number] => Boolean(item && item.status === "recommended"));
    }
  }
  let digestPreviewRequested = false;
  let digestPreviewIds: number[] = [];
  let digestPreviewBooks: typeof books = [];
  if (isDigestPreviewRequested && Array.isArray(rawDigestPreview?.items)) {
    digestPreviewRequested = true;
    digestPreviewBooks = rawDigestPreview.items.map((item) => {
      const overviewMatch = overviewBooksById.get(item.id);
      const itemStatus = item.status ?? "recommended";
      const runId =
        itemStatus === "recommended"
          ? item.recommendation_run_id?.trim() ||
            (overviewMatch?.status === "recommended"
              ? overviewMatch.recommendation_run_id?.trim()
              : "") ||
            mappedOverview.recommendation_run_id
          : "";
      return toPageBook({
        ...item,
        status: itemStatus,
        recommendation_run_id: runId,
      });
    });
    digestPreviewIds = digestPreviewBooks.map((book) => book.id);
  }
  return {
    user: locals.user,
    restoreFenced: false,
    restoreFenceDetail: "",
    recommendation_run_id: mappedOverview.recommendation_run_id,
    books,
    recommendations_has_more: mappedOverview.recommendations_has_more,
    recommendation_genres: mappedOverview.recommendation_genres,
    decisions: mappedOverview.decisions,
    decisions_has_more: mappedOverview.decisions_has_more,
    decision_genres: mappedOverview.decision_genres,
    decision_slice: decisionSlice,
    discover_source_slice: discoverSourceSlice,
    discover_source_notice: discoverSourceNotice,
    discover_similar_slice: discoverSimilarSlice,
    discover_filtered_slice: discoverFilteredSlice,
    discover_exclude_slice: discoverExcludeSlice,
    initialBookCheckSearch,
    history: mappedOverview.history,
    read_countries: mappedOverview.read_countries,
    readCount: mappedOverview.readCount,
    favoriteReadCount: mappedOverview.favoriteReadCount,
    shortlistCount: mappedOverview.shortlistCount,
    candidateCount: mappedOverview.candidateCount,
    acceptedCandidateCount: mappedOverview.acceptedCandidateCount,
    recommendedCandidateCount: mappedOverview.recommendedCandidateCount,
    priorDecisionCount: mappedOverview.priorDecisionCount,
    preparation: mappedOverview.preparation,
    overviewJobs: mappedOverview.overviewJobs,
    hydrated:
      isUntrackedDiscoverLoad
        ? { ...mappedOverview.hydrated, discover: true }
        : mappedOverview.hydrated,
    backupStatus,
    catalogQuality,
    digestDeliveries,
    digestReview: {
      requested: Boolean(digestPeriod),
      ids: digestReviewIds,
      books: digestReviewBooks,
    },
    digestPreview: {
      requested: digestPreviewRequested,
      ids: digestPreviewIds,
      books: digestPreviewBooks,
    },
    sources: overview.sources
      .filter((source) => !source.is_default)
      .map((source) => ({
        ...source,
        last_status: source.last_status?.startsWith("error:")
          ? `error:${sanitizeJobError(source.last_status.slice("error:".length)) ?? ""}`
          : source.last_status,
        label: source.name,
        is_custom: source.is_custom ?? source.kind === "web",
      })),
    readingChallenges,
    challengeShortlistBooks,
    readingChallengesLoaded: false,
    profile: {
      goodreads_url: overview.settings.goodreads_rss_url ?? "",
      goodreads_rss_last_sync_at: overview.settings.goodreads_rss_last_sync_at ?? "",
      goodreads_rss_last_status: overview.settings.goodreads_rss_last_status ?? "",
      goodreads_rss_last_attempt_at: overview.settings.goodreads_rss_last_attempt_at ?? "",
      goodreads_rss_last_error: overview.settings.goodreads_rss_last_error ?? "",
      default_source_id: builtIn?.id ?? null,
      default_source_enabled: builtIn?.enabled ?? 1,
      librar_url: overview.settings.librarr_url,
      librar_connected: overview.settings.librarr_api_key_set ? 1 : 0,
      ...overview.settings,
      llm_rerank: toProfileLlmRerank(overview.settings.llm_rerank),
      llm_scoring: toProfileLlmScoring(overview.settings.llm_scoring),
      source_sync_interval_hours: overview.settings.source_sync_interval_hours ?? 24,
      digest: overview.settings.digest,
      // Keep the UI compatible while an already-running engine is being
      // restarted onto the API-token migration.
      api_tokens: Array.isArray(overview.settings.api_tokens)
        ? overview.settings.api_tokens
        : [],
      feed_tokens: Array.isArray(overview.settings.feed_tokens)
        ? overview.settings.feed_tokens
        : [],
      muted_authors: Array.isArray(overview.settings.muted_authors)
        ? overview.settings.muted_authors.filter(
            (entry): entry is MutedAuthor =>
              Boolean(entry && typeof entry.key === "string" && typeof entry.name === "string"),
          )
        : [],
      followed_authors: Array.isArray(overview.settings.followed_authors)
        ? overview.settings.followed_authors.filter(
            (entry): entry is FollowedAuthor =>
              Boolean(entry && typeof entry.key === "string" && typeof entry.name === "string"),
          )
        : [],
      muted_series: Array.isArray(overview.settings.muted_series)
        ? overview.settings.muted_series.filter(
            (entry): entry is MutedSeries =>
              Boolean(entry && typeof entry.key === "string" && typeof entry.name === "string"),
          )
        : [],
      muted_genres: Array.isArray(overview.settings.muted_genres)
        ? overview.settings.muted_genres.filter(
            (entry): entry is MutedGenre =>
              Boolean(entry && typeof entry.key === "string" && typeof entry.name === "string"),
          )
        : [],
      content_warning_terms: Array.isArray(overview.settings.content_warning_terms)
        ? overview.settings.content_warning_terms.filter(
            (entry): entry is ContentWarningTerm =>
              Boolean(entry && typeof entry.key === "string" && typeof entry.name === "string"),
          )
        : [],
      content_warning_mode: normalizeContentWarningMode(
        overview.settings.content_warning_mode,
      ),
      snooze_months: normalizeSnoozeMonths(overview.settings.snooze_months),
      external_link_templates: normalizeExternalLinkTemplates(
        overview.settings.external_link_templates,
      ),
      saved_filter_presets: normalizeSavedFilterPresets(
        overview.settings.saved_filter_presets,
      ),
      reading_goals: normalizeReadingGoals(overview.settings.reading_goals),
      unreadable_secrets: Array.isArray(overview.settings.unreadable_secrets)
        ? overview.settings.unreadable_secrets
        : [],
    },
  };
};

const idSchema = z.coerce.number().int().positive();
const urlSchema = z.url();
// Keep in sync with the engine's RatingListIn and PICK_LIMIT.
const ratingKey = z.string().regex(/^[a-f0-9]{20}$/);
const ratingPicks = z.array(z.object({
  key: ratingKey,
  title: z.string().min(1),
  author: z.string().min(1),
  reason: z.string().optional(),
  genres: z.array(z.string()),
  matched_content_warnings: z.array(z.string()),
})).max(20);
const fail = <T extends { message: string }>(statusCode: number, data: T) =>
  kitFail(statusCode, { ...data, error: true as const });
// Keep in sync with BULK_SOURCE_TOGGLE_MAX_IDS in engine/afterword_engine/main.py.
const BULK_SOURCE_TOGGLE_MAX_IDS = 10000;

const normalizeQueuedJobId = (value: unknown): string | null => {
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed ? trimmed : null;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  return null;
};
const collectQueuedJobIds = (...values: unknown[]): string[] => {
  const ids: string[] = [];
  for (const value of values) {
    const normalized = normalizeQueuedJobId(value);
    if (normalized && !ids.includes(normalized)) ids.push(normalized);
  }
  return ids;
};
const withQueuedJobId = <T extends Record<string, unknown>>(
  payload: T,
  rawJobId: unknown,
) => {
  const jobId = normalizeQueuedJobId(rawJobId);
  return jobId ? { ...payload, job_id: jobId } : payload;
};
const withQueuedJobIds = <T extends Record<string, unknown>>(
  payload: T,
  rawJobIds: readonly unknown[],
) => {
  const ids = collectQueuedJobIds(...rawJobIds);
  if (ids.length === 0) return payload;
  if (ids.length === 1) return { ...payload, job_id: ids[0] };
  return { ...payload, job_id: ids[0], job_ids: ids };
};
const comparableSourceUrl = (value: string) => {
  try {
    return new URL(value).href;
  } catch {
    return value.trim();
  }
};
const message = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "The engine could not complete that request.";
const formText = (data: FormData, key: string) => String(data.get(key) ?? "").trim();
const sourceGenreList = (value: FormDataEntryValue | null) => {
  const seen = new Set<string>();
  return String(value ?? "")
    .split(",")
    .map((item) => item.trim().replace(/\s+/g, " ").slice(0, 80))
    .filter((item) => {
      const key = item.toLowerCase();
      if (!item || seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, 12);
};
const sourceFiltersFromForm = (data: FormData): SourceFilters => ({
  include_genres: sourceGenreList(data.get("includeGenres")),
  exclude_genres: sourceGenreList(data.get("excludeGenres")),
});
const optionalFormText = (data: FormData, key: string) => {
  const value = formText(data, key);
  return value || undefined;
};
const parseReadAtDateInput = (
  raw: string,
  timezone?: unknown,
) => parseOptionalReadAtInput(raw, timezone);
const toPageSource = (source: Overview["sources"][number]) => ({
  ...source,
  ...(source.last_status !== undefined
    ? {
        last_status: source.last_status?.startsWith("error:")
          ? `error:${sanitizeJobError(source.last_status.slice("error:".length)) ?? ""}`
          : source.last_status,
      }
    : {}),
  label: source.name,
  is_custom: source.is_custom ?? source.kind === "web",
});
type EngineCandidateEligibilityItem = {
  id?: unknown;
  source_id?: unknown;
  source_name?: unknown;
  source_enabled?: unknown;
  source_filter_eligible?: unknown;
  quality_status?: unknown;
  explanation?: unknown;
};
const toCandidateEligibilityDelta = (
  raw: unknown,
): CandidateEligibilityPatch[] | undefined => {
  if (!Array.isArray(raw)) return undefined;
  const patches: CandidateEligibilityPatch[] = [];
  for (const entry of raw as EngineCandidateEligibilityItem[]) {
    const id = Number(entry?.id);
    if (!Number.isInteger(id) || id <= 0) continue;
    const explanation = Array.isArray(entry?.explanation)
      ? entry.explanation.filter((item): item is string => typeof item === "string")
      : undefined;
    patches.push({
      id,
      ...(entry?.source_id === null || typeof entry?.source_id === "number"
        ? { source_id: entry.source_id }
        : {}),
      ...(entry?.source_name === null || typeof entry?.source_name === "string"
        ? { source_name: entry.source_name }
        : {}),
      ...(typeof entry?.source_enabled === "boolean"
        ? { source_enabled: entry.source_enabled }
        : {}),
      ...(typeof entry?.source_filter_eligible === "boolean"
        ? { source_filter_eligible: entry.source_filter_eligible }
        : {}),
      ...(entry?.quality_status === null || typeof entry?.quality_status === "string"
        ? { quality_status: entry.quality_status }
        : {}),
      ...(explanation
        ? {
            explanation,
            reason: explanation.join(" · "),
          }
        : {}),
    });
  }
  return patches;
};
const updateSourceLifecycle = async (
  rawId: FormDataEntryValue | null,
  rawLifecycle: FormDataEntryValue | null,
) => {
  const id = idSchema.safeParse(rawId);
  const lifecycle = z.enum(["permanent", "one_time"]).safeParse(rawLifecycle);
  if (!id.success || !lifecycle.success)
    return fail(400, { message: "Invalid source." });
  try {
    const updated = await engine<{
      job_id?: string | number | null;
      source?: Overview["sources"][number] | null;
      candidate_eligibility?: unknown;
    }>(`/api/sources/${id.data}`, {
      method: "PUT",
      body: JSON.stringify({ lifecycle: lifecycle.data }),
    });
    const candidateEligibility = toCandidateEligibilityDelta(
      updated?.candidate_eligibility,
    );
    const jobId = normalizeQueuedJobId(updated?.job_id);
    const scanSuffix = jobId ? "; a fresh scan is queued." : ".";
    return withQueuedJobId(
      {
        message:
          lifecycle.data === "one_time"
            ? `Source changed to a one-time import${scanSuffix}`
            : `Source restored to a permanent feed${scanSuffix}`,
        delta: {
          ...(updated?.source
          ? { sourceUpsert: toPageSource(updated.source) }
          : {
              sourcePatch: {
                id: id.data,
                lifecycle: lifecycle.data,
                ...(lifecycle.data === "one_time"
                  ? { last_scanned_at: null, last_attempted_at: null }
                  : {}),
              },
            }),
            ...(candidateEligibility ? { candidateEligibility } : {}),
          },
        },
        jobId,
      );
  } catch (error) {
    return fail(engineStatus(error), { message: message(error) });
  }
};
type SyncedShelves = Partial<
  Record<"to-read" | "currently-reading" | "did-not-finish", number>
>;

function formatSyncedShelvesSummary(
  shelves?: SyncedShelves | null,
  shelfItems?: number | null,
): string | null {
  if (shelves) {
    const toRead = Math.max(0, Math.trunc(Number(shelves["to-read"] ?? 0) || 0));
    const currentlyReading = Math.max(
      0,
      Math.trunc(Number(shelves["currently-reading"] ?? 0) || 0),
    );
    const didNotFinish = Math.max(
      0,
      Math.trunc(Number(shelves["did-not-finish"] ?? 0) || 0),
    );
    const total = toRead + currentlyReading + didNotFinish;
    if (total > 0) {
      const parts: string[] = [];
      if (toRead > 0) parts.push(`${toRead} to-read`);
      if (currentlyReading > 0) parts.push(`${currentlyReading} currently-reading`);
      if (didNotFinish > 0) parts.push(`${didNotFinish} did-not-finish`);
      const shelfNoun = total === 1 ? "shelf book" : "shelf books";
      return `${total} ${shelfNoun} (${parts.join(", ")})`;
    }
  }
  const fallbackTotal = Math.max(0, Math.trunc(Number(shelfItems ?? 0) || 0));
  if (fallbackTotal === 0) return null;
  const fallbackNoun = fallbackTotal === 1 ? "shelf book" : "shelf books";
  return `${fallbackTotal} ${fallbackNoun}`;
}

type CsvDiagnosticRow = {
  rowNumber: number;
  title: string;
  reason: string;
  rawValue?: string;
};

type CsvEngineDiagnosticRow = {
  row_number?: unknown;
  title?: unknown;
  reason?: unknown;
  raw_value?: unknown;
};

type BookwardJsonCollectionCounts = {
  shortlist: number;
  decisions: number;
  challenges: number;
  lists: number;
  book_relationships: number;
  book_components: number;
  custom_field_definitions: number;
  quotes: number;
  completions: number;
  awards: number;
  companion_links: number;
};

type CsvEngineResponse = {
  imported: number;
  source?: string;
  shelves?: SyncedShelves;
  shelf_items?: number;
  active_loans?: number;
  active_holds?: number;
  collections?: Partial<Record<keyof BookwardJsonCollectionCounts, unknown>>;
  job_id?: string | number | null;
  total_rows?: number;
  duplicates_merged?: number;
  skipped?: number;
  invalid_ratings?: number;
  unique_tags?: number;
  tagged_books?: number;
  skip_reasons?: CsvEngineDiagnosticRow[];
  truncated_skips?: boolean;
  invalid_rating_rows?: CsvEngineDiagnosticRow[];
  truncated_invalid_ratings?: boolean;
  duplicate_rows?: CsvEngineDiagnosticRow[];
  truncated_duplicates?: boolean;
};

type CsvPreviewEngineResponse = {
  source?: string;
  needs_column_mapping?: boolean;
  detected_headers?: unknown[];
  sample_columns?: Array<{
    header?: unknown;
    samples?: unknown[];
    suggested_field?: unknown;
  }>;
  suggested_column_map?: Record<string, unknown>;
  applied_column_map?: Record<string, unknown>;
  total_rows?: number;
  ready_to_import?: number;
  matched_existing?: number;
  matched_by_id?: number;
  new_books?: number;
  shelves?: SyncedShelves;
  shelf_items?: number;
  active_loans?: number;
  active_holds?: number;
  collections?: Partial<Record<keyof BookwardJsonCollectionCounts, unknown>>;
  duplicates_merged?: number;
  skipped?: number;
  invalid_ratings?: number;
  importable_invalid_ratings?: number;
  unique_tags?: number;
  tagged_books?: number;
  items?: Array<{
    title?: unknown;
    author?: unknown;
    rating?: unknown;
    read_at?: unknown;
    isbn?: unknown;
    tags?: unknown;
  }>;
  truncated_items?: boolean;
  skip_reasons?: CsvEngineDiagnosticRow[];
  truncated_skips?: boolean;
  invalid_rating_rows?: CsvEngineDiagnosticRow[];
  truncated_invalid_ratings?: boolean;
  duplicate_rows?: CsvEngineDiagnosticRow[];
  truncated_duplicates?: boolean;
};

function normalizeBookwardCollectionCounts(
  raw?: Partial<Record<keyof BookwardJsonCollectionCounts, unknown>> | null,
): BookwardJsonCollectionCounts | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const count = (key: keyof BookwardJsonCollectionCounts): number =>
    Math.max(0, Math.trunc(Number(raw[key] ?? 0) || 0));
  return {
    shortlist: count("shortlist"),
    decisions: count("decisions"),
    challenges: count("challenges"),
    lists: count("lists"),
    book_relationships: count("book_relationships"),
    book_components: count("book_components"),
    custom_field_definitions: count("custom_field_definitions"),
    quotes: count("quotes"),
    completions: count("completions"),
    awards: count("awards"),
    companion_links: count("companion_links"),
  };
}

function formatBookwardCollectionSummaryParts(
  collections?: BookwardJsonCollectionCounts,
): string[] {
  if (!collections) return [];
  const entries: Array<[number, string, string]> = [
    [collections.shortlist, "shortlist book", "shortlist books"],
    [collections.decisions, "decision", "decisions"],
    [collections.lists, "list", "lists"],
    [collections.challenges, "challenge", "challenges"],
    [collections.book_relationships, "relationship", "relationships"],
    [collections.book_components, "component", "components"],
    [
      collections.custom_field_definitions,
      "custom field",
      "custom fields",
    ],
    [collections.quotes, "quote", "quotes"],
    [collections.completions, "completion", "completions"],
    [collections.awards, "award", "awards"],
    [collections.companion_links, "companion link", "companion links"],
  ];
  return entries
    .filter(([value]) => value > 0)
    .map(([value, singular, plural]) => `${value} ${value === 1 ? singular : plural}`);
}

function normalizeCsvDiagnosticRows(
  rows?: CsvEngineDiagnosticRow[] | null,
): CsvDiagnosticRow[] {
  if (!Array.isArray(rows)) return [];
  return rows.slice(0, 50).map((entry) => {
    const rawValue = String(entry?.raw_value ?? "").slice(0, 160);
    return {
      rowNumber: Math.max(1, Math.trunc(Number(entry?.row_number ?? 1) || 1)),
      title: String(entry?.title ?? "(untitled)").slice(0, 200),
      reason: String(entry?.reason ?? "").slice(0, 240),
      ...(rawValue ? { rawValue } : {}),
    };
  });
}

function normalizeCsvShelves(shelves?: SyncedShelves | null): Record<string, number> {
  return {
    "to-read": Math.max(0, Math.trunc(Number(shelves?.["to-read"] ?? 0) || 0)),
    "currently-reading": Math.max(
      0,
      Math.trunc(Number(shelves?.["currently-reading"] ?? 0) || 0),
    ),
    "did-not-finish": Math.max(
      0,
      Math.trunc(Number(shelves?.["did-not-finish"] ?? 0) || 0),
    ),
  };
}

function isRawEbook(file: File) {
  return /\.(epub|opf)$/i.test(file.name.trim()) ||
    ["application/epub+zip", "application/oebps-package+xml"].includes(file.type);
}

async function handleCsvPreview(request: Request) {
  let incoming: FormData;
  try {
    incoming = await request.formData();
  } catch (error) {
    if (isPayloadTooLarge(error)) {
      return fail(413, { message: GOODREADS_CSV_LIMIT_MESSAGE });
    }
    throw error;
  }
  const file = incoming.get("file");
  if (!(file instanceof File) || file.size === 0)
    return fail(400, { message: "Choose a CSV or TSV library export." });
  if (isRawEbook(file))
    return fail(400, { message: "Use the local EPUB or OPF picker to extract metadata first." });
  if (file.size > GOODREADS_CSV_MAX_BYTES)
    return fail(413, { message: GOODREADS_CSV_LIMIT_MESSAGE });
  const rawColumnMap = String(incoming.get("column_map") ?? "").trim();
  const rawConflictMode = String(incoming.get("conflict_mode") ?? "").trim();
  const conflictMode = z
    .enum(["merge", "fill_missing", "replace"])
    .safeParse(rawConflictMode || "merge");
  if (!conflictMode.success) {
    return fail(400, { message: "Invalid conflict handling mode." });
  }
  const body = new FormData();
  body.set("file", file, file.name);
  if (rawColumnMap) {
    body.set("column_map", rawColumnMap);
  }
  if (rawConflictMode) {
    body.set("conflict_mode", conflictMode.data);
  }
  try {
    const result = await engine<CsvPreviewEngineResponse>(
      "/api/import/csv/preview",
      { method: "POST", body, signal: request.signal },
      120_000,
    );
    const source = String(result.source ?? "goodreads_csv");
    const provider = formatReadingSourceProvider(source);
    const needsColumnMapping = Boolean(result.needs_column_mapping);
    const detectedHeaders = Array.isArray(result.detected_headers)
      ? result.detected_headers
          .map((header) => String(header ?? "").trim())
          .filter(Boolean)
          .slice(0, 100)
      : [];
    const sampleColumns = Array.isArray(result.sample_columns)
      ? result.sample_columns.slice(0, 100).flatMap((col) => {
          const header = String(col?.header ?? "").trim();
          if (!header) return [];
          const samples = Array.isArray(col?.samples)
            ? col.samples
                .map((sample) => String(sample ?? "").trim())
                .filter(Boolean)
                .slice(0, 3)
            : [];
          const suggestedField = String(col?.suggested_field ?? "").trim();
          return [{ header, samples, suggestedField }];
        })
      : [];
    const normalizeColumnMapRecord = (
      raw?: Record<string, unknown> | null,
    ): Record<string, string> => {
      if (!raw || typeof raw !== "object") return {};
      const out: Record<string, string> = {};
      for (const [key, val] of Object.entries(raw)) {
        const cleanedKey = key.trim();
        const cleanedVal = String(val ?? "").trim();
        if (cleanedKey && cleanedVal) {
          out[cleanedKey] = cleanedVal;
        }
      }
      return out;
    };
    const suggestedColumnMap = normalizeColumnMapRecord(result.suggested_column_map);
    const appliedColumnMap = normalizeColumnMapRecord(result.applied_column_map);
    const shelves = normalizeCsvShelves(result.shelves);
    const shelfItems =
      typeof result.shelf_items === "number"
        ? Math.max(0, Math.trunc(result.shelf_items))
        : shelves["to-read"] + shelves["currently-reading"] + shelves["did-not-finish"];
    const readyToImport = Math.max(0, Math.trunc(Number(result.ready_to_import ?? 0) || 0));
    const matchedExisting = Math.max(
      0,
      Math.trunc(Number(result.matched_existing ?? 0) || 0),
    );
    const matchedById = Math.max(
      0,
      Math.trunc(Number(result.matched_by_id ?? 0) || 0),
    );
    const newBooks =
      typeof result.new_books === "number"
        ? Math.max(0, Math.trunc(result.new_books))
        : Math.max(0, readyToImport - matchedExisting);
    const totalRows = Math.max(0, Math.trunc(Number(result.total_rows ?? readyToImport) || 0));
    const activeLoans = Math.max(
      0,
      Math.trunc(Number(result.active_loans ?? 0) || 0),
    );
    const activeHolds = Math.max(
      0,
      Math.trunc(Number(result.active_holds ?? 0) || 0),
    );
    const collections = normalizeBookwardCollectionCounts(result.collections);
    const duplicatesMerged = Math.max(
      0,
      Math.trunc(Number(result.duplicates_merged ?? 0) || 0),
    );
    const skipped = Math.max(0, Math.trunc(Number(result.skipped ?? 0) || 0));
    const invalidRatings = Math.max(
      0,
      Math.trunc(Number(result.invalid_ratings ?? 0) || 0),
    );
    const importableInvalidRatings = Math.max(
      0,
      Math.trunc(Number(result.importable_invalid_ratings ?? 0) || 0),
    );
    const uniqueTags = Math.max(
      0,
      Math.trunc(Number(result.unique_tags ?? 0) || 0),
    );
    const taggedBooks = Math.max(
      0,
      Math.trunc(Number(result.tagged_books ?? 0) || 0),
    );
    const rawItems = Array.isArray(result.items) ? result.items : [];
    const items = rawItems.slice(0, 25).flatMap((entry) => {
      const title = String(entry?.title ?? "").trim();
      const author = String(entry?.author ?? "").trim();
      if (!title) return [];
      const rating =
        typeof entry?.rating === "number" && Number.isFinite(entry.rating)
          ? entry.rating
          : null;
      const readAt =
        typeof entry?.read_at === "string" && entry.read_at.trim()
          ? entry.read_at.trim()
          : null;
      const isbn =
        typeof entry?.isbn === "string" && entry.isbn.trim()
          ? entry.isbn.trim()
          : undefined;
      const tags = Array.isArray(entry?.tags)
        ? entry.tags
            .map((tag) => (typeof tag === "string" ? tag.trim() : ""))
            .filter(Boolean)
            .slice(0, 20)
        : [];
      return [
        {
          title,
          author,
          rating,
          readAt,
          ...(isbn ? { isbn } : {}),
          ...(tags.length > 0 ? { tags } : {}),
        },
      ];
    });
    const skipReasons = normalizeCsvDiagnosticRows(result.skip_reasons);
    const invalidRatingRows = normalizeCsvDiagnosticRows(result.invalid_rating_rows);
    const duplicateRows = normalizeCsvDiagnosticRows(result.duplicate_rows);
    const summaryParts = [`Detected ${provider}`];
    if (source !== "libby_timeline" || readyToImport > 0) {
      summaryParts.push(
        `${readyToImport} book${readyToImport === 1 ? "" : "s"} ready`,
      );
    }
    if (shelfItems > 0) {
      summaryParts.push(`${shelfItems} shelf item${shelfItems === 1 ? "" : "s"}`);
    }
    if (activeLoans > 0) {
      summaryParts.push(
        `${activeLoans} active loan${activeLoans === 1 ? "" : "s"}`,
      );
    }
    if (activeHolds > 0) {
      summaryParts.push(
        `${activeHolds} active hold${activeHolds === 1 ? "" : "s"}`,
      );
    }
    summaryParts.push(...formatBookwardCollectionSummaryParts(collections));
    if (uniqueTags > 0 && taggedBooks > 0) {
      summaryParts.push(
        `${uniqueTags} custom tag${uniqueTags === 1 ? "" : "s"} across ${taggedBooks} book${taggedBooks === 1 ? "" : "s"}`,
      );
    }
    if (invalidRatings > 0) {
      summaryParts.push(
        `${invalidRatings} invalid rating${invalidRatings === 1 ? "" : "s"}`,
      );
    }
    return {
      message: needsColumnMapping
        ? `Detected ${detectedHeaders.length} column${detectedHeaders.length === 1 ? "" : "s"} — map your CSV columns below and preview again.`
        : `${summaryParts.join(" · ")}.`,
      csvPreview: {
        source,
        provider,
        ...(needsColumnMapping ? { needsColumnMapping: true } : {}),
        ...(detectedHeaders.length > 0 ? { detectedHeaders } : {}),
        ...(sampleColumns.length > 0 ? { sampleColumns } : {}),
        ...(Object.keys(suggestedColumnMap).length > 0 ? { suggestedColumnMap } : {}),
        ...(Object.keys(appliedColumnMap).length > 0 ? { appliedColumnMap } : {}),
        totalRows,
        readyToImport,
        ...(matchedExisting > 0 ? { matchedExisting } : {}),
        ...(matchedById > 0 ? { matchedById } : {}),
        ...(matchedExisting > 0 ? { newBooks } : {}),
        shelves,
        shelfItems,
        ...(activeLoans > 0 ? { activeLoans } : {}),
        ...(activeHolds > 0 ? { activeHolds } : {}),
        ...(collections ? { collections } : {}),
        duplicatesMerged,
        skipped,
        invalidRatings,
        importableInvalidRatings,
        uniqueTags,
        taggedBooks,
        items,
        ...(result.truncated_items || readyToImport > items.length
          ? { truncatedItems: true }
          : {}),
        skipReasons,
        ...(result.truncated_skips || skipped > skipReasons.length
          ? { truncatedSkips: true }
          : {}),
        invalidRatingRows,
        ...(result.truncated_invalid_ratings ||
        invalidRatings > invalidRatingRows.length
          ? { truncatedInvalidRatings: true }
          : {}),
        duplicateRows,
        ...(result.truncated_duplicates ||
        duplicatesMerged > duplicateRows.length
          ? { truncatedDuplicates: true }
          : {}),
      },
    };
  } catch (error) {
    return fail(engineStatus(error), { message: message(error) });
  }
}

async function handleCsvImport(request: Request) {
  let incoming: FormData;
  try {
    incoming = await request.formData();
  } catch (error) {
    if (isPayloadTooLarge(error)) {
      return fail(413, { message: GOODREADS_CSV_LIMIT_MESSAGE });
    }
    throw error;
  }
  const file = incoming.get("file");
  if (!(file instanceof File) || file.size === 0)
    return fail(400, { message: "Choose a CSV or TSV library export." });
  if (isRawEbook(file))
    return fail(400, { message: "Use the local EPUB or OPF picker to extract metadata first." });
  if (file.size > GOODREADS_CSV_MAX_BYTES)
    return fail(413, { message: GOODREADS_CSV_LIMIT_MESSAGE });
  const rawInvalidRatingMode = String(
    incoming.get("invalid_rating_mode") ?? "",
  ).trim();
  const invalidRatingMode = z
    .enum(["fail", "import_unrated", "skip_row"])
    .safeParse(rawInvalidRatingMode || "fail");
  if (!invalidRatingMode.success) {
    return fail(400, { message: "Invalid rating handling mode." });
  }
  const rawColumnMap = String(incoming.get("column_map") ?? "").trim();
  const rawConflictMode = String(incoming.get("conflict_mode") ?? "").trim();
  const conflictMode = z
    .enum(["merge", "fill_missing", "replace"])
    .safeParse(rawConflictMode || "merge");
  if (!conflictMode.success) {
    return fail(400, { message: "Invalid conflict handling mode." });
  }
  const body = new FormData();
  body.set("file", file, file.name);
  if (rawInvalidRatingMode) {
    body.set("invalid_rating_mode", invalidRatingMode.data);
  }
  if (rawColumnMap) {
    body.set("column_map", rawColumnMap);
  }
  if (rawConflictMode) {
    body.set("conflict_mode", conflictMode.data);
  }
  try {
    const result = await engine<CsvEngineResponse>(
      "/api/import/csv",
      { method: "POST", body, signal: request.signal },
      120_000,
    );
    const source = String(result.source ?? "goodreads_csv");
    const provider = formatReadingSourceProvider(result.source);
    const noun = result.imported === 1 ? "book" : "books";
    const shelfSummary = formatSyncedShelvesSummary(
      result.shelves,
      result.shelf_items,
    );
    const activeLoans = Math.max(
      0,
      Math.trunc(Number(result.active_loans ?? 0) || 0),
    );
    const activeHolds = Math.max(
      0,
      Math.trunc(Number(result.active_holds ?? 0) || 0),
    );
    const collections = normalizeBookwardCollectionCounts(result.collections);
    const collectionParts = formatBookwardCollectionSummaryParts(collections);
    const libbySummaryParts: string[] = [];
    if (activeLoans > 0) {
      libbySummaryParts.push(
        `${activeLoans} active loan${activeLoans === 1 ? "" : "s"}`,
      );
    }
    if (activeHolds > 0) {
      libbySummaryParts.push(
        `${activeHolds} active hold${activeHolds === 1 ? "" : "s"}`,
      );
    }
    const baseImportSummary =
      source === "libby_timeline" && result.imported === 0
        ? libbySummaryParts.length > 0
          ? `Synced ${libbySummaryParts.join(" and ")} from ${provider}`
          : shelfSummary
            ? `Synced ${shelfSummary} from ${provider}`
            : "Synced Libby timeline"
        : shelfSummary
          ? result.imported === 0
            ? `Synced ${shelfSummary} from ${provider}`
            : `Imported ${result.imported} ${noun} and synced ${shelfSummary} from ${provider}`
          : `Imported ${result.imported} ${noun} from ${provider}`;
    const importSummary =
      collectionParts.length > 0
        ? `${baseImportSummary} (${collectionParts.join(", ")})`
        : baseImportSummary;
    const hasDiagnostics =
      typeof result.total_rows === "number" ||
      typeof result.active_loans === "number" ||
      typeof result.active_holds === "number" ||
      Boolean(collections) ||
      typeof result.duplicates_merged === "number" ||
      typeof result.skipped === "number" ||
      typeof result.invalid_ratings === "number" ||
      typeof result.unique_tags === "number" ||
      typeof result.tagged_books === "number" ||
      Array.isArray(result.skip_reasons);
    const csvImport = hasDiagnostics
      ? (() => {
          const shelves = normalizeCsvShelves(result.shelves);
          const shelfItems =
            typeof result.shelf_items === "number"
              ? Math.max(0, Math.trunc(result.shelf_items))
              : shelves["to-read"] +
                shelves["currently-reading"] +
                shelves["did-not-finish"];
          const duplicatesMerged = Math.max(
            0,
            Math.trunc(Number(result.duplicates_merged ?? 0) || 0),
          );
          const skipped = Math.max(
            0,
            Math.trunc(Number(result.skipped ?? 0) || 0),
          );
          const invalidRatings = Math.max(
            0,
            Math.trunc(Number(result.invalid_ratings ?? 0) || 0),
          );
          const uniqueTags = Math.max(
            0,
            Math.trunc(Number(result.unique_tags ?? 0) || 0),
          );
          const taggedBooks = Math.max(
            0,
            Math.trunc(Number(result.tagged_books ?? 0) || 0),
          );
          const skipReasons = normalizeCsvDiagnosticRows(result.skip_reasons);
          const invalidRatingRows = normalizeCsvDiagnosticRows(
            result.invalid_rating_rows,
          );
          const duplicateRows = normalizeCsvDiagnosticRows(
            result.duplicate_rows,
          );
          return {
            imported: Math.max(0, Math.trunc(Number(result.imported ?? 0) || 0)),
            source,
            provider,
            totalRows: Math.max(
              0,
              Math.trunc(Number(result.total_rows ?? result.imported ?? 0) || 0),
            ),
            shelves,
            shelfItems,
            ...(activeLoans > 0 ? { activeLoans } : {}),
            ...(activeHolds > 0 ? { activeHolds } : {}),
            ...(collections ? { collections } : {}),
            duplicatesMerged,
            skipped,
            invalidRatings,
            uniqueTags,
            taggedBooks,
            skipReasons,
            ...(result.truncated_skips || skipped > skipReasons.length
              ? { truncatedSkips: true }
              : {}),
            invalidRatingRows,
            ...(result.truncated_invalid_ratings ||
            invalidRatings > invalidRatingRows.length
              ? { truncatedInvalidRatings: true }
              : {}),
            duplicateRows,
            ...(result.truncated_duplicates ||
            duplicatesMerged > duplicateRows.length
              ? { truncatedDuplicates: true }
              : {}),
          };
        })()
      : undefined;
    const jobId = normalizeQueuedJobId(result.job_id);
    if (jobId) {
      const job = await waitForJob(jobId, 20);
      if (job.status === "complete") {
        return {
          message: `${importSummary} and refreshed recommendations.`,
          reloadWorkspace: true,
          ...(csvImport ? { csvImport } : {}),
        };
      }
      if (job.status === "failed") {
        return fail(502, {
          message:
            sanitizeJobError(job.error) ||
            `${importSummary}, but recommendation refresh failed.`,
          ...(csvImport ? { csvImport } : {}),
        });
      }
      return {
        message: `${importSummary}. Recommendation refresh is still running (${jobId.slice(0, 8)}).`,
        reloadWorkspace: true,
        job_id: jobId,
        pending: true,
        ...(csvImport ? { csvImport } : {}),
      };
    }
    return {
      message: `${importSummary}.`,
      reloadWorkspace: true,
      ...(csvImport ? { csvImport } : {}),
    };
  } catch (error) {
    return fail(engineStatus(error), { message: message(error) });
  }
}
type OpmlEngineResponse = {
  imported: number;
  imported_paused?: number;
  reactivated?: number;
  duplicates: number;
  skipped: number;
  skip_reasons?: Array<{ url: string; reason: string }>;
  job_id?: string | null;
  candidate_eligibility?: unknown;
};
async function handleOpmlImport(request: Request) {
  let incoming: FormData;
  try {
    incoming = await request.formData();
  } catch (error) {
    if (isPayloadTooLarge(error)) {
      return fail(413, { message: OPML_LIMIT_MESSAGE });
    }
    throw error;
  }
  const file = incoming.get("file");
  if (!(file instanceof File) || file.size === 0) {
    return fail(400, { message: "Choose an OPML or XML subscription file." });
  }
  if (file.size > OPML_MAX_BYTES) {
    return fail(413, { message: OPML_LIMIT_MESSAGE });
  }
  const lifecycle = z
    .enum(["permanent", "one_time"])
    .catch("permanent")
    .parse(incoming.get("lifecycle"));
  const filters = sourceFiltersFromForm(incoming);
  const rawOverride = String(incoming.get("overrideMetadata") ?? "").trim().toLowerCase();
  const overrideMetadata = ["1", "true", "yes", "on"].includes(rawOverride);
  const body = new FormData();
  body.set("file", file, file.name);
  body.set("lifecycle", lifecycle);
  body.set("filters", JSON.stringify(filters));
  if (overrideMetadata) {
    body.set("override_metadata", "true");
  }
  try {
    const result = await engine<OpmlEngineResponse>("/api/sources/opml", {
      method: "POST",
      body,
    });
    const imported = Math.max(0, Number(result.imported ?? 0));
    const importedPaused = Math.max(0, Number(result.imported_paused ?? 0));
    const reactivated = Math.max(0, Number(result.reactivated ?? 0));
    const duplicates = Math.max(0, Number(result.duplicates ?? 0));
    const skipped = Math.max(0, Number(result.skipped ?? 0));
    const candidateEligibility = toCandidateEligibilityDelta(
      result.candidate_eligibility,
    );
    const skipReasons = Array.isArray(result.skip_reasons)
      ? result.skip_reasons.slice(0, 25).map((entry) => ({
          url: String(entry?.url ?? ""),
          reason: String(entry?.reason ?? ""),
        }))
      : [];
    const notes: string[] = [];
    if (importedPaused > 0) {
      notes.push(`${importedPaused} paused`);
    }
    if (duplicates > 0) {
      notes.push(`${duplicates} duplicate${duplicates === 1 ? "" : "s"}`);
    }
    if (skipped > 0) {
      notes.push(`${skipped} skipped`);
    }
    const suffix = notes.length ? ` (${notes.join(", ")})` : "";
    const scanSuffix = result.job_id ? "; background scan queued." : ".";
    const sourceNoun = (count: number) =>
      lifecycle === "one_time"
        ? count === 1
          ? "one-time import"
          : "one-time imports"
        : count === 1
          ? "permanent source"
          : "permanent sources";
    const summary =
      imported > 0 && reactivated > 0
        ? `Added ${imported} ${sourceNoun(imported)} and reactivated ${reactivated} paused ${sourceNoun(reactivated)}${suffix}${scanSuffix}`
        : imported > 0
          ? `Added ${imported} ${sourceNoun(imported)}${suffix}${scanSuffix}`
          : reactivated > 0
            ? `Reactivated ${reactivated} paused ${sourceNoun(reactivated)}${suffix}${scanSuffix}`
            : `No new sources added${suffix}.`;
    return withQueuedJobId(
      {
        message: summary,
        ...(imported > 0 || reactivated > 0 ? { reloadWorkspace: true } : {}),
        ...(candidateEligibility ? { delta: { candidateEligibility } } : {}),
        opmlImport: {
          imported,
          ...(importedPaused > 0 ? { importedPaused } : {}),
          ...(reactivated > 0 ? { reactivated } : {}),
          duplicates,
          skipped,
          skipReasons,
        },
      },
      result.job_id,
    );
  } catch (error) {
    return fail(engineStatus(error), { message: message(error) });
  }
}
const backupNoticeFormatter = new Intl.DateTimeFormat("en", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});

function formatBackupNoticeTimestamp(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.valueOf())) return "just now";
  return `${backupNoticeFormatter.format(parsed)} UTC`;
}

export const actions: Actions = {
  createBackup: async ({ request }) => {
    const data = request ? await request.formData().catch(() => new FormData()) : new FormData();
    const confirmHold =
      formText(data, "confirmRecoveryHold") === "CONFIRM" ||
      formText(data, "confirmClearHold") === "CONFIRM";
    try {
      const result = await engine<{
        backup: { created_at: string };
        status?: Partial<BackupStatus>;
      }>(
        "/api/backups/create",
        {
          method: "POST",
          body: JSON.stringify(
            confirmHold ? { confirm_recovery_hold: true } : {},
          ),
        },
        10 * 60_000,
      );
      return {
        message: `Backup created (${formatBackupNoticeTimestamp(result.backup.created_at)}).`,
        ...(result.status && typeof result.status === "object"
          ? {
              delta: {
                backupStatus: {
                  ...result.status,
                  ...(typeof result.status.recovery_hold === "boolean"
                    ? { recovery_hold: Boolean(result.status.recovery_hold) }
                    : {}),
                  ...("recovery_hold_at" in result.status
                    ? { recovery_hold_at: result.status.recovery_hold_at ?? null }
                    : {}),
                },
              },
            }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  compactStorage: async () => {
    try {
      const result = await engine<{
        reclaimed_bytes?: number;
        after_bytes?: number;
        migrated_auto_vacuum?: boolean;
        auto_vacuum_mode?: "none" | "full" | "incremental";
        status?: Partial<BackupStatus>;
      }>("/api/backups/compact", { method: "POST", body: "{}" }, 10 * 60_000);
      const reclaimed = Math.max(0, Number(result.reclaimed_bytes ?? 0));
      const afterBytes = Math.max(0, Number(result.after_bytes ?? 0));
      const formatSize = (bytes: number) =>
        bytes <= 0
          ? "0 KB"
          : bytes < 1024 * 1024
            ? `${Math.max(1, Math.round(bytes / 1024))} KB`
            : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
      const liveSummary = afterBytes > 0 ? ` Live database: ${formatSize(afterBytes)}.` : "";
      const backupPatch: Partial<BackupStatus> | undefined =
        result.status && typeof result.status === "object"
          ? result.status
          : afterBytes > 0
            ? {
                live_size_bytes: afterBytes,
                reclaimable_bytes: 0,
                ...(result.auto_vacuum_mode
                  ? { auto_vacuum_mode: result.auto_vacuum_mode }
                  : {}),
              }
            : undefined;
      return {
        message:
          reclaimed > 0
            ? `Storage compacted; reclaimed ${formatSize(reclaimed)}.${liveSummary}`
            : result.migrated_auto_vacuum
              ? `Incremental vacuum enabled.${liveSummary}`
              : `Database already compact.${liveSummary}`,
        ...(backupPatch ? { delta: { backupStatus: backupPatch } } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  setStorageRetention: async ({ request }) => {
    const data = await request.formData();
    const raw = data.get("enabled");
    if (raw !== "1" && raw !== "0" && raw !== "true" && raw !== "false")
      return fail(400, { message: "Choose a valid storage retention setting." });
    const enabled = raw === "1" || raw === "true";
    try {
      const result = await engine<{ status?: Partial<BackupStatus> }>(
        "/api/backups/retention",
        {
          method: "POST",
          body: JSON.stringify({ enabled }),
        },
      );
      return {
        message: enabled
          ? "Automatic storage retention enabled."
          : "Automatic storage retention paused.",
        delta: {
          backupStatus:
            result?.status && typeof result.status === "object"
              ? result.status
              : { retention_enabled: enabled },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  setEvidenceRotation: async ({ request }) => {
    const data = await request.formData();
    const raw = data.get("enabled");
    if (raw !== "1" && raw !== "0" && raw !== "true" && raw !== "false")
      return fail(400, { message: "Choose a valid evidence rotation setting." });
    const enabled = raw === "1" || raw === "true";
    try {
      const result = await engine<{ status?: Partial<BackupStatus> }>(
        "/api/backups/evidence-rotation",
        {
          method: "POST",
          body: JSON.stringify({ enabled }),
        },
      );
      return {
        message: enabled
          ? "Replay evidence rotation enabled."
          : "Replay evidence rotation paused.",
        delta: {
          backupStatus:
            result?.status && typeof result.status === "object"
              ? result.status
              : { evidence_rotation_enabled: enabled },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  restoreBackup: async ({ request }) => {
    const data = await request.formData();
    const id = z.string().regex(/^bookward-\d{8}T\d{6}Z-[0-9a-f]{8}$/).safeParse(data.get("backupId"));
    if (!id.success) return fail(400, { message: "Choose a valid backup." });
    if (formText(data, "confirm") !== "RESTORE")
      return fail(400, { message: 'Type RESTORE to confirm replacing the current database.' });
    try {
      const result = await engine<{
        restored_backup?: string;
        safety_backup?: { id?: string } | null;
        status?: Partial<BackupStatus>;
      }>(
        `/api/backups/${encodeURIComponent(id.data)}/restore`,
        {
          method: "POST",
          body: "{}",
        },
        10 * 60_000,
      );
      const recoveredWithoutSafetySnapshot =
        Boolean(result?.restored_backup) &&
        result?.safety_backup?.id === result?.restored_backup;
      return {
        message: recoveredWithoutSafetySnapshot
          ? "Database restored from snapshot and recovery mode cleared."
          : "Database restored. A safety backup of the previous database was created first.",
        reloadWorkspace: true,
        ...(result?.status && typeof result.status === "object"
          ? { delta: { backupStatus: result.status } }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  createApiToken: async ({ request }) => {
    const data = await request.formData();
    const name = z.string().trim().min(1).max(100).safeParse(data.get("name"));
    if (!name.success) return fail(400, { message: "Give the API token a name." });
    const scope = z.enum(["read", "read_write"]).safeParse(
      data.get("scope") ?? DEFAULT_API_TOKEN_SCOPE,
    );
    if (!scope.success) return fail(400, { message: "Choose a valid API token scope." });
    const expiration = z
      .enum(["7d", "30d", "90d", "1y", "custom", "never"])
      .safeParse(data.get("expiration") ?? DEFAULT_API_TOKEN_EXPIRATION);
    if (!expiration.success)
      return fail(400, { message: "Choose a valid API token expiration." });
    const customExpiration =
      expiration.data === "custom"
        ? validateCustomApiTokenDate(formText(data, "expires_at"))
        : null;
    if (customExpiration && !customExpiration.ok)
      return fail(400, { message: customExpiration.message });
    try {
      const result = await engine<{
        id?: number;
        name?: string;
        token_prefix?: string;
        scope?: ApiTokenScope;
        expires_at?: string | null;
        created_at?: string;
        last_used_at?: string | null;
        revoked_at?: string | null;
        token: string;
      }>("/api/settings/api-tokens", {
        method: "POST",
        body: JSON.stringify({
          name: name.data,
          scope: scope.data,
          expiration: expiration.data,
          ...(customExpiration?.ok ? { expires_at: customExpiration.value } : {}),
        }),
      });
      const tokenMetadata =
        typeof result.id === "number"
          ? {
              id: result.id,
              name: typeof result.name === "string" ? result.name : name.data,
              token_prefix:
                typeof result.token_prefix === "string"
                  ? result.token_prefix
                  : result.token.slice(0, 12),
              scope: result.scope ?? scope.data,
              expires_at: result.expires_at ?? null,
              created_at:
                typeof result.created_at === "string"
                  ? result.created_at
                  : new Date().toISOString(),
              last_used_at: result.last_used_at ?? null,
              revoked_at: result.revoked_at ?? null,
            }
          : null;
      return {
        message: "API token created. Copy it now; it will not be shown again.",
        token: result.token,
        ...(tokenMetadata ? { delta: { apiTokenAdded: tokenMetadata } } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  revokeApiToken: async ({ request }) => {
    const id = idSchema.safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid API token." });
    try {
      const result = await engine<{
        revoked?: boolean;
        id?: number;
        tokens?: Overview["settings"]["api_tokens"];
      }>(`/api/settings/api-tokens/${id.data}`, {
        method: "DELETE",
        body: "",
      });
      return {
        message: "API token revoked.",
        delta: {
          apiTokenRevokedId: id.data,
          ...(Array.isArray(result?.tokens)
            ? {
                profile: {
                  api_tokens: result.tokens
                    .filter((token) => !token.revoked_at)
                    .map((token) => ({
                      ...token,
                      scope: token.scope ?? "read_write",
                      expires_at: token.expires_at ?? null,
                    })),
                },
              }
            : {}),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  createFeedToken: async ({ request }) => {
    const data = await request.formData();
    const name = z.string().trim().min(1).max(100).safeParse(data.get("name"));
    if (!name.success) return fail(400, { message: "Give the feed token a name." });
    const expiration = z
      .enum(["7d", "30d", "90d", "1y", "custom", "never"])
      .safeParse(data.get("expiration") ?? "never");
    if (!expiration.success)
      return fail(400, { message: "Choose a valid feed token expiration." });
    const customExpiration =
      expiration.data === "custom"
        ? validateCustomApiTokenDate(formText(data, "expires_at"))
        : null;
    if (customExpiration && !customExpiration.ok)
      return fail(400, { message: customExpiration.message });
    try {
      const result = await engine<{
        id?: number;
        name?: string;
        token_prefix?: string;
        expires_at?: string | null;
        created_at?: string;
        last_used_at?: string | null;
        revoked_at?: string | null;
        token: string;
      }>("/api/settings/feed-tokens", {
        method: "POST",
        body: JSON.stringify({
          name: name.data,
          expiration: expiration.data,
          ...(customExpiration?.ok ? { expires_at: customExpiration.value } : {}),
        }),
      });
      const tokenMetadata =
        typeof result.id === "number"
          ? {
              id: result.id,
              name: typeof result.name === "string" ? result.name : name.data,
              token_prefix:
                typeof result.token_prefix === "string"
                  ? result.token_prefix
                  : result.token.slice(0, 12),
              expires_at: result.expires_at ?? null,
              created_at:
                typeof result.created_at === "string"
                  ? result.created_at
                  : new Date().toISOString(),
              last_used_at: result.last_used_at ?? null,
              revoked_at: result.revoked_at ?? null,
            }
          : null;
      return {
        message: "Feed token created. Copy your feed URLs now; the token will not be shown again.",
        feedToken: result.token,
        ...(tokenMetadata ? { delta: { feedTokenAdded: tokenMetadata } } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  revokeFeedToken: async ({ request }) => {
    const id = idSchema.safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid feed token." });
    try {
      const result = await engine<{
        revoked?: boolean;
        id?: number;
        tokens?: Overview["settings"]["feed_tokens"];
      }>(`/api/settings/feed-tokens/${id.data}`, {
        method: "DELETE",
        body: "",
      });
      return {
        message: "Feed token revoked.",
        delta: {
          feedTokenRevokedId: id.data,
          ...(Array.isArray(result?.tokens)
            ? {
                profile: {
                  feed_tokens: result.tokens
                    .filter((token) => !token.revoked_at)
                    .map((token) => ({
                      ...token,
                      expires_at: token.expires_at ?? null,
                    })),
                },
              }
            : {}),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  decide: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    const runId = z
      .string()
      .trim()
      .max(128)
      .or(z.literal(""))
      .catch("")
      .parse(data.get("run_id"));
    const status = z
      .enum(["saved", "rejected", "maybe_later", "dnf", "recommended"])
      .safeParse(data.get("status"));
    if (!id.success || !status.success)
      return fail(400, { message: "Invalid recommendation." });
    const rawDnfReason = data.get("dnf_reason");
    const trimmedDnfReason =
      typeof rawDnfReason === "string" ? rawDnfReason.trim().toLowerCase() : "";
    let dnfReason: (typeof DNF_REASON_PRESETS)[number] | undefined;
    if (status.data === "dnf" && trimmedDnfReason) {
      const parsedReason = normalizeDnfReason(trimmedDnfReason);
      if (!parsedReason) {
        return fail(400, { message: "Invalid Did not finish reason." });
      }
      dnfReason = parsedReason;
    }
    const rawAffectsTaste = data.get("affects_taste");
    let affectsTaste: boolean | undefined;
    if (
      status.data === "dnf" &&
      typeof rawAffectsTaste === "string" &&
      rawAffectsTaste.trim() !== ""
    ) {
      const parsedAffects = normalizeDnfAffectsTaste(rawAffectsTaste.trim().toLowerCase());
      if (parsedAffects === null) {
        return fail(400, { message: "Invalid taste signal preference." });
      }
      affectsTaste = parsedAffects;
    }
    const rawDnfStoppedAt = data.get("dnf_stopped_at");
    let dnfStoppedAt: string | undefined;
    if (status.data === "dnf" && typeof rawDnfStoppedAt === "string") {
      const cleanedStoppedAt = rawDnfStoppedAt.replace(/\s+/g, " ").trim();
      if (cleanedStoppedAt.length > MAX_DNF_STOPPED_AT_LENGTH) {
        return fail(400, {
          message: `Stopping note must be ${MAX_DNF_STOPPED_AT_LENGTH} characters or fewer.`,
        });
      }
      if (cleanedStoppedAt) {
        dnfStoppedAt = cleanedStoppedAt;
      }
    }
    const rawDeferUntil = data.get("defer_until");
    const trimmedDeferUntil =
      typeof rawDeferUntil === "string" ? rawDeferUntil.trim() : "";
    let deferUntil: string | undefined;
    if (status.data === "maybe_later") {
      const parsedDeferUntil = normalizeDeferUntil(trimmedDeferUntil);
      if (!parsedDeferUntil) {
        return fail(400, { message: "Choose a valid return date." });
      }
      deferUntil = parsedDeferUntil;
    } else if (status.data === "dnf" && trimmedDeferUntil) {
      const effectiveDraftAffectsTaste =
        affectsTaste !== undefined
          ? affectsTaste
          : defaultDnfAffectsTaste(dnfReason ?? null);
      if (effectiveDraftAffectsTaste) {
        return fail(400, {
          message:
            "Retry dates are only supported for neutral situational Did not finish pauses.",
        });
      }
      const parsedDeferUntil = normalizeDeferUntil(trimmedDeferUntil);
      if (!parsedDeferUntil) {
        return fail(400, { message: "Choose a valid return date." });
      }
      deferUntil = parsedDeferUntil;
    }
    const rawDeferReason = data.get("defer_reason");
    const trimmedDeferReason =
      typeof rawDeferReason === "string" ? rawDeferReason.trim().toLowerCase() : "";
    let deferReason: DeferReason | undefined;
    if (
      (status.data === "maybe_later" || status.data === "dnf") &&
      deferUntil &&
      trimmedDeferReason
    ) {
      const parsedDeferReason = normalizeDeferReason(trimmedDeferReason);
      if (!parsedDeferReason) {
        return fail(400, { message: "Invalid deferral reason." });
      }
      deferReason = parsedDeferReason;
    }
    const action = {
      saved: "save",
      rejected: "reject",
      maybe_later: "maybe_later",
      dnf: "dnf",
      recommended: "restore",
    }[status.data];
    try {
      const result = await engine<{
        decision_id?: number;
        status?: string;
        shortlist_position?: unknown;
        positions?: unknown;
        dnf_reason?: unknown;
        affects_taste?: unknown;
        dnf_stopped_at?: unknown;
        defer_until?: unknown;
        defer_reason?: unknown;
        defer_return_status?: unknown;
      }>(
        `/api/recommendations/${id.data}/feedback`, {
        method: "POST",
        body: JSON.stringify({
          action,
          ...(runId ? { run_id: runId } : {}),
          ...(dnfReason !== undefined ? { dnf_reason: dnfReason } : {}),
          ...(affectsTaste !== undefined ? { affects_taste: affectsTaste } : {}),
          ...(dnfStoppedAt !== undefined ? { dnf_stopped_at: dnfStoppedAt } : {}),
          ...(deferUntil !== undefined ? { defer_until: deferUntil } : {}),
          ...(deferReason !== undefined ? { defer_reason: deferReason } : {}),
          ...(deferUntil !== undefined && data.get("timezone")
            ? { timezone: String(data.get("timezone")) }
            : {}),
        }),
      });
      const effectiveStatus =
        typeof result?.status === "string" && result.status
          ? result.status
          : status.data;
      const shortlistPosition = parseShortlistPosition(
        result?.shortlist_position,
      );
      const shortlistPositions = parseShortlistPositions(result?.positions);
      const hasDnfReasonResult =
        result !== null &&
        typeof result === "object" &&
        "dnf_reason" in result;
      const hasAffectsTasteResult =
        result !== null &&
        typeof result === "object" &&
        "affects_taste" in result;
      const hasDnfStoppedAtResult =
        result !== null &&
        typeof result === "object" &&
        "dnf_stopped_at" in result;
      const hasDeferUntilResult =
        result !== null &&
        typeof result === "object" &&
        "defer_until" in result;
      const hasDeferReasonResult =
        result !== null &&
        typeof result === "object" &&
        "defer_reason" in result;
      const hasDeferReturnResult =
        result !== null &&
        typeof result === "object" &&
        "defer_return_status" in result;
      const effectiveDnfReason = hasDnfReasonResult
        ? normalizeDnfReason(result.dnf_reason)
        : undefined;
      const effectiveAffectsTaste = hasAffectsTasteResult
        ? normalizeDnfAffectsTaste(result.affects_taste)
        : undefined;
      const effectiveDnfStoppedAt = hasDnfStoppedAtResult
        ? normalizeDnfStoppedAt(result.dnf_stopped_at)
        : undefined;
      const effectiveDeferUntil = hasDeferUntilResult
        ? normalizeDeferUntil(result.defer_until)
        : undefined;
      const effectiveDeferReason = hasDeferReasonResult
        ? normalizeDeferReason(result.defer_reason)
        : undefined;
      const effectiveDeferReturn = hasDeferReturnResult
        ? normalizeDeferReturnStatus(result.defer_return_status)
        : undefined;
      const movedToDormantNew =
        status.data === "recommended" && effectiveStatus === "new";
      const wokeToShortlist =
        status.data === "recommended" &&
        (effectiveStatus === "saved" || effectiveStatus === "imported");
      const snoozedLabel = formatDeferUntilLabel(effectiveDeferUntil ?? deferUntil);
      const messages = {
        saved: "Saved to your shortlist.",
        rejected: "Passed on this recommendation.",
        maybe_later: `Snoozed until ${snoozedLabel}.`,
        dnf: snoozedLabel
          ? `Paused until ${snoozedLabel}.`
          : "Marked as Did not finish.",
        recommended: movedToDormantNew
          ? "Removed from your shortlist."
          : wokeToShortlist
            ? "Returned to your shortlist."
            : "Returned to Discover.",
      };
      return {
        message: messages[status.data],
        ...(movedToDormantNew ? { status: "new" as const } : {}),
        ...(result.decision_id
          ? {
              undo_id: result.decision_id,
              id: id.data,
              undo_label: movedToDormantNew
                ? "removing this book from your shortlist"
                : wokeToShortlist
                  ? "waking this book back to your shortlist"
                  : {
                      saved: "shortlisting this book",
                      rejected: "passing on this book",
                      maybe_later: "snoozing this book",
                      dnf: "marking this book as did not finish",
                      recommended: "restoring this book",
                    }[status.data],
            }
          : {}),
        delta: {
          books: [
            {
              id: id.data,
              status: effectiveStatus,
              ...(shortlistPosition !== undefined
                ? { shortlist_position: shortlistPosition }
                : {}),
              ...(hasDnfReasonResult ? { dnf_reason: effectiveDnfReason ?? null } : {}),
              ...(hasAffectsTasteResult
                ? { affects_taste: effectiveAffectsTaste ?? null }
                : {}),
              ...(hasDnfStoppedAtResult
                ? { dnf_stopped_at: effectiveDnfStoppedAt ?? null }
                : {}),
              ...(hasDeferUntilResult ? { defer_until: effectiveDeferUntil ?? null } : {}),
              ...(hasDeferReasonResult ? { defer_reason: effectiveDeferReason ?? null } : {}),
              ...(hasDeferReturnResult
                ? { defer_return_status: effectiveDeferReturn ?? null }
                : {}),
            },
          ],
          ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  undoDecision: async ({ request }) => {
    const data = await request.formData();
    const rawIds = data.getAll("id");
    const rawDecisionIds = data.getAll("decision_id");
    if (!rawIds.length || rawIds.length !== rawDecisionIds.length)
      return fail(400, { message: "This decision can no longer be undone." });
    const seen = new Set<string>();
    const decisions: Array<{ id: number; decision_id: number }> = [];
    for (let index = 0; index < rawIds.length; index += 1) {
      const id = idSchema.safeParse(rawIds[index]);
      const decisionId = idSchema.safeParse(rawDecisionIds[index]);
      if (!id.success || !decisionId.success)
        return fail(400, { message: "This decision can no longer be undone." });
      const key = `${id.data}:${decisionId.data}`;
      if (seen.has(key)) continue;
      seen.add(key);
      decisions.push({ id: id.data, decision_id: decisionId.data });
    }
    try {
      if (decisions.length === 1) {
        const result = await engine<{
          id?: unknown;
          status?: unknown;
          shortlist_position?: unknown;
          positions?: unknown;
          dnf_reason?: unknown;
          affects_taste?: unknown;
          dnf_stopped_at?: unknown;
          defer_until?: unknown;
          defer_reason?: unknown;
          defer_return_status?: unknown;
        }>(
          `/api/recommendations/${decisions[0].id}/undo`,
          {
            method: "POST",
            body: JSON.stringify({ decision_id: decisions[0].decision_id }),
          },
        );
        const restoredId = Number(result?.id);
        const resolvedId =
          Number.isInteger(restoredId) && restoredId > 0
            ? restoredId
            : decisions[0].id;
        const effectiveStatus =
          typeof result?.status === "string" && result.status.trim()
            ? result.status.trim()
            : "recommended";
        const shortlistPosition = parseShortlistPosition(
          result?.shortlist_position,
        );
        const shortlistPositions = parseShortlistPositions(result?.positions);
        const hasUndoDnfReason =
          result !== null && typeof result === "object" && "dnf_reason" in result;
        const hasUndoAffectsTaste =
          result !== null && typeof result === "object" && "affects_taste" in result;
        const hasUndoDnfStoppedAt =
          result !== null && typeof result === "object" && "dnf_stopped_at" in result;
        const hasUndoDeferUntil =
          result !== null && typeof result === "object" && "defer_until" in result;
        const hasUndoDeferReason =
          result !== null && typeof result === "object" && "defer_reason" in result;
        const hasUndoDeferReturn =
          result !== null && typeof result === "object" && "defer_return_status" in result;
        return {
          message: "Decision undone.",
          delta: {
            books: [
              {
                id: resolvedId,
                status: effectiveStatus,
                ...(shortlistPosition !== undefined
                  ? { shortlist_position: shortlistPosition }
                  : {}),
                ...(hasUndoDnfReason
                  ? { dnf_reason: normalizeDnfReason(result.dnf_reason) }
                  : {}),
                ...(hasUndoAffectsTaste
                  ? { affects_taste: normalizeDnfAffectsTaste(result.affects_taste) }
                  : {}),
                ...(hasUndoDnfStoppedAt
                  ? { dnf_stopped_at: normalizeDnfStoppedAt(result.dnf_stopped_at) }
                  : {}),
                ...(hasUndoDeferUntil
                  ? { defer_until: normalizeDeferUntil(result.defer_until) }
                  : {}),
                ...(hasUndoDeferReason
                  ? { defer_reason: normalizeDeferReason(result.defer_reason) }
                  : {}),
                ...(hasUndoDeferReturn
                  ? { defer_return_status: normalizeDeferReturnStatus(result.defer_return_status) }
                  : {}),
              },
            ],
            ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
          },
          ...(effectiveStatus !== "recommended"
            ? { undone_items: [{ id: resolvedId, status: effectiveStatus }] }
            : {}),
        };
      }
      const result = await engine<{
        items?: Array<{
          id?: unknown;
          status?: unknown;
          shortlist_position?: unknown;
        }>;
        positions?: unknown;
      }>("/api/recommendations/bulk-undo", {
        method: "POST",
        body: JSON.stringify({ decisions }),
      });
      const parsedEntries = Array.isArray(result?.items)
        ? result.items
            .map((item) => {
              const id = Number(item?.id);
              const status =
                typeof item?.status === "string" ? item.status.trim() : "";
              const shortlistPosition = parseShortlistPosition(
                item?.shortlist_position,
              );
              return { id, status, shortlistPosition };
            })
            .filter(
              (item) => Number.isInteger(item.id) && item.id > 0 && item.status,
            )
        : [];
      const parsedItems = parsedEntries.map(({ id, status }) => ({
        id,
        status,
      }));
      const books =
        parsedEntries.length > 0
          ? parsedEntries.map(({ id, status, shortlistPosition }) => ({
              id,
              status,
              ...(shortlistPosition !== undefined
                ? { shortlist_position: shortlistPosition }
                : {}),
            }))
          : decisions.map((item) => ({ id: item.id, status: "recommended" }));
      const shortlistPositions = parseShortlistPositions(result?.positions);
      return {
        message: "Decisions undone.",
        delta: {
          books,
          ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
        },
        ...(parsedItems.some((item) => item.status !== "recommended")
          ? { undone_items: parsedItems }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  muteAuthor: async ({ request }) => {
    const data = await request.formData();
    const author = z
      .string()
      .trim()
      .min(1, "Author name is required.")
      .max(256, "Author name is too long.")
      .safeParse(data.get("author"));
    if (!author.success) {
      return fail(400, { message: "Author name is required." });
    }
    const rawMode = data.get("mode");
    const mode = rawMode !== null ? normalizeMuteRuleMode(rawMode) : undefined;
    const hasLabelText = data.has("label_text");
    const labelText = hasLabelText
      ? normalizeMuteRuleLabelText(data.get("label_text"))
      : undefined;
    const isUpdateIntent = String(data.get("intent") ?? "").trim() === "update";
    try {
      const result = await engine<{
        muted?: MutedAuthor;
        added?: boolean;
        muted_authors?: MutedAuthor[];
        followed_authors?: FollowedAuthor[];
      }>("/api/settings/muted-authors", {
        method: "POST",
        body: JSON.stringify({
          author: author.data,
          ...(mode !== undefined ? { mode } : {}),
          ...(hasLabelText ? { label_text: labelText } : {}),
        }),
      });
      const mutedAuthors = Array.isArray(result?.muted_authors)
        ? result.muted_authors
        : [];
      const followedAuthors = Array.isArray(result?.followed_authors)
        ? result.followed_authors
        : undefined;
      const muted = result?.muted ?? {
        key: author.data.toLowerCase(),
        name: author.data,
        ...(mode === "label" ? { mode: "label" as const } : {}),
        ...(labelText ? { label_text: labelText } : {}),
      };
      const effectiveMode = normalizeMuteRuleMode(muted.mode);
      const badgePreview = muted.label_text ? ` (“${muted.label_text}”)` : "";
      const responseMessage =
        effectiveMode === "label"
          ? `Labeled ${muted.name}${badgePreview}. Matching books stay visible with this badge.`
          : `Muted ${muted.name}. Hidden from Discover and weekly digests.`;
      return {
        message: responseMessage,
        ...(!isUpdateIntent
          ? {
              undo_muted_author: muted,
              undo_label:
                effectiveMode === "label"
                  ? `labeling ${muted.name}`
                  : `muting ${muted.name}`,
            }
          : {}),
        delta: {
          profile: {
            muted_authors: mutedAuthors,
            ...(followedAuthors !== undefined
              ? { followed_authors: followedAuthors }
              : {}),
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  unmuteAuthor: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Muted author key is required.")
      .max(256, "Muted author key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Muted author key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        unmuted?: MutedAuthor | null;
        muted_authors?: MutedAuthor[];
      }>("/api/settings/muted-authors/unmute", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      const mutedAuthors = Array.isArray(result?.muted_authors)
        ? result.muted_authors
        : [];
      const unmutedName = result?.unmuted?.name?.trim() || fallbackName;
      return {
        message: unmutedName
          ? `Unmuted ${unmutedName}.`
          : "Author unmuted.",
        reloadWorkspace: true,
        delta: {
          profile: {
            muted_authors: mutedAuthors,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  followAuthor: async ({ request }) => {
    const data = await request.formData();
    const author = z
      .string()
      .trim()
      .min(1, "Author name is required.")
      .max(256, "Author name is too long.")
      .safeParse(data.get("author"));
    if (!author.success) {
      return fail(400, { message: "Author name is required." });
    }
    try {
      const result = await engine<{
        followed?: FollowedAuthor;
        added?: boolean;
        followed_authors?: FollowedAuthor[];
        muted_authors?: MutedAuthor[];
      }>("/api/settings/followed-authors", {
        method: "POST",
        body: JSON.stringify({ author: author.data }),
      });
      const followedAuthors = Array.isArray(result?.followed_authors)
        ? result.followed_authors
        : [];
      const mutedAuthors = Array.isArray(result?.muted_authors)
        ? result.muted_authors
        : undefined;
      const followed = result?.followed ?? {
        key: author.data.toLowerCase(),
        name: author.data,
      };
      return {
        message: `Following ${followed.name}.`,
        undo_followed_author: {
          ...followed,
          action: "follow" as const,
        },
        undo_label: `following ${followed.name}`,
        delta: {
          profile: {
            followed_authors: followedAuthors,
            ...(mutedAuthors !== undefined
              ? { muted_authors: mutedAuthors }
              : {}),
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  unfollowAuthor: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Followed author key is required.")
      .max(256, "Followed author key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Followed author key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        unfollowed?: FollowedAuthor | null;
        followed_authors?: FollowedAuthor[];
      }>("/api/settings/followed-authors/unfollow", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      const followedAuthors = Array.isArray(result?.followed_authors)
        ? result.followed_authors
        : [];
      if (result?.removed === false || !result?.unfollowed) {
        const targetName = fallbackName || key.data;
        return {
          message: targetName
            ? `${targetName} was not followed.`
            : "Author was not followed.",
          delta: {
            profile: {
              followed_authors: followedAuthors,
            },
          },
        };
      }
      const unfollowed = result.unfollowed;
      const unfollowedName = unfollowed.name?.trim() || fallbackName;
      return {
        message: unfollowedName
          ? `Unfollowed ${unfollowedName}.`
          : "Author unfollowed.",
        undo_followed_author: {
          key: unfollowed.key,
          name: unfollowed.name,
          action: "unfollow" as const,
        },
        undo_label: `unfollowing ${unfollowed.name}`,
        delta: {
          profile: {
            followed_authors: followedAuthors,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  muteSeries: async ({ request }) => {
    const data = await request.formData();
    const series = z
      .string()
      .trim()
      .min(1, "Series name is required.")
      .max(256, "Series name is too long.")
      .safeParse(data.get("series"));
    const author = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("author"));
    if (!series.success) {
      return fail(400, { message: "Series name is required." });
    }
    const rawMode = data.get("mode");
    const mode = rawMode !== null ? normalizeMuteRuleMode(rawMode) : undefined;
    const hasLabelText = data.has("label_text");
    const labelText = hasLabelText
      ? normalizeMuteRuleLabelText(data.get("label_text"))
      : undefined;
    const isUpdateIntent = String(data.get("intent") ?? "").trim() === "update";
    try {
      const result = await engine<{
        muted?: MutedSeries;
        added?: boolean;
        muted_series?: MutedSeries[];
      }>("/api/settings/muted-series", {
        method: "POST",
        body: JSON.stringify({
          series: series.data,
          ...(author ? { author } : {}),
          ...(mode !== undefined ? { mode } : {}),
          ...(hasLabelText ? { label_text: labelText } : {}),
        }),
      });
      const mutedSeries = Array.isArray(result?.muted_series)
        ? result.muted_series
        : [];
      const muted = result?.muted ?? {
        key: canonicalSeriesKey(series.data) || series.data.toLowerCase(),
        name: series.data,
        ...(mode === "label" ? { mode: "label" as const } : {}),
        ...(labelText ? { label_text: labelText } : {}),
      };
      const effectiveMode = normalizeMuteRuleMode(muted.mode);
      const badgePreview = muted.label_text ? ` (“${muted.label_text}”)` : "";
      const responseMessage =
        effectiveMode === "label"
          ? `Labeled ${muted.name}${badgePreview}. Matching books stay visible with this badge.`
          : `Muted ${muted.name}. Hidden from Started series, Discover, and digests.`;
      return {
        message: responseMessage,
        ...(!isUpdateIntent
          ? {
              undo_muted_series: muted,
              undo_label:
                effectiveMode === "label"
                  ? `labeling ${muted.name}`
                  : `muting ${muted.name}`,
            }
          : {}),
        delta: {
          profile: {
            muted_series: mutedSeries,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  unmuteSeries: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Muted series key is required.")
      .max(256, "Muted series key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Muted series key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        unmuted?: MutedSeries | null;
        muted_series?: MutedSeries[];
      }>("/api/settings/muted-series/unmute", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      const mutedSeries = Array.isArray(result?.muted_series)
        ? result.muted_series
        : [];
      const unmutedName = result?.unmuted?.name?.trim() || fallbackName;
      return {
        message: unmutedName
          ? `Unmuted ${unmutedName}.`
          : "Series unmuted.",
        reloadWorkspace: true,
        delta: {
          profile: {
            muted_series: mutedSeries,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  holdSeries: async ({ request }) => {
    const data = await request.formData();
    const series = z
      .string()
      .trim()
      .min(1, "Series name is required.")
      .max(256, "Series name is too long.")
      .safeParse(data.get("series"));
    const author = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("author"));
    if (!series.success) {
      return fail(400, { message: "Series name is required." });
    }
    try {
      const result = await engine<{
        held?: MutedSeries;
        added?: boolean;
        held_series?: MutedSeries[];
      }>("/api/settings/held-series", {
        method: "POST",
        body: JSON.stringify({
          series: series.data,
          ...(author ? { author } : {}),
        }),
      });
      const heldName = result?.held?.name?.trim() || series.data;
      return {
        message: `Waiting until ${heldName} is complete. Shortlisted books in this series moved to Waiting.`,
        reloadWorkspace: true,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  releaseSeriesHold: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Series key is required.")
      .max(256, "Series key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Series key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        released?: MutedSeries | null;
        held_series?: MutedSeries[];
      }>("/api/settings/held-series/release", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      if (result?.removed === false) {
        return fail(404, {
          message: `No hold on ${fallbackName || "that series"} was found, so nothing was released. Refresh and try again.`,
        });
      }
      const releasedName = result?.released?.name?.trim() || fallbackName;
      return {
        message: releasedName
          ? `Released hold on ${releasedName}. Books returned to your shortlist.`
          : "Series hold released.",
        reloadWorkspace: true,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  muteGenre: async ({ request }) => {
    const data = await request.formData();
    const genre = z
      .string()
      .trim()
      .min(1, "Genre name is required.")
      .max(256, "Genre name is too long.")
      .safeParse(data.get("genre"));
    if (!genre.success) {
      return fail(400, { message: "Genre name is required." });
    }
    const rawMode = data.get("mode");
    const mode = rawMode !== null ? normalizeMuteRuleMode(rawMode) : undefined;
    const hasLabelText = data.has("label_text");
    const labelText = hasLabelText
      ? normalizeMuteRuleLabelText(data.get("label_text"))
      : undefined;
    const isUpdateIntent = String(data.get("intent") ?? "").trim() === "update";
    try {
      const result = await engine<{
        muted?: MutedGenre;
        added?: boolean;
        muted_genres?: MutedGenre[];
      }>("/api/settings/muted-genres", {
        method: "POST",
        body: JSON.stringify({
          genre: genre.data,
          ...(mode !== undefined ? { mode } : {}),
          ...(hasLabelText ? { label_text: labelText } : {}),
        }),
      });
      const mutedGenres = Array.isArray(result?.muted_genres)
        ? result.muted_genres
        : [];
      const muted = result?.muted ?? {
        key: canonicalGenreKey(genre.data) || genre.data.toLowerCase(),
        name: genre.data,
        ...(mode === "label" ? { mode: "label" as const } : {}),
        ...(labelText ? { label_text: labelText } : {}),
      };
      const effectiveMode = normalizeMuteRuleMode(muted.mode);
      const badgePreview = muted.label_text ? ` (“${muted.label_text}”)` : "";
      const responseMessage =
        effectiveMode === "label"
          ? `Labeled ${muted.name}${badgePreview}. Matching books stay visible with this badge.`
          : `Muted ${muted.name}. Hidden from Discover and weekly digests.`;
      return {
        message: responseMessage,
        ...(!isUpdateIntent
          ? {
              undo_muted_genre: muted,
              undo_label:
                effectiveMode === "label"
                  ? `labeling ${muted.name}`
                  : `muting ${muted.name}`,
            }
          : {}),
        delta: {
          profile: {
            muted_genres: mutedGenres,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  unmuteGenre: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Muted genre key is required.")
      .max(256, "Muted genre key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Muted genre key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        unmuted?: MutedGenre | null;
        muted_genres?: MutedGenre[];
      }>("/api/settings/muted-genres/unmute", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      const mutedGenres = Array.isArray(result?.muted_genres)
        ? result.muted_genres
        : [];
      const unmutedName = result?.unmuted?.name?.trim() || fallbackName;
      return {
        message: unmutedName
          ? `Unmuted ${unmutedName}.`
          : "Genre unmuted.",
        reloadWorkspace: true,
        delta: {
          profile: {
            muted_genres: mutedGenres,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  addContentWarning: async ({ request }) => {
    const data = await request.formData();
    const term = z
      .string()
      .trim()
      .min(1, "Content warning term is required.")
      .max(256, "Content warning term is too long.")
      .safeParse(data.get("term"));
    if (!term.success) {
      return fail(400, { message: "Content warning term is required." });
    }
    try {
      const result = await engine<{
        term?: ContentWarningTerm;
        added?: boolean;
        content_warning_terms?: ContentWarningTerm[];
        content_warning_mode?: ContentWarningMode;
      }>("/api/settings/content-warnings", {
        method: "POST",
        body: JSON.stringify({ term: term.data }),
      });
      const terms = Array.isArray(result?.content_warning_terms)
        ? result.content_warning_terms
        : [];
      const mode = normalizeContentWarningMode(result?.content_warning_mode);
      const entry = result?.term ?? {
        key: canonicalContentWarningKey(term.data) || term.data.toLowerCase(),
        name: term.data,
      };
      return {
        message:
          mode === "hide"
            ? `Added "${entry.name}". Matching Discover books and digests will be hidden.`
            : `Added "${entry.name}". Matching books will show a collapsed content note.`,
        reloadWorkspace: true,
        delta: {
          profile: {
            content_warning_terms: terms,
            content_warning_mode: mode,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  removeContentWarning: async ({ request }) => {
    const data = await request.formData();
    const key = z
      .string()
      .trim()
      .min(1, "Content warning key is required.")
      .max(256, "Content warning key is too long.")
      .safeParse(data.get("key"));
    const fallbackName = z
      .string()
      .trim()
      .max(256)
      .catch("")
      .parse(data.get("name"));
    if (!key.success) {
      return fail(400, { message: "Content warning key is required." });
    }
    try {
      const result = await engine<{
        removed?: boolean;
        removed_term?: ContentWarningTerm | null;
        content_warning_terms?: ContentWarningTerm[];
        content_warning_mode?: ContentWarningMode;
      }>("/api/settings/content-warnings/remove", {
        method: "POST",
        body: JSON.stringify({ key: key.data }),
      });
      const terms = Array.isArray(result?.content_warning_terms)
        ? result.content_warning_terms
        : [];
      const mode = normalizeContentWarningMode(result?.content_warning_mode);
      const removedName = result?.removed_term?.name?.trim() || fallbackName;
      return {
        message: removedName
          ? `Removed "${removedName}" from content warnings.`
          : "Content warning removed.",
        reloadWorkspace: true,
        delta: {
          profile: {
            content_warning_terms: terms,
            content_warning_mode: mode,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  setContentWarningMode: async ({ request }) => {
    const data = await request.formData();
    const modeParsed = z
      .enum(["flag", "hide"])
      .safeParse(String(data.get("mode") ?? "").trim().toLowerCase());
    if (!modeParsed.success) {
      return fail(400, { message: "Choose flag or hide mode." });
    }
    try {
      const result = await engine<{
        mode?: ContentWarningMode;
        content_warning_mode?: ContentWarningMode;
      }>("/api/settings/content-warnings/mode", {
        method: "PUT",
        body: JSON.stringify({ mode: modeParsed.data }),
      });
      const mode = normalizeContentWarningMode(
        result?.content_warning_mode ?? result?.mode ?? modeParsed.data,
      );
      return {
        message:
          mode === "hide"
            ? "Content warnings set to hide matching Discover books and digests."
            : "Content warnings set to flag matching books with a collapsed badge.",
        reloadWorkspace: true,
        delta: {
          profile: {
            content_warning_mode: mode,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  setSnoozeLength: async ({ request }) => {
    const data = await request.formData();
    const months = SNOOZE_MONTHS_CHOICES.find(
      (choice) => String(choice) === data.get("months"),
    );
    if (!months) return fail(400, { message: "Choose how long Snooze lasts." });
    try {
      await engine("/api/settings/snooze", {
        method: "PUT",
        body: JSON.stringify({ months }),
      });
      return {
        message: `Snooze now lasts ${snoozeLengthLabel(months)}.`,
        delta: { profile: { snooze_months: months } },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  markRead: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    const runId = z
      .string()
      .trim()
      .max(128)
      .or(z.literal(""))
      .catch("")
      .parse(data.get("run_id"));
    const rawRatingEntry = data.get("rating");
    const rawRating =
      typeof rawRatingEntry === "string" ? rawRatingEntry.trim() : "";
    const parsedRating =
      rawRatingEntry instanceof File
        ? ({ ok: false, message: RATING_VALIDATION_MESSAGE } as const)
        : rawRating
          ? parseStarRating(rawRating)
          : ({ ok: true, value: null } as const);
    const rating =
      parsedRating.ok && parsedRating.value !== null
        ? parsedRating.value
        : undefined;
    const historical = ["1", "true", "on"].includes(
      formText(data, "historical").toLowerCase(),
    );
    const callerTimezone = normalizeIanaTimeZone(formText(data, "timezone"));
    const parsedReadAt = parseReadAtDateInput(
      formText(data, "read_at"),
      callerTimezone,
    );
    const parsedReview = parseReadReviewFormValue(data.get("review"));
    const parsedReviewDimensions = parseReviewDimensionsFormValue(
      data.get("review_dimensions"),
    );
    if (
      !id.success ||
      !parsedRating.ok ||
      (rating !== undefined && !isQuarterStarRating(rating))
    ) {
      return fail(400, {
        message:
          "Choose a valid book and an optional rating in 0.25-star increments from 0.25 to 5.",
      });
    }
    if (!parsedReadAt.ok) {
      return fail(400, {
        message: parsedReadAt.message,
        fieldErrors: { read_at: parsedReadAt.message },
      });
    }
    if (!parsedReview.ok) {
      return fail(400, {
        message: parsedReview.message,
        fieldErrors: { review: parsedReview.message },
      });
    }
    if (!parsedReviewDimensions.ok) {
      return fail(400, {
        message: parsedReviewDimensions.message,
        fieldErrors: { review_dimensions: parsedReviewDimensions.message },
      });
    }
    try {
      const result = await engine<{
        id?: number;
        read_id?: number;
        title?: string;
        author?: string;
        additional_authors?: string;
        isbn?: string;
        rating?: number | null;
        read_at?: string | null;
        source?: string;
        created_at?: string;
        review?: string;
        review_dimensions?: ReviewDimensions;
        tags?: string[];
        country?: string | null;
        content_warnings?: string | null;
        already_present?: boolean;
        transitioned_shortlist_ids?: number[];
        positions?: unknown;
        promoted_prompt_count?: number;
        job_id?: string | number | null;
        read_work_identities_job_id?: string | number | null;
        read_metadata_job_id?: string | number | null;
      }>(`/api/recommendations/${id.data}/read`, {
        method: "POST",
        body: JSON.stringify({
          ...(rating === undefined ? {} : { rating }),
          ...(historical ? { historical: true } : {}),
          ...(parsedReadAt.value === undefined ? {} : { read_at: parsedReadAt.value }),
          ...(callerTimezone ? { timezone: callerTimezone } : {}),
          ...(parsedReview.value === undefined ? {} : { review: parsedReview.value }),
          ...(parsedReviewDimensions.value === undefined
            ? {}
            : { review_dimensions: parsedReviewDimensions.value }),
          ...(runId ? { run_id: runId } : {}),
        }),
      });
      const siblingIds = Array.isArray(result?.transitioned_shortlist_ids)
        ? [
            ...new Set(
              result.transitioned_shortlist_ids.filter(
                (cid): cid is number =>
                  typeof cid === "number" &&
                  Number.isInteger(cid) &&
                  cid > 0 &&
                  cid !== id.data,
              ),
            ),
          ]
        : [];
      const shortlistPositions = parseShortlistPositions(result?.positions);
      const primaryJobId = normalizeQueuedJobId(result?.job_id);
      const allJobIds = collectQueuedJobIds(
        result?.job_id,
        result?.read_work_identities_job_id,
        result?.read_metadata_job_id,
      );
      const promotedPromptCount =
        typeof result?.promoted_prompt_count === "number" &&
        result.promoted_prompt_count > 0
          ? result.promoted_prompt_count
          : 0;
      const refreshedChallenges =
        promotedPromptCount > 0
          ? await engine<{ challenges?: unknown; shortlist_books?: unknown }>(
              "/api/challenges",
            ).catch(() => null)
          : null;
      const delta = {
        books: [
          { id: id.data, status: "read" },
          ...siblingIds.map((cid) => ({ id: cid, status: "read" })),
        ],
        ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
        ...(refreshedChallenges
          ? {
              readingChallenges: normalizeReadingChallenges(
                refreshedChallenges.challenges ?? [],
              ),
              challengeShortlistBooks: normalizeChallengeShortlistOptions(
                refreshedChallenges.shortlist_books ?? [],
              ),
            }
          : {}),
        ...(typeof result?.read_id === "number"
          ? {
              read: {
                id: result.read_id,
                candidate_id: id.data,
                title: typeof result.title === "string" ? result.title : "",
                author: typeof result.author === "string" ? result.author : "",
                ...(typeof result.additional_authors === "string"
                  ? { additional_authors: result.additional_authors }
                  : {}),
                ...(typeof result.isbn === "string" ? { isbn: result.isbn } : {}),
                rating: result.rating ?? rating ?? null,
                read_at:
                  result.read_at !== undefined
                    ? result.read_at
                    : (parsedReadAt.value ?? null),
                ...(typeof result.source === "string"
                  ? { source: result.source }
                  : {}),
                ...(typeof result.created_at === "string"
                  ? { created_at: result.created_at }
                  : {}),
                ...(typeof result.review === "string"
                  ? { review: result.review }
                  : parsedReview.value !== undefined
                    ? { review: parsedReview.value }
                    : {}),
                ...(result.review_dimensions !== undefined
                  ? {
                      review_dimensions: normalizeReviewDimensions(
                        result.review_dimensions,
                      ),
                    }
                  : parsedReviewDimensions.value !== undefined
                    ? {
                        review_dimensions: normalizeReviewDimensions(
                          parsedReviewDimensions.value,
                        ),
                      }
                    : {}),
                ...(Array.isArray(result.tags)
                  ? { tags: normalizePersonalTags(result.tags) }
                  : {}),
                ...(result.country !== undefined
                  ? { country: normalizeCountry(result.country) }
                  : {}),
                ...(result.content_warnings !== undefined
                  ? { content_warnings: result.content_warnings }
                  : {}),
                already_present: Boolean(result.already_present),
              },
            }
          : {}),
      };
      const baseMessageText = historical
        ? rating === undefined
          ? "Added past read to your reading history."
          : `Added past read to your reading history with a ${rating}-star rating.`
        : rating === undefined
          ? "Marked Read and added to your history."
          : `Marked Read and added to your history with a ${rating}-star rating.`;
      const messageText =
        promotedPromptCount > 0
          ? `${baseMessageText} Completed ${promotedPromptCount} linked challenge ${promotedPromptCount === 1 ? "prompt" : "prompts"}.`
          : baseMessageText;
      return {
        message: messageText,
        delta,
        ...(primaryJobId ? { job_id: primaryJobId } : {}),
        ...(allJobIds.length > (primaryJobId ? 1 : 0) ? { job_ids: allJobIds } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  source: async ({ request }) => {
    const data = await request.formData();
    const rawLabel = String(data.get("label") ?? "");
    const url = urlSchema.safeParse(data.get("url"));
    const label = z.preprocess(
      (value) =>
        value === null || (typeof value === "string" && !value.trim())
          ? undefined
          : value,
      z.string().trim().min(2).max(100).optional(),
    ).safeParse(data.get("label"));
    const lifecycle = z
      .enum(["permanent", "one_time"])
      .catch("permanent")
      .parse(data.get("lifecycle"));
    const filters = sourceFiltersFromForm(data);
    const confirmZeroMatch = ["1", "true"].includes(formText(data, "confirmZeroMatch").toLowerCase());
    if (!url.success || !label.success)
      return fail(400, { message: "Add a valid name and public URL." });
    try {
      const preview = await engine<{
        count: number;
        raw_count?: number;
        untagged_count?: number;
        url?: string;
        title?: string;
      }>("/api/sources/preview", {
        method: "POST",
        body: JSON.stringify({
          url: url.data,
          filters,
          ...(lifecycle === "one_time" ? { lifecycle } : {}),
        }),
      });
      const untaggedCount =
        typeof preview.untagged_count === "number" ? preview.untagged_count : 0;
      const rawCount =
        typeof preview.raw_count === "number"
          ? preview.raw_count
          : preview.count + untaggedCount;
      const previewTitle =
        typeof preview.title === "string"
          ? preview.title
              .replace(/[\u0000-\u001f\u007f-\u009f]/g, " ")
              .replace(/\s+/g, " ")
              .trim()
              .slice(0, 100)
          : "";
      const name =
        label.data ??
        (previewTitle.length >= 2
          ? previewTitle
          : new URL(url.data).hostname.replace(/^www\./i, "").replace(/\.$/, ""));
      const hasDeferredUntagged =
        filters.include_genres.length > 0 && untaggedCount > 0 && rawCount > 0;
      const hasFilters = Boolean(filters.include_genres.length || filters.exclude_genres.length);
      const zeroMatch = preview.count === 0 && !hasDeferredUntagged;
      const canConfirmZeroMatch = hasFilters && rawCount > 0;
      if (zeroMatch && !canConfirmZeroMatch)
        return fail(400, {
          message: hasFilters && typeof preview.raw_count !== "number"
            ? "No books matched these filters."
            : "No recognizable books were found at that URL.",
        });
      if (zeroMatch && !confirmZeroMatch)
        return fail(400, {
          message: `0 of ${rawCount} book${rawCount === 1 ? "" : "s"} in this feed matched these filters. Confirm to save anyway.`,
          sourceZeroMatchConfirm: {
            label: rawLabel,
            url: url.data,
            lifecycle,
            includeGenres: formText(data, "includeGenres"),
            excludeGenres: formText(data, "excludeGenres"),
            rawCount,
          },
        });
      const resolvedUrl =
        typeof preview.url === "string" && preview.url.trim()
          ? preview.url.trim()
          : url.data;
      const created = await engine<{
        id?: number;
        reactivated?: boolean;
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
        candidate_eligibility?: unknown;
      }>("/api/sources", {
        method: "POST",
        body: JSON.stringify({
          name,
          url: resolvedUrl,
          lifecycle,
          filters,
        }),
      });
      const jobId = normalizeQueuedJobId(created?.job_id);
      const reactivated = Boolean(created?.reactivated);
      const candidateEligibility = toCandidateEligibilityDelta(
        created?.candidate_eligibility,
      );
      const detectedSummary =
        filters.include_genres.length > 0 && untaggedCount > 0
          ? preview.count > 0
            ? `${preview.count} book${preview.count === 1 ? "" : "s"} matched, ${untaggedCount} untagged queued for catalog verification`
            : `${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} queued for catalog verification`
          : `${preview.count} book${preview.count === 1 ? "" : "s"} detected`;
      const sourceUpsert = created?.source
        ? toPageSource(created.source)
        : typeof created?.id === "number"
          ? toPageSource({
              id: created.id,
              name,
              url: resolvedUrl,
              enabled: 1,
              kind: "web",
              is_default: 0,
              is_custom: true,
              lifecycle,
              filters,
              last_status: null,
              last_scanned_at: null,
              last_attempted_at: null,
            })
          : null;
      const lifecycleLabel =
        lifecycle === "one_time" ? "one-time import" : "permanent source";
      const capitalizedLifecycleLabel =
        lifecycle === "one_time" ? "One-time import" : "Permanent source";
      const messageText = reactivated
        ? zeroMatch
          ? `Zero-match ${lifecycleLabel} confirmed and reactivated; a fresh scan is queued (0 of ${rawCount} book${rawCount === 1 ? "" : "s"} matched).`
          : `${capitalizedLifecycleLabel} reactivated; a fresh scan is queued (${detectedSummary}).`
        : zeroMatch
          ? `Zero-match ${lifecycleLabel} confirmed and added; its first scan is queued (0 of ${rawCount} book${rawCount === 1 ? "" : "s"} matched).`
          : `${capitalizedLifecycleLabel} added; its first scan is queued (${detectedSummary}).`;
      const deltaPayload = {
        ...(sourceUpsert ? { sourceUpsert } : {}),
        ...(reactivated && typeof sourceUpsert?.id === "number"
          ? {
              sourceToggle: {
                id: sourceUpsert.id,
                enabled: 1,
                isDefault: false,
                demotedCandidates: 0,
                affectedRecommended: 0,
                purgedDemo: 0,
              },
            }
          : {}),
        ...(candidateEligibility ? { candidateEligibility } : {}),
      };
      return {
        message: messageText,
        ...(Object.keys(deltaPayload).length > 0 ? { delta: deltaPayload } : {}),
        ...(jobId ? { job_id: jobId } : {}),
        ...(jobId && typeof created?.id === "number" ? { source_id: created.id } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  importOpml: async ({ request }) => {
    return handleOpmlImport(request);
  },
  searchBook: async ({ request }) => {
    const data = await request.formData();
    const q = String(data.get("q") ?? "").trim().slice(0, 300);
    if (!q) {
      return fail(400, {
        message: "Enter a book title, author, or ISBN to search.",
      });
    }
    if (looksLikeIsbnQuery(q) && !canonicalIsbn(q)) {
      return fail(400, {
        message: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
      });
    }
    try {
      const result = await engine<{
        query: string;
        results: Array<{
          title: string;
          author: string;
          description: string;
          cover_url: string;
          genres: string[];
          release_date: string | null;
          date_kind?: string;
          publish_year: number | null;
          isbn13: string;
          isbn10: string;
          provider: string;
          provider_id: string;
          openlibrary_work_id?: string;
          library_status?:
            | "read"
            | "currently-reading"
            | "did-not-finish"
            | "to-read"
            | "saved"
            | "imported"
            | "maybe_later"
            | "rejected"
            | null;
          library_rating?: number | null;
          candidate_id?: number | null;
        }>;
      }>(`/api/check-book/search?q=${encodeURIComponent(q)}&limit=5`);
      const matches = Array.isArray(result.results) ? result.results : [];
      return {
        message:
          matches.length > 0
            ? `Found ${matches.length} catalog match${matches.length === 1 ? "" : "es"}.`
            : "No catalog matches found. Try another title, author, or ISBN.",
        bookSearch: {
          query: result.query || q,
          results: matches,
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  checkBook: async ({ request }) => {
    const data = await request.formData();
    const title = String(data.get("title") ?? "").trim().slice(0, 300);
    const author = String(data.get("author") ?? "").trim().slice(0, 200);
    const isbn = String(data.get("isbn") ?? "").trim().slice(0, 32);
    const isbn13 = String(data.get("isbn13") ?? "").trim().slice(0, 32);
    const isbn10 = String(data.get("isbn10") ?? "").trim().slice(0, 32);
    const description = String(data.get("description") ?? "").trim().slice(0, 5000);
    const cover_url = String(data.get("cover_url") ?? "").trim().slice(0, 1000);
    const release_date = String(data.get("release_date") ?? "").trim().slice(0, 32);
    const date_kind = String(data.get("date_kind") ?? "").trim().slice(0, 20);
    const provider = String(data.get("provider") ?? "").trim().slice(0, 40);
    const provider_id = String(data.get("provider_id") ?? "").trim().slice(0, 200);
    const openlibrary_work_id = String(data.get("openlibrary_work_id") ?? "")
      .trim()
      .slice(0, 100);
    const rawGenres = String(data.get("genres") ?? "").trim();
    let genres: string[] = [];
    if (rawGenres) {
      try {
        const parsed = JSON.parse(rawGenres);
        if (Array.isArray(parsed)) {
          genres = parsed
            .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
            .slice(0, 20);
        }
      } catch {
        genres = [];
      }
    }
    for (const candidateIsbn of [isbn, isbn13, isbn10]) {
      if (candidateIsbn && !canonicalIsbn(candidateIsbn)) {
        return fail(400, {
          message: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
        });
      }
    }
    const hasIsbn = Boolean(isbn || isbn13 || isbn10);
    if (!title && !hasIsbn) {
      return fail(400, { message: "Enter a book title and author, or an ISBN." });
    }
    if (title && !author && !hasIsbn) {
      return fail(400, {
        message: "Enter an author alongside the title, or provide an ISBN instead.",
      });
    }
    const payload: Record<string, unknown> = { title, author, isbn };
    if (isbn13) payload.isbn13 = isbn13;
    if (isbn10) payload.isbn10 = isbn10;
    if (description) payload.description = description;
    if (cover_url) payload.cover_url = cover_url;
    if (release_date) payload.release_date = release_date;
    if (date_kind) payload.date_kind = date_kind;
    if (genres.length > 0) payload.genres = genres;
    if (provider) payload.provider = provider;
    if (provider_id) payload.provider_id = provider_id;
    if (openlibrary_work_id) payload.openlibrary_work_id = openlibrary_work_id;
    try {
      const result = await engine<{
        candidate_id: number;
        matched_candidate_id?: number | null;
        candidate_status?: string;
        title: string;
        author: string;
        description: string;
        cover_url: string;
        genres: string[];
        release_date?: string | null;
        date_kind?: string;
        isbn13?: string;
        isbn10?: string;
        score: number | null;
        verdict: string;
        explanation: string[];
        has_reads: boolean;
        library_status?:
          | "read"
          | "currently-reading"
          | "did-not-finish"
          | "to-read"
          | "saved"
          | "imported"
          | "maybe_later"
          | "rejected"
          | null;
        library_rating?: number | null;
        enrichment_status?: "ok" | "failed" | "skipped";
        enrichment_warning?: string | null;
      }>("/api/check-book", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const hasScore =
        Boolean(result.has_reads) &&
        typeof result.score === "number" &&
        Number.isFinite(result.score);
      return {
        message: hasScore
          ? `${result.title}: ${result.verdict} (ranking score ${Math.round(result.score as number)}).`
          : `${result.title}: ${result.verdict}.`,
        bookCheck: result,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  resolveBatchIsbn: async ({ request }) => {
    const data = await request.formData();
    const rawIsbn = String(data.get("isbn") ?? "").trim().slice(0, 48);
    const canonical = normalizeBookBatchIsbn(rawIsbn);
    if (!canonical) {
      return fail(400, {
        message: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
      });
    }
    try {
      let searchMatches: Array<{
        title: string;
        author: string;
        description: string;
        cover_url: string;
        genres: string[];
        release_date: string | null;
        date_kind?: string;
        isbn13: string;
        isbn10: string;
        provider: string;
        provider_id: string;
        openlibrary_work_id?: string;
        library_status?:
          | "read"
          | "currently-reading"
          | "did-not-finish"
          | "to-read"
          | "saved"
          | "imported"
          | "maybe_later"
          | "rejected"
          | null;
        library_rating?: number | null;
        candidate_id?: number | null;
      }> = [];
      try {
        const searchResult = await engine<{ results?: typeof searchMatches }>(
          `/api/check-book/search?q=${encodeURIComponent(canonical)}&limit=5`,
        );
        if (Array.isArray(searchResult.results)) {
          searchMatches = searchResult.results;
        }
      } catch {
        // Fall through to POST /api/check-book which can still match library/enrichment directly.
      }

      const bestMatch =
        searchMatches.find(
          (item) =>
            canonicalIsbn(item.isbn13) === canonical ||
            canonicalIsbn(item.isbn10) === canonical,
        ) ?? searchMatches[0];

      const checkPayload: Record<string, unknown> = bestMatch
        ? {
            title: bestMatch.title,
            author: bestMatch.author,
            isbn: canonical,
            ...(bestMatch.isbn13 ? { isbn13: bestMatch.isbn13 } : { isbn13: canonical }),
            ...(bestMatch.isbn10 ? { isbn10: bestMatch.isbn10 } : {}),
            ...(bestMatch.description ? { description: bestMatch.description } : {}),
            ...(bestMatch.cover_url ? { cover_url: bestMatch.cover_url } : {}),
            ...(bestMatch.release_date ? { release_date: bestMatch.release_date } : {}),
            ...(bestMatch.date_kind ? { date_kind: bestMatch.date_kind } : {}),
            ...(Array.isArray(bestMatch.genres) && bestMatch.genres.length > 0
              ? { genres: bestMatch.genres.slice(0, 20) }
              : {}),
            ...(bestMatch.provider ? { provider: bestMatch.provider } : {}),
            ...(bestMatch.provider_id ? { provider_id: bestMatch.provider_id } : {}),
            ...(bestMatch.openlibrary_work_id
              ? { openlibrary_work_id: bestMatch.openlibrary_work_id }
              : {}),
          }
        : {
            title: "",
            author: "",
            isbn: canonical,
            isbn13: canonical,
          };

      const checked = await engine<{
        candidate_id: number;
        title: string;
        author: string;
        cover_url?: string;
        release_date?: string | null;
        date_kind?: string;
        isbn13?: string;
        isbn10?: string;
        score: number | null;
        verdict?: string;
        library_status?:
          | "read"
          | "currently-reading"
          | "did-not-finish"
          | "to-read"
          | "saved"
          | "imported"
          | "maybe_later"
          | "rejected"
          | null;
        library_rating?: number | null;
      }>("/api/check-book", {
        method: "POST",
        body: JSON.stringify(checkPayload),
      });

      return {
        batchIsbnResolved: {
          isbn: canonical,
          candidate_id: checked.candidate_id,
          title: checked.title || bestMatch?.title || `ISBN ${canonical}`,
          author: checked.author || bestMatch?.author || "Unknown author",
          cover_url: checked.cover_url || bestMatch?.cover_url || "",
          isbn13: checked.isbn13 || bestMatch?.isbn13 || canonical,
          isbn10: checked.isbn10 || bestMatch?.isbn10 || "",
          release_date: checked.release_date ?? bestMatch?.release_date ?? null,
          date_kind: checked.date_kind ?? bestMatch?.date_kind ?? "unknown",
          library_status: checked.library_status ?? bestMatch?.library_status ?? null,
          library_rating: checked.library_rating ?? bestMatch?.library_rating ?? null,
          score: typeof checked.score === "number" ? checked.score : null,
          verdict: checked.verdict ?? "",
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  commitBatchIsbn: async ({ request }) => {
    const data = await request.formData();
    const rawPayload = String(data.get("payload") ?? "").trim();
    if (!rawPayload) {
      return fail(400, { message: "Stage at least one resolved ISBN before committing." });
    }
    let parsed: {
      destination?: unknown;
      defaults?: {
        owned?: unknown;
        book_format?: unknown;
        shelf_location?: unknown;
        acquisition_source?: unknown;
        tags?: unknown;
      };
      items?: unknown;
    };
    try {
      parsed = JSON.parse(rawPayload) as typeof parsed;
    } catch {
      return fail(400, { message: "Invalid batch ISBN commit payload." });
    }

    const destination: BatchIsbnDestination | null =
      parsed.destination === "shortlist" || parsed.destination === "read"
        ? parsed.destination
        : null;
    if (!destination) {
      return fail(400, { message: "Choose Shortlist or Mark Read as the destination." });
    }

    const rawDefaults = parsed.defaults ?? {};
    const owned = Boolean(rawDefaults.owned);
    const parsedBookFormat =
      rawDefaults.book_format === undefined || rawDefaults.book_format === ""
        ? ({ ok: true, value: null } as const)
        : parseBookFormatPayload(rawDefaults.book_format);
    if (!parsedBookFormat.ok) {
      return fail(400, { message: parsedBookFormat.message });
    }
    const parsedShelf =
      rawDefaults.shelf_location === undefined || rawDefaults.shelf_location === ""
        ? ({ ok: true, value: null } as const)
        : parseShelfLocationPayload(rawDefaults.shelf_location);
    if (!parsedShelf.ok) {
      return fail(400, { message: parsedShelf.message });
    }
    const parsedAcquisition =
      rawDefaults.acquisition_source === undefined || rawDefaults.acquisition_source === ""
        ? ({ ok: true, value: null } as const)
        : parseAcquisitionSourcePayload(rawDefaults.acquisition_source);
    if (!parsedAcquisition.ok) {
      return fail(400, { message: parsedAcquisition.message });
    }
    const parsedTags =
      rawDefaults.tags === undefined
        ? ({ ok: true, value: [] as string[] } as const)
        : parsePersonalTagsPayload(rawDefaults.tags);
    if (!parsedTags.ok) {
      return fail(400, { message: parsedTags.message });
    }

    if (!Array.isArray(parsed.items) || parsed.items.length === 0) {
      return fail(400, { message: "Stage at least one resolved ISBN before committing." });
    }
    if (parsed.items.length > MAX_BATCH_ISBN_QUEUE_SIZE) {
      return fail(400, {
        message: `Commit ${MAX_BATCH_ISBN_QUEUE_SIZE} books or fewer per batch.`,
      });
    }

    type CommitInputItem = {
      isbn: string;
      candidate_id: number;
      skip: boolean;
    };
    const items: CommitInputItem[] = [];
    const seenCandidateIds = new Set<number>();
    const seenIsbns = new Set<string>();
    const results: BatchIsbnCommitItemResult[] = [];
    for (const rawItem of parsed.items) {
      if (!rawItem || typeof rawItem !== "object") continue;
      const record = rawItem as Record<string, unknown>;
      const parsedId = idSchema.safeParse(record.candidate_id);
      const isbn = normalizeBookBatchIsbn(String(record.isbn ?? ""));
      if (!parsedId.success || !isbn || seenIsbns.has(isbn)) continue;
      seenIsbns.add(isbn);
      if (seenCandidateIds.has(parsedId.data)) {
        results.push({
          isbn,
          candidate_id: parsedId.data,
          status: "skipped",
          message: "Skipped (duplicate edition of an earlier queued book).",
        });
        continue;
      }
      seenCandidateIds.add(parsedId.data);
      items.push({
        isbn,
        candidate_id: parsedId.data,
        skip: Boolean(record.skip),
      });
    }
    if (items.length === 0) {
      return fail(400, { message: "No valid resolved books were provided to commit." });
    }

    const metadataPayload: Record<string, unknown> = {};
    if (owned) {
      metadataPayload.owned = true;
    }
    if (parsedBookFormat.value !== null) {
      metadataPayload.book_format = parsedBookFormat.value;
    }
    if (parsedShelf.value !== null) {
      metadataPayload.shelf_location = parsedShelf.value;
    }
    if (parsedAcquisition.value !== null) {
      metadataPayload.acquisition_source = parsedAcquisition.value;
    }
    const hasMetadataUpdates = Object.keys(metadataPayload).length > 0;
    const tagsToApply = parsedTags.value;
    const hasDefaultWrites = hasMetadataUpdates || tagsToApply.length > 0;
    const defaultWriteFailureMessage = (detail: string) =>
      hasDefaultWrites
        ? `${detail} Metadata or tags may have been partially saved.`
        : detail;

    const activeItems: CommitInputItem[] = [];
    for (const item of items) {
      if (item.skip) {
        results.push({
          isbn: item.isbn,
          candidate_id: item.candidate_id,
          status: "skipped",
          message: "Skipped (already in library).",
        });
      } else {
        activeItems.push(item);
      }
    }

    const applyDefaultsToCandidate = async (candidateId: number) => {
      if (hasMetadataUpdates) {
        await engine(`/api/recommendations/${candidateId}/metadata`, {
          method: "PUT",
          body: JSON.stringify(metadataPayload),
        });
      }
      if (tagsToApply.length > 0) {
        await engine(`/api/recommendations/${candidateId}/tags`, {
          method: "PUT",
          body: JSON.stringify({ tags: tagsToApply, merge: true }),
        });
      }
    };

    const addedShortlistIds: number[] = [];
    let shortlistPositions:
      | Array<{ id: number; shortlist_position: number | null }>
      | undefined;

    if (activeItems.length > 0) {
      if (destination === "shortlist") {
        const readyForShortlist: CommitInputItem[] = [];
        for (const item of activeItems) {
          try {
            await applyDefaultsToCandidate(item.candidate_id);
            readyForShortlist.push(item);
          } catch (error) {
            results.push({
              isbn: item.isbn,
              candidate_id: item.candidate_id,
              status: "failed",
              message: defaultWriteFailureMessage(message(error)),
            });
          }
        }

        if (readyForShortlist.length > 0) {
          let bulkSucceeded = false;
          let bulkError = "Could not add books to Shortlist.";
          try {
            const bulkResult = await engine<{ positions?: unknown }>(
              "/api/recommendations/bulk-feedback",
              {
                method: "POST",
                body: JSON.stringify({
                  ids: readyForShortlist.map((item) => item.candidate_id),
                  action: "save",
                }),
              },
            );
            shortlistPositions = parseShortlistPositions(bulkResult?.positions);
            bulkSucceeded = true;
          } catch (error) {
            bulkError = message(error);
          }

          if (!bulkSucceeded) {
            for (const item of readyForShortlist) {
              results.push({
                isbn: item.isbn,
                candidate_id: item.candidate_id,
                status: "failed",
              message: defaultWriteFailureMessage(bulkError),
              });
            }
          } else {
            for (const item of readyForShortlist) {
              addedShortlistIds.push(item.candidate_id);
              results.push({
                isbn: item.isbn,
                candidate_id: item.candidate_id,
                status: "added",
                message: "Added to Shortlist.",
                library_status: "saved",
              });
            }
          }
        }
      } else {
        for (const item of activeItems) {
          try {
            await applyDefaultsToCandidate(item.candidate_id);
            await engine(`/api/recommendations/${item.candidate_id}/read`, {
              method: "POST",
              body: JSON.stringify(
                parsedBookFormat.value ? { book_format: parsedBookFormat.value } : {},
              ),
            });
            results.push({
              isbn: item.isbn,
              candidate_id: item.candidate_id,
              status: "added",
              message: "Marked as Read.",
              library_status: "read",
            });
          } catch (error) {
            results.push({
              isbn: item.isbn,
              candidate_id: item.candidate_id,
              status: "failed",
              message: defaultWriteFailureMessage(message(error)),
            });
          }
        }
      }
    }

    const addedCount = results.filter((entry) => entry.status === "added").length;
    const skippedCount = results.filter((entry) => entry.status === "skipped").length;
    const failedCount = results.filter((entry) => entry.status === "failed").length;
    const destinationLabel = destination === "shortlist" ? "Shortlist" : "Read";

    const parts: string[] = [];
    if (addedCount > 0) {
      parts.push(
        `${addedCount} book${addedCount === 1 ? "" : "s"} ${destination === "shortlist" ? `added to ${destinationLabel}` : "marked as Read"}`,
      );
    }
    if (skippedCount > 0) {
      parts.push(`${skippedCount} skipped`);
    }
    if (failedCount > 0) {
      parts.push(`${failedCount} failed`);
    }

    const partialDefaultWarning =
      failedCount > 0 && hasDefaultWrites
        ? " Metadata or tags may have been partially saved for failed books."
        : "";

    return {
      message:
        (parts.length > 0 ? `${parts.join(", ")}.` : "No changes applied.") +
        partialDefaultWarning,
      reloadWorkspace: addedCount > 0,
      ...(addedShortlistIds.length > 0
        ? {
            delta: {
              books: addedShortlistIds.map((id) => ({ id, status: "saved" })),
              ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
            },
          }
        : {}),
      batchIsbnCommit: {
        destination,
        addedCount,
        skippedCount,
        failedCount,
        results,
      },
    };
  },
  previewPasteSource: async ({ request }) => {
    const data = await request.formData();
    const name = String(data.get("name") ?? "").trim().slice(0, 100);
    const text = String(data.get("text") ?? "").trim();
    const rawSourceId = data.get("sourceId") ?? data.get("id");
    const parsedSourceId =
      rawSourceId !== null && String(rawSourceId).trim() !== ""
        ? idSchema.safeParse(rawSourceId)
        : null;
    if (parsedSourceId && !parsedSourceId.success) {
      return fail(400, { message: "Invalid source." });
    }
    const sourceId = parsedSourceId?.success ? parsedSourceId.data : undefined;
    if (!text) {
      return fail(400, {
        message: "Paste at least one book to preview.",
        ...(sourceId !== undefined ? { pastedSourcePreviewSourceId: sourceId } : {}),
      });
    }
    try {
      const result = await engine<{
        matched: number;
        total_lines: number;
        skipped: number;
        items?: Array<{ title?: unknown; author?: unknown; isbn?: unknown }>;
        skip_reasons?: Array<{ line?: unknown; text?: unknown; reason?: unknown }>;
        truncated?: boolean;
      }>("/api/sources/paste/preview", {
        method: "POST",
        body: JSON.stringify({ name, text }),
      });
      const rawItems = Array.isArray(result.items) ? result.items : [];
      const items = rawItems.slice(0, 50).flatMap((entry) => {
        const title = String(entry?.title ?? "").trim();
        const author = String(entry?.author ?? "").trim();
        if (!title) return [];
        const isbn = typeof entry?.isbn === "string" && entry.isbn.trim() ? entry.isbn.trim() : undefined;
        return [{ title, author, ...(isbn ? { isbn } : {}) }];
      });
      const rawSkipReasons = Array.isArray(result.skip_reasons) ? result.skip_reasons : [];
      const skipReasons = rawSkipReasons.slice(0, 25).map((entry) => ({
        line: Math.max(1, Number(entry?.line ?? 1)),
        text: String(entry?.text ?? "").slice(0, 160),
        reason: String(entry?.reason ?? "").slice(0, 240),
      }));
      const matched = Math.max(0, Number(result.matched ?? rawItems.length));
      const totalLines = Math.max(0, Number(result.total_lines ?? matched));
      const skipped = Math.max(0, Number(result.skipped ?? rawSkipReasons.length));
      const truncatedItems = Math.max(0, matched - items.length);
      const truncatedSkips = skipped > skipReasons.length;
      const summary =
        matched === 0
          ? `Preview found 0 books across ${totalLines} line${totalLines === 1 ? "" : "s"} (${skipped} skipped).`
          : skipped > 0
            ? `Preview matched ${matched} book${matched === 1 ? "" : "s"} (${skipped} line${skipped === 1 ? "" : "s"} skipped).`
            : `Preview matched ${matched} book${matched === 1 ? "" : "s"}.`;
      return {
        message: summary,
        pastedSourcePreview: {
          ...(sourceId !== undefined ? { sourceId } : {}),
          matched,
          totalLines,
          skipped,
          items,
          ...(truncatedItems > 0 ? { truncatedItems } : {}),
          skipReasons,
          ...(truncatedSkips ? { truncatedSkips: true } : {}),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  previewRatingPicks: async () => {
    try {
      const result = await engine<{ items: unknown }>("/api/sources/ratings/preview", {
        method: "POST",
      });
      const preview = ratingPicks.safeParse(result.items);
      if (!preview.success) {
        return fail(502, { ratingPicksError: true, message: "Could not load the suggestions. Try again." });
      }
      const count = preview.data.length;
      return {
        ratingPicks: preview.data,
        message: count
          ? `${count} suggestion${count === 1 ? "" : "s"} ready to review.`
          : "No new matches. Try rating more books you enjoyed.",
      };
    } catch (error) {
      return fail(engineStatus(error), { ratingPicksError: true, message: message(error) });
    }
  },
  pasteSource: async ({ request }) => {
    const data = await request.formData();
    const name = String(data.get("name") ?? "").trim().slice(0, 100);
    const text = String(data.get("text") ?? "").trim();
    const fromRatings = data.get("fromRatings") === "1";
    let keys: string[] = [];
    if (fromRatings) {
      const selection = z.array(ratingKey).min(1).max(20).safeParse(data.getAll("ratingBook"));
      if (!selection.success || new Set(selection.data).size !== selection.data.length) {
        return fail(400, { ratingPicksError: true, message: "Select books from the current suggestions." });
      }
      keys = selection.data;
    } else if (!text) {
      return fail(400, { message: "Paste at least one book to import." });
    }
    try {
      const result = await engine<{
        id: number;
        imported: number;
        skipped?: number;
        skip_reasons?: Array<{ line?: unknown; text?: unknown; reason?: unknown }>;
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
      }>(fromRatings ? "/api/sources/ratings" : "/api/sources/paste", {
        method: "POST",
        body: JSON.stringify(fromRatings ? { name, keys } : { name, text }),
      });
      const label = result.source?.name || name || (fromRatings ? "From my ratings" : "Pasted list");
      const skipped = Math.max(0, Number(result.skipped ?? 0));
      const skipReasons = Array.isArray(result.skip_reasons)
        ? result.skip_reasons.slice(0, 20).map((entry) => ({
            line: Math.max(1, Number(entry?.line ?? 1)),
            text: String(entry?.text ?? "").slice(0, 140),
            reason: String(entry?.reason ?? "").slice(0, 240),
          }))
        : [];
      const pageSource = result.source ? toPageSource(result.source) : null;
      const skipSuffix = skipped > 0 ? ` (${skipped} skipped)` : "";
      return withQueuedJobId(
        {
          message: `Imported ${result.imported} book${result.imported === 1 ? "" : "s"} from ${label}${skipSuffix}.`,
          ...(pageSource
            ? {
                delta: { sourceUpsert: pageSource },
              }
            : {}),
          ...(fromRatings
            ? { ratingListImport: { id: result.id, name: label, imported: result.imported } }
            : {
                pastedSourceImport: {
                  id: result.id,
                  name: label,
                  imported: result.imported,
                  skipped,
                  skipReasons,
                },
              }),
        },
        result.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), {
        ...(fromRatings ? { ratingPicksError: true } : {}),
        message: message(error),
      });
    }
  },
  appendPastedSource: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    const text = String(data.get("text") ?? "").trim();
    if (!id.success) return fail(400, { message: "Invalid source." });
    if (!text) {
      return fail(400, {
        message: "Paste at least one book to add.",
        pastedSourceAppendErrorId: id.data,
      });
    }
    try {
      const result = await engine<{
        id: number;
        added: number;
        duplicates?: number;
        total?: number;
        skipped?: number;
        skip_reasons?: Array<{ line?: unknown; text?: unknown; reason?: unknown }>;
        job_id?: number | string | null;
        source?: Overview["sources"][number] | null;
      }>(`/api/sources/${id.data}/append`, {
        method: "POST",
        body: JSON.stringify({ text }),
      });
      const added = Math.max(0, Number(result.added ?? 0));
      const duplicates = Math.max(0, Number(result.duplicates ?? 0));
      const total = Math.max(added, Number(result.total ?? added));
      const skipped = Math.max(0, Number(result.skipped ?? 0));
      const skipReasons = Array.isArray(result.skip_reasons)
        ? result.skip_reasons.slice(0, 25).map((entry) => ({
            line: Math.max(1, Number(entry?.line ?? 1)),
            text: String(entry?.text ?? "").slice(0, 160),
            reason: String(entry?.reason ?? "").slice(0, 240),
          }))
        : [];
      const label = result.source?.name || "Pasted list";
      const pageSource = result.source ? toPageSource(result.source) : null;
      const notes: string[] = [];
      if (duplicates > 0) {
        notes.push(`${duplicates} duplicate${duplicates === 1 ? "" : "s"}`);
      }
      if (skipped > 0) {
        notes.push(`${skipped} skipped`);
      }
      const suffix = notes.length ? ` (${notes.join(", ")})` : "";
      const summary =
        added > 0
          ? `Added ${added} book${added === 1 ? "" : "s"} to ${label}${suffix}.`
          : `No new books added to ${label}${suffix}.`;
      return withQueuedJobId(
        {
          message: summary,
          ...(pageSource ? { delta: { sourceUpsert: pageSource } } : {}),
          pastedSourceAppend: {
            id: id.data,
            name: label,
            added,
            duplicates,
            total,
            skipped,
            skipReasons,
          },
        },
        result.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), {
        message: message(error),
        pastedSourceAppendErrorId: id.data,
      });
    }
  },
  editSource: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    const rawLabel = String(data.get("label") ?? "");
    const rawUrl = String(data.get("url") ?? "");
    const hasFilterFields =
      data.has("includeGenres") || data.has("excludeGenres");
    const submittedFilters = hasFilterFields
      ? sourceFiltersFromForm(data)
      : null;
    const confirmZeroMatch = ["1", "true"].includes(
      formText(data, "confirmZeroMatch").toLowerCase(),
    );
    if (!id.success) return fail(400, { message: "Invalid source." });
    const editState = { id: id.data, label: rawLabel, url: rawUrl };
    const label = z.string().trim().min(2).max(100).safeParse(rawLabel);
    const hasSubmittedUrl = data.has("url");
    const submittedUrlTrimmed = rawUrl.trim();
    const isPastedUrlField =
      !hasSubmittedUrl || submittedUrlTrimmed.startsWith("pasted://");
    const parsedUrl = isPastedUrlField
      ? null
      : urlSchema.safeParse(submittedUrlTrimmed);
    if (isPastedUrlField) {
      if (!label.success)
        return fail(400, {
          message: "List name must be between 2 and 100 characters.",
          editSource: editState,
        });
    } else if (!label.success || !parsedUrl?.success) {
      return fail(400, {
        message: "Add a valid name and public URL.",
        editSource: editState,
      });
    }
    try {
      const sources = await engine<Overview["sources"]>("/api/sources");
      const current = sources.find((item) => item.id === id.data);
      if (!current)
        return fail(404, {
          message: "Source not found.",
          editSource: editState,
        });
      if (current.kind === "pasted") {
        const updated = await engine<{
          job_id?: string | number | null;
          source?: Overview["sources"][number] | null;
          candidate_eligibility?: unknown;
        }>(`/api/sources/${id.data}`, {
          method: "PUT",
          body: JSON.stringify({
            name: label.data,
            ...(submittedFilters ? { filters: submittedFilters } : {}),
          }),
        });
        const candidateEligibility = toCandidateEligibilityDelta(
          updated?.candidate_eligibility,
        );
        return withQueuedJobId(
          {
            message: "Pasted list renamed.",
            delta: {
              sourceUpsert: updated?.source
                ? toPageSource(updated.source)
                : toPageSource({
                    ...current,
                    name: label.data,
                    ...(submittedFilters ? { filters: submittedFilters } : {}),
                  }),
              ...(candidateEligibility ? { candidateEligibility } : {}),
            },
          },
          updated?.job_id,
        );
      }
      const url = parsedUrl ?? urlSchema.safeParse(submittedUrlTrimmed);
      if (!url.success)
        return fail(400, {
          message: "Add a valid name and public URL.",
          editSource: editState,
        });
      if (
        current.kind !== "web" ||
        current.is_default ||
        current.is_custom === false
      )
        return fail(400, {
          message: "Only custom sources can be edited.",
          editSource: editState,
        });
      const nextComparable = comparableSourceUrl(url.data);
      const urlChanged = nextComparable !== comparableSourceUrl(current.url);
      if (urlChanged) {
        if (
          sources.some(
            (item) =>
              item.id !== id.data &&
              comparableSourceUrl(item.url) === nextComparable,
          )
        )
          return fail(409, {
            message: "A source with that URL already exists.",
            editSource: editState,
          });
        const filters = submittedFilters ?? current.filters ?? {
          include_genres: [],
          exclude_genres: [],
        };
        const preview = await engine<{
          count: number;
          raw_count?: number;
          untagged_count?: number;
          url?: string;
        }>(
          "/api/sources/preview",
          {
            method: "POST",
            body: JSON.stringify({
              url: url.data,
              filters,
              ...(current.lifecycle === "one_time"
                ? { lifecycle: current.lifecycle }
                : {}),
            }),
          },
        );
        const untaggedCount =
          typeof preview.untagged_count === "number"
            ? preview.untagged_count
            : 0;
        const rawCount =
          typeof preview.raw_count === "number"
            ? preview.raw_count
            : preview.count + untaggedCount;
        const hasDeferredUntagged =
          filters.include_genres.length > 0 &&
          untaggedCount > 0 &&
          rawCount > 0;
        const hasFilters = Boolean(filters.include_genres.length || filters.exclude_genres.length);
        const zeroMatch = preview.count === 0 && !hasDeferredUntagged;
        const canConfirmZeroMatch = hasFilters && rawCount > 0;
        if (zeroMatch && !canConfirmZeroMatch)
          return fail(400, {
            message: hasFilters && typeof preview.raw_count !== "number"
              ? "No books matched these filters."
              : "No recognizable books were found at that URL.",
            editSource: editState,
          });
        if (zeroMatch && !confirmZeroMatch)
          return fail(400, {
            message: `0 of ${rawCount} book${rawCount === 1 ? "" : "s"} in this feed matched these filters. Confirm to save anyway (existing candidates will be kept).`,
            editSource: editState,
            editZeroMatchConfirm: { id: id.data, rawCount },
          });
        const resolvedUrl =
          typeof preview.url === "string" && preview.url.trim()
            ? preview.url.trim()
            : url.data;
        const resolvedComparable = comparableSourceUrl(resolvedUrl);
        if (
          sources.some(
            (item) =>
              item.id !== id.data &&
              comparableSourceUrl(item.url) === resolvedComparable,
          )
        )
          return fail(409, {
            message: "A source with that URL already exists.",
            editSource: editState,
          });
        const updated = await engine<{
          job_id?: string | number | null;
          source?: Overview["sources"][number] | null;
          candidate_eligibility?: unknown;
        }>(`/api/sources/${id.data}`, {
          method: "PUT",
          body: JSON.stringify({ name: label.data, url: resolvedUrl, ...(submittedFilters ? { filters: submittedFilters } : {}) }),
        });
        const candidateEligibility = toCandidateEligibilityDelta(
          updated?.candidate_eligibility,
        );
        const resolvedUrlChanged =
          resolvedComparable !== comparableSourceUrl(current.url);
        const provenanceNote = resolvedUrlChanged
          ? " Earlier books stay attributed to this source."
          : "";
        const detectedSummary =
          filters.include_genres.length > 0 && untaggedCount > 0
            ? preview.count > 0
              ? `${preview.count} book${preview.count === 1 ? "" : "s"} matched, ${untaggedCount} untagged queued for catalog verification`
              : `${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} queued for catalog verification`
            : `${preview.count} book${preview.count === 1 ? "" : "s"} detected`;
        const scanQueued = current.enabled && resolvedUrlChanged;
        const zeroMatchSummary = `0 of ${rawCount} book${rawCount === 1 ? "" : "s"} matched`;
        const statusMessage = zeroMatch
          ? `Zero-match source update confirmed and saved${scanQueued ? "; a fresh scan is queued" : ""} (${zeroMatchSummary}).`
          : `Source updated${scanQueued ? "; a fresh scan is queued" : ""} (${detectedSummary}).`;
        return withQueuedJobId(
          {
            message: statusMessage + provenanceNote,
            delta: {
              sourceUpsert: updated?.source
                ? toPageSource(updated.source)
                : toPageSource({
                    ...current,
                    name: label.data,
                    url: resolvedUrl,
                    ...(submittedFilters ? { filters: submittedFilters } : {}),
                    ...(resolvedUrlChanged
                      ? { last_scanned_at: null, last_attempted_at: null }
                      : {}),
                  }),
              ...(candidateEligibility ? { candidateEligibility } : {}),
            },
          },
          updated?.job_id,
        );
      }
      const updated = await engine<{
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
        candidate_eligibility?: unknown;
      }>(`/api/sources/${id.data}`, {
        method: "PUT",
        body: JSON.stringify({ name: label.data, ...(submittedFilters ? { filters: submittedFilters } : {}) }),
      });
      const candidateEligibility = toCandidateEligibilityDelta(
        updated?.candidate_eligibility,
      );
      return withQueuedJobId(
        {
          message: "Source updated.",
          delta: {
            sourceUpsert: updated?.source
              ? toPageSource(updated.source)
              : toPageSource({
                  ...current,
                  name: label.data,
                  ...(submittedFilters ? { filters: submittedFilters } : {}),
                }),
            ...(candidateEligibility ? { candidateEligibility } : {}),
          },
        },
        updated?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), {
        message: message(error),
        editSource: editState,
      });
    }
  },
  configureSourceFilters: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    if (!id.success) return fail(400, { message: "Invalid source." });
    const filters = sourceFiltersFromForm(data);
    const includeGenresRaw = formText(data, "includeGenres");
    const excludeGenresRaw = formText(data, "excludeGenres");
    const submittedUrlRaw = formText(data, "url");
    const currentUrlRaw = formText(data, "currentUrl");
    const intent = formText(data, "intent") || "save";
    const sourceLifecycle = z
      .enum(["permanent", "one_time"])
      .catch("permanent")
      .parse(data.get("lifecycle"));
    const confirmZeroMatch = ["1", "true"].includes(
      formText(data, "confirmZeroMatch").toLowerCase(),
    );

    let targetUrl = "";
    let skipLivePreview = false;
    let isPastedSource = submittedUrlRaw.startsWith("pasted://");
    if (submittedUrlRaw && !isPastedSource) {
      const parsedUrl = urlSchema.safeParse(submittedUrlRaw);
      if (!parsedUrl.success) {
        return fail(400, { message: "Enter a valid source URL." });
      }
      targetUrl = parsedUrl.data;
    }

    try {
      if (!targetUrl) {
        const sources = await engine<Overview["sources"]>("/api/sources");
        const existing = sources.find((item) => item.id === id.data);
        if (!existing) return fail(404, { message: "Source not found." });
        if (existing.kind === "pasted") {
          isPastedSource = true;
          skipLivePreview = true;
        } else if (existing.kind === "association" || existing.kind === "builtin") {
          skipLivePreview = true;
        } else {
          targetUrl = existing.url;
        }
      }

      if (isPastedSource && intent === "preview") {
        return fail(400, {
          message: "Filter preview is only available for web sources.",
        });
      }

      const urlChanged = Boolean(
        submittedUrlRaw && (!currentUrlRaw || submittedUrlRaw !== currentUrlRaw),
      );
      const hasIncludeGenres = filters.include_genres.length > 0;
      const hasFilters = Boolean(
        filters.include_genres.length || filters.exclude_genres.length,
      );
      if (intent === "save" && !urlChanged && !hasFilters) {
        skipLivePreview = true;
      }

      let previewCount: number | null = null;
      let previewRawCount: number | null = null;
      let previewUntaggedCount = 0;
      let previewUnavailable = false;
      let resolvedTargetUrl = targetUrl;
      if (!skipLivePreview) {
        type SourcePreviewResponse = {
          count: number;
          raw_count?: number;
          untagged_count?: number;
          url?: string;
          sample?: Array<{ title?: unknown; author?: unknown }>;
        };
        const fetchPreview = () =>
          engine<SourcePreviewResponse>(
            "/api/sources/preview",
            {
              method: "POST",
              body: JSON.stringify({
                url: targetUrl,
                filters,
                ...(sourceLifecycle === "one_time"
                  ? { lifecycle: sourceLifecycle }
                  : {}),
              }),
            },
          );
        let preview: SourcePreviewResponse | null = null;
        if (intent === "save" && !urlChanged) {
          try {
            preview = await fetchPreview();
          } catch {
            previewUnavailable = true;
          }
        } else {
          preview = await fetchPreview();
        }

        if (preview) {
          if (typeof preview.url === "string" && preview.url.trim()) {
            resolvedTargetUrl = preview.url.trim();
          }
          previewCount = preview.count;
          previewUntaggedCount =
            typeof preview.untagged_count === "number"
              ? preview.untagged_count
              : 0;
          previewRawCount =
            typeof preview.raw_count === "number"
              ? preview.raw_count
              : preview.count + previewUntaggedCount;

          if (intent === "preview") {
            const sample = Array.isArray(preview.sample)
              ? preview.sample
                  .slice(0, 5)
                  .flatMap((item) => {
                    const title =
                      typeof item?.title === "string"
                        ? item.title.replace(/\s+/g, " ").trim().slice(0, 300)
                        : "";
                    if (!title) return [];
                    const rawAuthor =
                      typeof item?.author === "string"
                        ? item.author.replace(/\s+/g, " ").trim().slice(0, 200)
                        : "";
                    const author = ["unknown", "unknown author"].includes(
                      rawAuthor.toLowerCase(),
                    )
                      ? ""
                      : rawAuthor;
                    return [{ title, author }];
                  })
              : [];
            const messageText =
              hasIncludeGenres && previewUntaggedCount > 0 && previewRawCount > 0
                ? previewCount === 0
                  ? `Preview matched 0 of ${previewRawCount} book${previewRawCount === 1 ? "" : "s"} directly; ${previewUntaggedCount} untagged book${previewUntaggedCount === 1 ? "" : "s"} will be verified in catalog audits.`
                  : `Preview matched ${previewCount} of ${previewRawCount} book${previewRawCount === 1 ? "" : "s"} (${previewUntaggedCount} untagged queued for catalog verification).`
                : previewCount === 0
                  ? previewRawCount > 0
                    ? `Preview found ${previewRawCount} book${previewRawCount === 1 ? "" : "s"}, but 0 matched these filters.`
                    : "Preview found 0 recognizable books at that URL."
                  : `Preview matched ${previewCount} of ${previewRawCount} book${previewRawCount === 1 ? "" : "s"}.`;
            return {
              message: messageText,
              sourcePreview: {
                id: id.data,
                url: resolvedTargetUrl,
                count: previewCount,
                rawCount: previewRawCount,
                untaggedCount: previewUntaggedCount,
                includeGenres: includeGenresRaw,
                excludeGenres: excludeGenresRaw,
                ...(sample.length ? { sample } : {}),
              },
            };
          }

          if (previewRawCount === 0 && urlChanged) {
            return fail(400, {
              message: "No recognizable books were found at that URL.",
            });
          }

          const hasDeferredUntagged =
            hasIncludeGenres && previewUntaggedCount > 0 && previewRawCount > 0;
          if (
            hasFilters &&
            previewRawCount > 0 &&
            previewCount === 0 &&
            !hasDeferredUntagged &&
            !confirmZeroMatch
          ) {
            const warningMessage = `0 of ${previewRawCount} book${previewRawCount === 1 ? "" : "s"} in this feed matched these filters. Confirm to save anyway (existing candidates will be kept).`;
            return fail(400, {
              message: warningMessage,
              zeroMatchConfirm: {
                id: id.data,
                url: submittedUrlRaw || resolvedTargetUrl,
                rawCount: previewRawCount,
                includeGenres: includeGenresRaw,
                excludeGenres: excludeGenresRaw,
              },
            });
          }
        }
      }

      const updatePayload: {
        url?: string;
        filters: SourceFilters;
      } = { filters };
      if (!isPastedSource && urlChanged) {
        updatePayload.url = resolvedTargetUrl;
      }
      const updated = await engine<{
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
        candidate_eligibility?: unknown;
      }>(
        `/api/sources/${id.data}`,
        {
          method: "PUT",
          body: JSON.stringify(updatePayload),
        },
      );
      const candidateEligibility = toCandidateEligibilityDelta(
        updated?.candidate_eligibility,
      );
      const sourceDelta = {
        ...(updated?.source
          ? { sourceUpsert: toPageSource(updated.source) }
          : {
              sourcePatch: {
                id: id.data,
                filters,
                ...(updatePayload.url ? { url: updatePayload.url } : {}),
                ...(isPastedSource
                  ? {}
                  : { last_scanned_at: null, last_attempted_at: null }),
              },
            }),
        ...(candidateEligibility ? { candidateEligibility } : {}),
      };
      const scanSuffix = isPastedSource
        ? "."
        : !("job_id" in updated) || Boolean(updated.job_id)
          ? "; a fresh scan is queued."
          : ".";
      const matchSummary =
        previewCount === null
          ? null
          : hasIncludeGenres && previewUntaggedCount > 0
            ? previewCount > 0
              ? `${previewCount} book${previewCount === 1 ? "" : "s"} matched, ${previewUntaggedCount} untagged queued for catalog verification`
              : `${previewUntaggedCount} untagged book${previewUntaggedCount === 1 ? "" : "s"} queued for catalog verification`
            : `${previewCount} book${previewCount === 1 ? "" : "s"} matched`;
      if (updatePayload.url) {
        return withQueuedJobId(
          {
            message:
              matchSummary === null
                ? `Source URL and filters updated${scanSuffix}`
                : `Source updated (${matchSummary})${scanSuffix}`,
            delta: sourceDelta,
          },
          updated?.job_id,
        );
      }
      if (
        hasFilters &&
        (previewRawCount ?? 0) > 0 &&
        previewCount === 0 &&
        !(hasIncludeGenres && previewUntaggedCount > 0)
      ) {
        return withQueuedJobId(
          {
            message: `Zero-match source filters confirmed and saved${scanSuffix}`,
            delta: sourceDelta,
          },
          updated?.job_id,
        );
      }
      return withQueuedJobId(
        {
          message:
            matchSummary === null
              ? previewUnavailable
                ? `Source filters updated (live preview unavailable)${scanSuffix}`
                : `Source filters updated${scanSuffix}`
              : `Source filters updated (${matchSummary})${scanSuffix}`,
          delta: sourceDelta,
        },
        updated?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  switchSourceLifecycle: async ({ request }) => {
    const data = await request.formData();
    return updateSourceLifecycle(data.get("id"), data.get("lifecycle"));
  },
  switchSourceToOneTime: async ({ request }) =>
    updateSourceLifecycle((await request.formData()).get("id"), "one_time"),
  refreshSource: async ({ request }) => {
    const id = idSchema.safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid source." });
    try {
      const refreshed = await engine<{
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
      }>(`/api/sources/${id.data}/refresh`, {
        method: "POST",
        body: "{}",
      });
      return withQueuedJobId(
        {
          message: "Source refresh queued.",
          delta: refreshed?.source
            ? { sourceUpsert: toPageSource(refreshed.source) }
            : { sourcePatch: { id: id.data } },
        },
        refreshed?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  switchSourceToPermanent: async ({ request }) => {
    const id = idSchema.safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid source." });
    try {
      const updated = await engine<{
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
        candidate_eligibility?: unknown;
      }>(
        `/api/sources/${id.data}`,
        {
          method: "PUT",
          body: JSON.stringify({ lifecycle: "permanent" }),
        },
      );
      const candidateEligibility = toCandidateEligibilityDelta(
        updated?.candidate_eligibility,
      );
      const scanSuffix =
        !("job_id" in updated) || Boolean(updated.job_id)
          ? "; a fresh scan is queued."
          : ".";
      return withQueuedJobId(
        {
          message: `Source changed to a permanent feed${scanSuffix}`,
          delta: {
            ...(updated?.source
              ? { sourceUpsert: toPageSource(updated.source) }
              : { sourcePatch: { id: id.data, lifecycle: "permanent" as const } }),
            ...(candidateEligibility ? { candidateEligibility } : {}),
          },
        },
        updated?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  toggleSource: async ({ request }) => {
    const id = idSchema.safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid source." });
    try {
      const toggled = await engine<{
        id?: number;
        enabled?: number;
        demoted_candidates?: number;
        affected_recommended?: number;
        purged_demo?: number;
        job_id?: string | number | null;
        source?: Overview["sources"][number] | null;
        candidate_eligibility?: unknown;
      }>(`/api/sources/${id.data}/toggle`, {
        method: "PUT",
        body: "{}",
      });
      const candidateEligibility = toCandidateEligibilityDelta(
        toggled?.candidate_eligibility,
      );
      const hasEnabled = typeof toggled?.enabled === "number";
      const enabledNum = hasEnabled ? Number(Boolean(toggled.enabled)) : undefined;
      const reloadWorkspace = hasEnabled
        ? !enabledNum &&
          ((toggled.demoted_candidates ?? 0) > 0 ||
            (toggled.affected_recommended ?? 0) > 0 ||
            (toggled.purged_demo ?? 0) > 0)
        : undefined;
      return withQueuedJobId(
        {
          message: "Source preference updated.",
          ...(reloadWorkspace !== undefined ? { reloadWorkspace } : {}),
          ...(hasEnabled || toggled?.source || candidateEligibility
            ? {
                delta: {
                  ...(toggled?.source && !toggled.source.is_default
                    ? { sourceUpsert: toPageSource(toggled.source) }
                    : enabledNum !== undefined
                      ? { sourcePatch: { id: id.data, enabled: enabledNum } }
                      : {}),
                  ...(enabledNum !== undefined
                    ? {
                        sourceToggle: {
                          id: id.data,
                          enabled: enabledNum,
                          isDefault: false,
                          demotedCandidates: toggled?.demoted_candidates ?? 0,
                          affectedRecommended: toggled?.affected_recommended ?? 0,
                          purgedDemo: toggled?.purged_demo ?? 0,
                        },
                      }
                    : {}),
                  ...(candidateEligibility ? { candidateEligibility } : {}),
                },
              }
            : {}),
        },
        toggled?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  bulkToggleSources: async ({ request }) => {
    const formData = await request.formData();
    const rawEnabled = String(formData.get("enabled") ?? "").trim().toLowerCase();
    let enabled: boolean;
    if (rawEnabled === "1" || rawEnabled === "true") {
      enabled = true;
    } else if (rawEnabled === "0" || rawEnabled === "false") {
      enabled = false;
    } else {
      return fail(400, { message: "Invalid bulk source action." });
    }

    const rawIdValues: string[] = [];
    const csvIds = formData.get("sourceIds");
    if (typeof csvIds === "string" && csvIds.trim()) {
      rawIdValues.push(...csvIds.split(","));
    }
    for (const entry of formData.getAll("sourceId")) {
      if (typeof entry === "string" && entry.trim()) {
        rawIdValues.push(entry);
      }
    }
    const sourceIds: number[] = [];
    const seen = new Set<number>();
    for (const raw of rawIdValues) {
      const parsed = idSchema.safeParse(raw.trim());
      if (!parsed.success) {
        return fail(400, { message: "Invalid source selection." });
      }
      if (!seen.has(parsed.data)) {
        seen.add(parsed.data);
        sourceIds.push(parsed.data);
      }
    }
    if (sourceIds.length === 0) {
      return fail(400, { message: "Select at least one custom source." });
    }
    if (sourceIds.length > BULK_SOURCE_TOGGLE_MAX_IDS) {
      return fail(400, {
        message: `Select at most ${BULK_SOURCE_TOGGLE_MAX_IDS} sources at a time.`,
      });
    }

    try {
      const toggled = await engine<{
        enabled?: number;
        updated_ids?: number[];
        updated_count?: number;
        unchanged_count?: number;
        demoted_candidates?: number;
        affected_recommended?: number;
        purged_demo?: number;
        job_id?: string | number | null;
        sources?: Array<Overview["sources"][number]>;
        candidate_eligibility?: unknown;
      }>("/api/sources/bulk-toggle", {
        method: "PUT",
        body: JSON.stringify({ source_ids: sourceIds, enabled }),
      });

      const updatedIds = Array.isArray(toggled?.updated_ids)
        ? toggled.updated_ids.map((id) => Number(id)).filter((id) => Number.isInteger(id) && id > 0)
        : [];
      const updatedCount = Math.max(0, Number(toggled?.updated_count ?? updatedIds.length));
      const enabledNum = Number(Boolean(toggled?.enabled ?? enabled));
      const candidateEligibility = toCandidateEligibilityDelta(
        toggled?.candidate_eligibility,
      );
      const sourceUpserts = Array.isArray(toggled?.sources)
        ? toggled.sources
            .filter((source) => !source.is_default)
            .map((source) => toPageSource(source))
        : [];
      const demotedCandidates = Math.max(0, Number(toggled?.demoted_candidates ?? 0));
      const affectedRecommended = Math.max(0, Number(toggled?.affected_recommended ?? 0));
      const purgedDemo = Math.max(0, Number(toggled?.purged_demo ?? 0));
      const sourceToggles = updatedIds.map((id, index) => ({
        id,
        enabled: enabledNum,
        isDefault: false,
        demotedCandidates: index === 0 ? demotedCandidates : 0,
        affectedRecommended: index === 0 ? affectedRecommended : 0,
        purgedDemo: index === 0 ? purgedDemo : 0,
      }));
      const reloadWorkspace =
        !enabledNum &&
        (demotedCandidates > 0 || affectedRecommended > 0 || purgedDemo > 0);
      const summary =
        updatedCount === 0
          ? enabled
            ? "Selected sources are already active."
            : "Selected sources are already paused."
          : enabled
            ? `Resumed ${updatedCount} source${updatedCount === 1 ? "" : "s"}${toggled?.job_id ? "; background refresh queued." : "."}`
            : `Paused ${updatedCount} source${updatedCount === 1 ? "" : "s"}.`;
      const hasDelta =
        sourceUpserts.length > 0 ||
        sourceToggles.length > 0 ||
        Boolean(candidateEligibility);

      return withQueuedJobId(
        {
          message: summary,
          ...(reloadWorkspace ? { reloadWorkspace } : {}),
          bulkSourceToggle: {
            enabled: Boolean(enabledNum),
            updatedCount,
          },
          ...(hasDelta
            ? {
                delta: {
                  ...(sourceUpserts.length > 0 ? { sourceUpserts } : {}),
                  ...(sourceToggles.length > 0 ? { sourceToggles } : {}),
                  ...(candidateEligibility ? { candidateEligibility } : {}),
                },
              }
            : {}),
        },
        toggled?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureSourceSchedule: async ({ request }) => {
    const interval = z
      .coerce
      .number()
      .int()
      .min(0)
      .max(720)
      .safeParse((await request.formData()).get("intervalHours"));
    if (!interval.success)
      return fail(400, { message: "Choose a valid source refresh cadence." });
    try {
      await engine("/api/sources/schedule", {
        method: "PUT",
        body: JSON.stringify({ interval_hours: interval.data }),
      });
      const delta = {
        profile: { source_sync_interval_hours: interval.data },
      };
      if (interval.data === 0)
        return {
          message: "Automatic permanent-source scanning paused.",
          delta,
        };
      const label = interval.data === 168
        ? "weekly"
        : interval.data === 24
          ? "daily (UTC)"
          : `every ${interval.data} hours`;
      return {
        message: `Permanent sources will be scanned ${label}.`,
        delta,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  toggleDefault: async () => {
    try {
      const toggled = await engine<{
        id?: number;
        enabled?: number;
        demoted_candidates?: number;
        affected_recommended?: number;
        purged_demo?: number;
        candidate_eligibility?: unknown;
        job_id?: string | number | null;
      }>("/api/sources/default/toggle", {
        method: "PUT",
        body: "{}",
      });
      const candidateEligibility = toCandidateEligibilityDelta(
        toggled?.candidate_eligibility,
      );
      const hasEnabled = typeof toggled?.enabled === "number";
      const enabledNum = hasEnabled ? Number(Boolean(toggled.enabled)) : undefined;
      const reloadWorkspace = hasEnabled
        ? !enabledNum &&
          ((toggled.demoted_candidates ?? 0) > 0 ||
            (toggled.affected_recommended ?? 0) > 0 ||
            (toggled.purged_demo ?? 0) > 0)
        : undefined;
      return withQueuedJobId(
        {
          message: "Upcoming-book source updated.",
          ...(reloadWorkspace !== undefined ? { reloadWorkspace } : {}),
          ...(enabledNum !== undefined || candidateEligibility
            ? {
                delta: {
                  ...(enabledNum !== undefined
                    ? {
                        profile: { default_source_enabled: enabledNum },
                        sourceToggle: {
                          id: toggled?.id ?? 0,
                          enabled: enabledNum,
                          isDefault: true,
                          demotedCandidates: toggled?.demoted_candidates ?? 0,
                          affectedRecommended: toggled?.affected_recommended ?? 0,
                          purgedDemo: toggled?.purged_demo ?? 0,
                        },
                      }
                    : {}),
                  ...(candidateEligibility ? { candidateEligibility } : {}),
                },
              }
            : {}),
        },
        toggled?.job_id,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  connectGoodreads: async ({ request }) => {
    const formData = await request.formData();
    const rawUrl = formData.get("url");
    if (typeof rawUrl !== "string")
      return fail(400, { message: "Enter a valid Goodreads RSS URL." });
    const value = rawUrl.trim();
    if (!value) {
      try {
        await engine("/api/settings/goodreads-rss", {
          method: "PUT",
          body: JSON.stringify({ url: "" }),
        });
        return {
          message: "Goodreads RSS feed removed; nightly sync is off.",
          reloadWorkspace: false,
          delta: {
            profile: {
              goodreads_url: "",
              goodreads_rss_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
            },
          },
        };
      } catch (error) {
        return fail(engineStatus(error), { message: message(error) });
      }
    }
    const url = urlSchema.safeParse(value);
    if (!url.success)
      return fail(400, { message: "Enter a valid Goodreads RSS URL." });
    try {
      await engine("/api/settings/goodreads-rss", {
        method: "PUT",
        body: JSON.stringify({ url: url.data }),
      });
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
    try {
      const result = await engine<{
        imported: number;
        shelves?: SyncedShelves;
        job_id?: string | number | null;
      }>("/api/import/goodreads/rss", {
        method: "POST",
        body: JSON.stringify({ url: url.data }),
      });
      const noun = result.imported === 1 ? "book" : "books";
      const shelfSummary = formatSyncedShelvesSummary(result.shelves);
      const syncMessage = shelfSummary
        ? result.imported === 0
          ? `Saved and synced ${shelfSummary} from Goodreads. Automatic sync runs nightly at 02:00 UTC.`
          : `Saved and synced ${result.imported} ${noun} and ${shelfSummary} from Goodreads. Automatic sync runs nightly at 02:00 UTC.`
        : `Saved and synced ${result.imported} ${noun} from Goodreads. Automatic sync runs nightly at 02:00 UTC.`;
      return withQueuedJobId(
        {
          message: syncMessage,
          reloadWorkspace: true,
        },
        result.job_id,
      );
    } catch (error) {
      return fail(502, {
        message: `The feed was saved for nightly sync, but this sync failed: ${message(error)}`,
        delta: {
          profile: {
            goodreads_url: url.data,
            goodreads_rss_url: url.data,
            goodreads_rss_last_status: "failed",
            goodreads_rss_last_error: message(error),
          },
        },
      });
    }
  },
  disconnectGoodreads: async () => {
    try {
      await engine("/api/settings/goodreads-rss", {
        method: "PUT",
        body: JSON.stringify({ url: "" }),
      });
      return {
        message: "Goodreads RSS feed removed; nightly sync is off.",
        reloadWorkspace: false,
        delta: {
          profile: {
            goodreads_url: "",
            goodreads_rss_url: "",
            goodreads_rss_last_sync_at: "",
            goodreads_rss_last_status: "",
            goodreads_rss_last_attempt_at: "",
            goodreads_rss_last_error: "",
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  previewCsv: async ({ request }) => {
    return handleCsvPreview(request);
  },
  importCsv: async ({ request }) => {
    return handleCsvImport(request);
  },
  importGoodreadsCsv: async ({ request }) => {
    return handleCsvImport(request);
  },
  configureLibrar: async ({ request }) => {
    const data = await request.formData();
    const url = urlSchema.safeParse(data.get("url"));
    const key = z
      .string()
      .trim()
      .min(4)
      .or(z.literal(""))
      .safeParse(data.get("apiKey"));
    const mediaType = z
      .enum(["ebook", "audiobook"])
      .safeParse(data.get("mediaType"));
    if (!url.success || !key.success || !mediaType.success)
      return fail(400, {
        message: "Enter a valid Librarr URL, API key, and media type.",
      });
    try {
      const saved = await engine<{
        settings?: {
          librarr_url?: string;
          librarr_api_key_set?: boolean;
          librarr_media_type?: "ebook" | "audiobook";
          librarr_delivery_last_status?: string;
          librarr_delivery_last_attempt_at?: string;
          librarr_delivery_last_success_at?: string;
          librarr_delivery_last_error?: string;
          librarr_delivery_failure_count?: number;
          librarr_delivery_next_retry_at?: string;
        };
      }>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          librarr_url: url.data,
          librarr_api_key: key.data,
          librarr_media_type: mediaType.data,
        }),
      });
      const resolvedUrl = saved?.settings?.librarr_url ?? url.data;
      const resolvedMediaType =
        saved?.settings?.librarr_media_type ?? mediaType.data;
      const apiKeySet =
        typeof saved?.settings?.librarr_api_key_set === "boolean"
          ? saved.settings.librarr_api_key_set
          : key.data
            ? true
            : undefined;
      const deliveryDelta =
        typeof saved?.settings?.librarr_delivery_last_status === "string"
          ? {
              librarr_delivery_last_status:
                saved.settings.librarr_delivery_last_status,
              librarr_delivery_last_attempt_at:
                saved.settings.librarr_delivery_last_attempt_at ?? "",
              librarr_delivery_last_success_at:
                saved.settings.librarr_delivery_last_success_at ?? "",
              librarr_delivery_last_error:
                saved.settings.librarr_delivery_last_error ?? "",
              librarr_delivery_failure_count:
                saved.settings.librarr_delivery_failure_count ?? 0,
              librarr_delivery_next_retry_at:
                saved.settings.librarr_delivery_next_retry_at ?? "",
            }
          : {};
      return {
        message: `Librarr connection saved for ${mediaType.data === "ebook" ? "ebooks" : "audiobooks"}.`,
        delta: {
          profile: {
            librarr_url: resolvedUrl,
            librar_url: resolvedUrl,
            librarr_media_type: resolvedMediaType,
            ...(apiKeySet !== undefined
              ? {
                  librarr_api_key_set: apiKeySet,
                  librar_connected: apiKeySet ? 1 : 0,
                }
              : {}),
            ...deliveryDelta,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureExternalLinks: async ({ request }) => {
    const data = await request.formData();
    const operation = String(data.get("operation") ?? "")
      .trim()
      .toLowerCase();

    if (operation === "add") {
      const rawLabel = data.get("label");
      const rawUrl = data.get("urlTemplate") ?? data.get("url_template");
      const submittedLabel = typeof rawLabel === "string" ? rawLabel : "";
      const submittedUrl = typeof rawUrl === "string" ? rawUrl : "";
      const check = validateExternalLinkTemplate(submittedLabel, submittedUrl);
      if (!check.ok) {
        return fail(400, {
          message: check.error,
          externalLinkFormError: check.error,
          externalLinkLabel: submittedLabel,
          externalLinkUrl: submittedUrl,
        });
      }
      try {
        const saved = await engine<{
          template?: ExternalLinkTemplate | null;
          external_link_templates?: ExternalLinkTemplate[];
        }>("/api/settings/external-links", {
          method: "POST",
          body: JSON.stringify({
            operation: "add",
            label: check.label,
            url_template: check.url_template,
          }),
        });
        const templates = normalizeExternalLinkTemplates(
          saved?.external_link_templates ?? [],
        );
        const addedLabel = saved?.template?.label ?? check.label;
        return {
          message: `Added ${addedLabel} lookup link.`,
          delta: {
            profile: {
              external_link_templates: templates,
            },
          },
        };
      } catch (error) {
        const errMessage = message(error);
        return fail(engineStatus(error), {
          message: errMessage,
          externalLinkFormError: errMessage,
          externalLinkLabel: submittedLabel,
          externalLinkUrl: submittedUrl,
        });
      }
    }

    if (operation === "toggle" || operation === "delete") {
      const templateId = String(
        data.get("id") ?? data.get("templateId") ?? "",
      ).trim();
      if (!templateId) {
        return fail(400, {
          message: "External link template ID is required.",
        });
      }
      const payload: Record<string, unknown> = {
        operation,
        id: templateId,
      };
      if (operation === "toggle") {
        const rawEnabled = data.get("enabled");
        if (typeof rawEnabled === "string") {
          const normalizedEnabled = rawEnabled.trim().toLowerCase();
          if (normalizedEnabled === "true") {
            payload.enabled = true;
          } else if (normalizedEnabled === "false") {
            payload.enabled = false;
          }
        }
      }
      try {
        const saved = await engine<{
          template?: ExternalLinkTemplate | null;
          external_link_templates?: ExternalLinkTemplate[];
        }>("/api/settings/external-links", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        const templates = normalizeExternalLinkTemplates(
          saved?.external_link_templates ?? [],
        );
        const affected = saved?.template;
        const feedback =
          operation === "toggle"
            ? affected
              ? `${affected.enabled ? "Enabled" : "Disabled"} ${affected.label}.`
              : "External library links updated."
            : affected
              ? `Deleted ${affected.label}.`
              : templates.length === 0
                ? "External library links cleared."
                : "External library links updated.";
        return {
          message: feedback,
          delta: {
            profile: {
              external_link_templates: templates,
            },
          },
        };
      } catch (error) {
        return fail(engineStatus(error), { message: message(error) });
      }
    }

    return fail(400, {
      message: "Choose a valid external link action (add, toggle, or delete).",
    });
  },
  saveFilterPreset: async ({ request }) => {
    const data = await request.formData();
    const rawName = data.get("name");
    const rawView = data.get("view");
    const rawFilters = data.get("filters");
    const submittedName = typeof rawName === "string" ? rawName : "";
    let parsedFilters: unknown = {};
    if (typeof rawFilters === "string" && rawFilters.trim()) {
      try {
        parsedFilters = JSON.parse(rawFilters);
      } catch {
        return fail(400, {
          message: "Saved view filters are invalid.",
          filterPresetFormError: "Saved view filters are invalid.",
          filterPresetName: submittedName,
        });
      }
    }
    const check = validateNewFilterPreset({
      name: submittedName,
      view: rawView,
      filters: parsedFilters,
    });
    if (!check.ok) {
      return fail(400, {
        message: check.error,
        filterPresetFormError: check.error,
        filterPresetName: submittedName,
      });
    }
    try {
      const saved = await engine<{
        preset?: SavedFilterPreset | null;
        saved_filter_presets?: SavedFilterPreset[];
      }>("/api/settings/filter-presets", {
        method: "POST",
        body: JSON.stringify({
          operation: "add",
          name: check.name,
          view: check.view,
          filters: check.filters,
        }),
      });
      const presets = normalizeSavedFilterPresets(
        saved?.saved_filter_presets ?? [],
      );
      const addedName = saved?.preset?.name ?? check.name;
      return {
        message: `Saved view "${addedName}".`,
        delta: {
          profile: {
            saved_filter_presets: presets,
          },
        },
      };
    } catch (error) {
      const errMessage = message(error);
      return fail(engineStatus(error), {
        message: errMessage,
        filterPresetFormError: errMessage,
        filterPresetName: submittedName,
      });
    }
  },
  updateFilterPreset: async ({ request }) => {
    const data = await request.formData();
    const presetId = String(
      data.get("id") ?? data.get("presetId") ?? "",
    ).trim();
    const rawName = data.get("name");
    const rawView = data.get("view");
    const rawFilters = data.get("filters");
    const submittedName = typeof rawName === "string" ? rawName : "";
    let parsedFilters: unknown = undefined;
    if (typeof rawFilters === "string" && rawFilters.trim()) {
      try {
        parsedFilters = JSON.parse(rawFilters);
      } catch {
        return fail(400, {
          message: "Saved view filters are invalid.",
          filterPresetFormError: "Saved view filters are invalid.",
          filterPresetName: submittedName,
        });
      }
    }
    const check = validateUpdatedFilterPreset({
      id: presetId,
      name: submittedName,
      view: rawView,
      filters: parsedFilters ?? {},
    });
    if (!check.ok) {
      return fail(400, {
        message: check.error,
        filterPresetFormError: check.error,
        filterPresetName: submittedName,
      });
    }
    try {
      const saved = await engine<{
        preset?: SavedFilterPreset | null;
        saved_filter_presets?: SavedFilterPreset[];
      }>("/api/settings/filter-presets", {
        method: "POST",
        body: JSON.stringify({
          operation: "update",
          id: presetId,
          name: check.name,
          view: check.view,
          ...(parsedFilters !== undefined ? { filters: check.filters } : {}),
        }),
      });
      const presets = normalizeSavedFilterPresets(
        saved?.saved_filter_presets ?? [],
      );
      const updatedName = saved?.preset?.name ?? check.name;
      return {
        message: `Updated saved view "${updatedName}".`,
        delta: {
          profile: {
            saved_filter_presets: presets,
          },
        },
      };
    } catch (error) {
      const errMessage = message(error);
      return fail(engineStatus(error), {
        message: errMessage,
        filterPresetFormError: errMessage,
        filterPresetName: submittedName,
      });
    }
  },
  deleteFilterPreset: async ({ request }) => {
    const data = await request.formData();
    const presetId = String(
      data.get("id") ?? data.get("presetId") ?? "",
    ).trim();
    if (!presetId) {
      return fail(400, {
        message: "Saved view ID is required.",
      });
    }
    try {
      const saved = await engine<{
        preset?: SavedFilterPreset | null;
        saved_filter_presets?: SavedFilterPreset[];
      }>("/api/settings/filter-presets", {
        method: "POST",
        body: JSON.stringify({
          operation: "delete",
          id: presetId,
        }),
      });
      const presets = normalizeSavedFilterPresets(
        saved?.saved_filter_presets ?? [],
      );
      const removed = saved?.preset;
      return {
        message: removed
          ? `Removed saved view "${removed.name}".`
          : "Saved views updated.",
        delta: {
          profile: {
            saved_filter_presets: presets,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  saveReadingGoal: async ({ request }) => {
    const data = await request.formData();
    const rawYear = String(data.get("year") ?? "").trim();
    const rawBooks = String(data.get("books_target") ?? "").trim();
    const rawPages = String(data.get("pages_target") ?? "").trim();
    const rawHours = String(data.get("hours_target") ?? "").trim();
    const clearValue = String(data.get("clear") ?? "").trim().toLowerCase();
    const clear = clearValue === "1" || clearValue === "true";

    const check = validateReadingGoalInput({
      year: rawYear,
      booksTarget: rawBooks,
      pagesTarget: rawPages,
      hoursTarget: rawHours,
      clear,
    });
    if (!check.ok) {
      return fail(400, {
        message: check.error,
        readingGoalFormError: check.error,
      });
    }
    try {
      const saved = await engine<{
        year?: string;
        goal?: ReadingGoal | null;
        reading_goals?: ReadingGoalsMap;
      }>("/api/settings/reading-goals", {
        method: "PUT",
        body: JSON.stringify({
          year: check.year,
          books_target: check.books_target,
          pages_target: check.pages_target,
          hours_target: check.hours_target ?? null,
          clear: check.clear,
        }),
      });
      const readingGoals = normalizeReadingGoals(saved?.reading_goals ?? {});
      return {
        message: check.clear
          ? `Cleared ${check.year} reading goal.`
          : `Saved ${check.year} reading goal.`,
        delta: {
          profile: {
            reading_goals: readingGoals,
          },
        },
      };
    } catch (error) {
      const errMessage = message(error);
      return fail(engineStatus(error), {
        message: errMessage,
        readingGoalFormError: errMessage,
      });
    }
  },
  createReadingChallenge: async ({ request }) => {
    const data = await request.formData();
    const check = validateChallengeInput({
      title: String(data.get("title") ?? ""),
      year: String(data.get("year") ?? ""),
      description: String(data.get("description") ?? ""),
    });
    if (!check.ok) {
      return fail(400, { message: check.error, challengeFormError: check.error });
    }
    const layoutCheck = validateChallengeLayoutInput({
      layoutMode: data.has("layout_mode") ? String(data.get("layout_mode") ?? "") : "list",
      gridSize: data.has("grid_size") ? String(data.get("grid_size") ?? "") : undefined,
      freeCenter: data.has("free_center") ? String(data.get("free_center") ?? "") : false,
    });
    if (!layoutCheck.ok) {
      return fail(400, {
        message: layoutCheck.error,
        challengeFormError: layoutCheck.error,
      });
    }
    const rawInitialPrompts = String(data.get("prompts") ?? "");
    const initialPrompts = rawInitialPrompts
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    try {
      const saved = await engine<{
        challenge?: { title?: string };
        challenges?: unknown;
        shortlist_books?: unknown;
      }>("/api/challenges", {
        method: "POST",
        body: JSON.stringify({
          title: check.title,
          year: check.year,
          description: check.description,
          layout_mode: layoutCheck.layout_mode,
          ...(layoutCheck.layout_mode === "bingo"
            ? {
                grid_size: layoutCheck.grid_size,
                free_center: layoutCheck.free_center,
              }
            : {}),
          ...(initialPrompts.length > 0 ? { prompts: initialPrompts } : {}),
        }),
      });
      return {
        message: `Created reading challenge "${saved?.challenge?.title ?? check.title}".`,
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      const errMessage = message(error);
      return fail(engineStatus(error), {
        message: errMessage,
        challengeFormError: errMessage,
      });
    }
  },
  updateReadingChallenge: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    if (!challengeId.success) {
      return fail(400, { message: "Choose a valid reading challenge." });
    }
    const payload: Record<string, unknown> = {};
    if (data.has("title") || data.has("year") || data.has("description")) {
      const check = validateChallengeInput({
        title: String(data.get("title") ?? ""),
        year: data.has("year") ? String(data.get("year") ?? "") : undefined,
        description: data.has("description")
          ? String(data.get("description") ?? "")
          : undefined,
      });
      if (!check.ok) {
        return fail(400, { message: check.error });
      }
      payload.title = check.title;
      if (data.has("year")) payload.year = check.year;
      if (data.has("description")) payload.description = check.description;
    }
    if (data.has("archived")) {
      const rawArchived = String(data.get("archived") ?? "").trim().toLowerCase();
      payload.archived = rawArchived === "1" || rawArchived === "true";
    }
    try {
      const saved = await engine<{
        challenge?: { title?: string; archived?: boolean };
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      const label = saved?.challenge?.title ?? "Reading challenge";
      const msg =
        "archived" in payload
          ? payload.archived
            ? `Archived "${label}".`
            : `Restored "${label}".`
          : `Updated "${label}".`;
      return {
        message: msg,
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  deleteReadingChallenge: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    if (!challengeId.success) {
      return fail(400, { message: "Choose a valid reading challenge." });
    }
    try {
      const saved = await engine<{
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}`, {
        method: "DELETE",
      });
      return {
        message: "Deleted reading challenge.",
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  addChallengePrompt: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    const titleCheck = validatePromptTitleInput(String(data.get("title") ?? ""));
    if (!challengeId.success) {
      return fail(400, { message: "Choose a valid reading challenge." });
    }
    if (!titleCheck.ok) {
      return fail(400, { message: titleCheck.error });
    }
    const payload: Record<string, unknown> = { title: titleCheck.title };
    for (const field of [
      "target_title",
      "target_author",
      "target_isbn",
      "target_work_id",
    ] as const) {
      if (data.has(field)) {
        const value = String(data.get(field) ?? "").trim();
        if (value) payload[field] = value;
      }
    }
    try {
      const saved = await engine<{
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}/prompts`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      return {
        message: `Added prompt "${titleCheck.title}".`,
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  updateChallengePrompt: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    const promptId = idSchema.safeParse(data.get("prompt_id"));
    if (!challengeId.success || !promptId.success) {
      return fail(400, { message: "Choose a valid challenge prompt." });
    }
    const payload: Record<string, unknown> = {};
    if (data.has("title")) {
      const titleCheck = validatePromptTitleInput(String(data.get("title") ?? ""));
      if (!titleCheck.ok) {
        return fail(400, { message: titleCheck.error });
      }
      payload.title = titleCheck.title;
    }
    if (data.has("candidate_id")) {
      const rawCandidateId = String(data.get("candidate_id") ?? "").trim();
      if (!rawCandidateId) {
        payload.candidate_id = null;
      } else {
        const parsed = idSchema.safeParse(rawCandidateId);
        if (!parsed.success) {
          return fail(400, { message: "Choose a valid shortlisted book." });
        }
        payload.candidate_id = parsed.data;
      }
    }
    if (data.has("read_id")) {
      const rawReadId = String(data.get("read_id") ?? "").trim();
      if (!rawReadId) {
        payload.read_id = null;
      } else {
        const parsed = idSchema.safeParse(rawReadId);
        if (!parsed.success) {
          return fail(400, { message: "Choose a valid read book." });
        }
        payload.read_id = parsed.data;
      }
    }
    if (data.has("is_free_space")) {
      const rawFree = String(data.get("is_free_space") ?? "").trim().toLowerCase();
      payload.is_free_space = rawFree === "1" || rawFree === "true" || rawFree === "on";
    }
    for (const field of [
      "target_title",
      "target_author",
      "target_isbn",
      "target_work_id",
    ] as const) {
      if (data.has(field)) {
        const value = String(data.get(field) ?? "").trim();
        payload[field] = value || null;
      }
    }
    try {
      const saved = await engine<{
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}/prompts/${promptId.data}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      const msg =
        payload.read_id != null
          ? "Assigned read book to challenge prompt."
          : payload.candidate_id != null
            ? "Planned shortlisted book for challenge prompt."
            : "read_id" in payload && payload.read_id === null
              ? "Cleared completed book from prompt."
              : "candidate_id" in payload && payload.candidate_id === null
                ? "Cleared planned book from prompt."
                : "Updated challenge prompt.";
      return {
        message: msg,
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  reorderChallengePrompts: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    const rawPromptIds = String(data.get("prompt_ids") ?? "").trim();
    if (!challengeId.success || !rawPromptIds) {
      return fail(400, { message: "Invalid prompt order." });
    }
    const promptIds = rawPromptIds
      .split(",")
      .map((part) => Number(part.trim()))
      .filter((num) => Number.isSafeInteger(num) && num > 0);
    if (promptIds.length === 0) {
      return fail(400, { message: "Invalid prompt order." });
    }
    try {
      const saved = await engine<{
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}/prompts/reorder`, {
        method: "PUT",
        body: JSON.stringify({ prompt_ids: promptIds }),
      });
      return {
        message: "Updated prompt order.",
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  deleteChallengePrompt: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    const promptId = idSchema.safeParse(data.get("prompt_id"));
    if (!challengeId.success || !promptId.success) {
      return fail(400, { message: "Choose a valid challenge prompt." });
    }
    try {
      const saved = await engine<{
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(`/api/challenges/${challengeId.data}/prompts/${promptId.data}`, {
        method: "DELETE",
      });
      return {
        message: "Removed challenge prompt.",
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  shortlistChallengePrompt: async ({ request }) => {
    const data = await request.formData();
    const challengeId = idSchema.safeParse(data.get("challenge_id"));
    const promptId = idSchema.safeParse(data.get("prompt_id"));
    if (!challengeId.success || !promptId.success) {
      return fail(400, { message: "Choose a valid checklist item." });
    }
    try {
      const saved = await engine<{
        prompt?: { title?: string; target_title?: string | null };
        already_shortlisted?: boolean;
        challenges?: unknown;
        shortlist_books?: unknown;
      }>(
        `/api/challenges/${challengeId.data}/prompts/${promptId.data}/shortlist`,
        {
          method: "POST",
        },
      );
      const bookLabel =
        saved?.prompt?.target_title || saved?.prompt?.title || "Book";
      return {
        message: saved?.already_shortlisted
          ? `Linked "${bookLabel}" from Shortlist.`
          : `Added "${bookLabel}" to Shortlist.`,
        delta: {
          readingChallenges: normalizeReadingChallenges(saved?.challenges ?? []),
          challengeShortlistBooks: normalizeChallengeShortlistOptions(
            saved?.shortlist_books ?? [],
          ),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  testLibrar: async ({ request }) => {
    const data = await request.formData();
    const url = urlSchema.safeParse(data.get("url"));
    const key = z
      .string()
      .trim()
      .min(4)
      .or(z.literal(""))
      .safeParse(data.get("apiKey"));
    const mediaType = z
      .enum(["ebook", "audiobook"])
      .safeParse(data.get("mediaType"));
    if (!url.success || !key.success || !mediaType.success) {
      return fail(400, {
        message: "Enter a valid Librarr URL, API key, and media type.",
      });
    }
    try {
      const result = await engine<{
        ok: boolean;
        checked?: boolean;
        media_type?: "ebook" | "audiobook";
        latency_ms?: number;
        cleared_delivery_error?: boolean;
      }>(
        "/api/settings/librarr/test",
        {
          method: "POST",
          body: JSON.stringify({
            url: url.data,
            api_key: key.data || null,
            media_type: mediaType.data,
          }),
          ...(request.signal ? { signal: request.signal } : {}),
        },
        30_000,
      );
      const formatLabel =
        (result.media_type ?? mediaType.data) === "ebook"
          ? "ebook"
          : "audiobook";
      const metaParts = [formatLabel];
      if (typeof result.latency_ms === "number" && result.latency_ms >= 0) {
        metaParts.push(`${result.latency_ms} ms`);
      }
      return {
        message: `Librarr connection verified (${metaParts.join(" · ")}).`,
        ...(result.cleared_delivery_error
          ? {
              delta: {
                profile: {
                  librarr_delivery_last_status: "",
                  librarr_delivery_last_error: "",
                  librarr_delivery_failure_count: 0,
                  librarr_delivery_next_retry_at: "",
                },
              },
            }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  disconnectLibrar: async () => {
    try {
      const saved = await engine<{
        settings?: {
          librarr_delivery_last_status?: string;
          librarr_delivery_last_attempt_at?: string;
          librarr_delivery_last_success_at?: string;
          librarr_delivery_last_error?: string;
          librarr_delivery_failure_count?: number;
          librarr_delivery_next_retry_at?: string;
        };
      }>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          librarr_url: "",
          librarr_api_key: "",
          clear_librarr_api_key: true,
        }),
      });
      const deliveryDelta =
        typeof saved?.settings?.librarr_delivery_last_status === "string"
          ? {
              librarr_delivery_last_status:
                saved.settings.librarr_delivery_last_status,
              librarr_delivery_last_attempt_at:
                saved.settings.librarr_delivery_last_attempt_at ?? "",
              librarr_delivery_last_success_at:
                saved.settings.librarr_delivery_last_success_at ?? "",
              librarr_delivery_last_error:
                saved.settings.librarr_delivery_last_error ?? "",
              librarr_delivery_failure_count:
                saved.settings.librarr_delivery_failure_count ?? 0,
              librarr_delivery_next_retry_at:
                saved.settings.librarr_delivery_next_retry_at ?? "",
            }
          : {};
      return {
        message: "Librarr disconnected.",
        delta: {
          profile: {
            librarr_url: "",
            librar_url: "",
            librarr_api_key_set: false,
            librar_connected: 0,
            ...deliveryDelta,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  importLibrar: async ({ request }) => {
    const data = await request.formData();
    const id = idSchema.safeParse(data.get("id"));
    const runId = z
      .string()
      .trim()
      .max(128)
      .or(z.literal(""))
      .catch("")
      .parse(data.get("run_id"));
    const mediaType = z
      .enum(["ebook", "audiobook"])
      .optional()
      .catch(undefined)
      .parse(data.get("media_type") || undefined);
    if (!id.success) return fail(400, { message: "Invalid book." });
    try {
      const payload: Record<string, string> = {};
      if (runId) payload.run_id = runId;
      if (mediaType) payload.media_type = mediaType;
      const result = await engine<{
        id?: number;
        status?: string;
        duplicate?: boolean;
        saved_at?: string | null;
      }>(
        `/api/recommendations/${id.data}/import`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
      );
      const effectiveStatus =
        typeof result?.status === "string" && result.status
          ? result.status
          : "imported";
      const savedAt =
        typeof result?.saved_at === "string" && result.saved_at.trim()
          ? result.saved_at.trim()
          : undefined;
      return {
        message: result.duplicate
          ? "Book is already on the Librarr wishlist for this format."
          : "Book added to the Librarr wishlist.",
        delta: {
          books: [
            {
              id: id.data,
              status: effectiveStatus,
              ...(savedAt !== undefined ? { saved_at: savedAt } : {}),
            },
          ],
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureEmbeddings: async ({ request }) => {
    const data = await request.formData();
    const backend = z
      .enum(["local", "fastembed", "ollama", "openai-compatible"])
      .safeParse(data.get("backend"));
    const rawModel =
      backend.success && backend.data === "local"
        ? String(data.get("model") || "hashing-768")
        : data.get("model");
    const model = z.string().trim().min(2).safeParse(rawModel);
    if (!backend.success || !model.success)
      return fail(400, { message: "Choose an embedding backend and model." });
    const rawUrl = String(data.get("url") || "").trim();
    const submittedUrl =
      backend.data === "local" || backend.data === "fastembed"
        ? ""
        : backend.data === "ollama" && !rawUrl
          ? "http://ollama:11434"
          : rawUrl;
    const clearApiKey = data.get("clearApiKey") === "on";
    const submittedKey = clearApiKey ? "" : String(data.get("apiKey") || "");
    try {
      const saved = await engine<{
        saved?: boolean;
        rebuild_job_id?: string | number | null;
        job_id?: string | number | null;
        embedding?: { checked?: boolean; model?: string };
        settings?: {
          embedding_backend?: string;
          embedding_model?: string;
          embedding_url?: string;
          embedding_api_key_set?: boolean;
          embedding_last_status?: string;
          embedding_last_attempt_at?: string;
          embedding_last_success_at?: string;
          embedding_last_error?: string;
          embedding_failure_count?: number;
          embedding_next_retry_at?: string;
          embedding_last_failed_job_kind?: string;
        };
      }>(
        "/api/settings",
        {
          method: "PUT",
          body: JSON.stringify({
            embedding_backend: backend.data,
            embedding_model: model.data,
            embedding_url: submittedUrl,
            embedding_api_key: submittedKey,
            ...(clearApiKey ? { clear_embedding_api_key: true } : {}),
          }),
          ...(request.signal ? { signal: request.signal } : {}),
        },
        120_000,
      );
      const resolvedModel =
        saved?.settings?.embedding_model ??
        saved?.embedding?.model ??
        model.data;
      const apiKeySet =
        typeof saved?.settings?.embedding_api_key_set === "boolean"
          ? saved.settings.embedding_api_key_set
          : clearApiKey
            ? false
            : submittedKey.trim()
              ? true
              : undefined;
      const embeddingStatusDelta =
        typeof saved?.settings?.embedding_last_status === "string"
          ? {
              embedding_last_status: saved.settings.embedding_last_status,
              embedding_last_attempt_at:
                saved.settings.embedding_last_attempt_at ?? "",
              embedding_last_success_at:
                saved.settings.embedding_last_success_at ?? "",
              embedding_last_error: saved.settings.embedding_last_error ?? "",
              embedding_failure_count:
                saved.settings.embedding_failure_count ?? 0,
              embedding_next_retry_at:
                saved.settings.embedding_next_retry_at ?? "",
              embedding_last_failed_job_kind:
                saved.settings.embedding_last_failed_job_kind ?? "",
            }
          : {};
      const rebuildJobId = normalizeQueuedJobId(
        saved?.rebuild_job_id ?? saved?.job_id,
      );
      const checked = saved?.embedding?.checked !== false;
      return withQueuedJobId(
        {
          message: rebuildJobId
            ? "Book matching settings saved and checked. Embedding rebuild queued."
            : checked
              ? "Book matching settings saved and checked."
              : "Book matching settings saved.",
          delta: {
            profile: {
              embedding_backend:
                saved?.settings?.embedding_backend ?? backend.data,
              embedding_model: resolvedModel,
              embedding_url: saved?.settings?.embedding_url ?? submittedUrl,
              ...(apiKeySet !== undefined
                ? { embedding_api_key_set: apiKeySet }
                : {}),
              ...embeddingStatusDelta,
            },
          },
        },
        rebuildJobId,
      );
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  testEmbeddings: async ({ request }) => {
    const data = await request.formData();
    const backend = z
      .enum(["local", "fastembed", "ollama", "openai-compatible"])
      .safeParse(data.get("backend"));
    const rawModel =
      backend.success && backend.data === "local"
        ? String(data.get("model") || "hashing-768")
        : data.get("model");
    const model = z.string().trim().min(2).safeParse(rawModel);
    if (!backend.success || !model.success) {
      return fail(400, { message: "Choose an embedding backend and model." });
    }
    const rawUrl = String(data.get("url") || "").trim();
    const submittedUrl =
      backend.data === "local" || backend.data === "fastembed"
        ? ""
        : backend.data === "ollama" && !rawUrl
          ? "http://ollama:11434"
          : rawUrl;
    if (backend.data === "openai-compatible" && !submittedUrl) {
      return fail(400, {
        message: "Enter an embedding endpoint URL to test.",
      });
    }
    const clearApiKey = data.get("clearApiKey") === "on";
    const apiKey = clearApiKey ? "" : String(data.get("apiKey") || "").trim();
    try {
      const result = await engine<{
        ok: boolean;
        checked?: boolean;
        backend?: string;
        model?: string;
        dimensions?: number;
        latency_ms?: number;
      }>(
        "/api/settings/embeddings/test",
        {
          method: "POST",
          body: JSON.stringify({
            backend: backend.data,
            model: model.data,
            url: submittedUrl,
            api_key: apiKey || null,
            clear_api_key: clearApiKey,
          }),
          ...(request.signal ? { signal: request.signal } : {}),
        },
        120_000,
      );
      const resolvedModel = result.model || model.data;
      const metaParts = [resolvedModel];
      if (typeof result.dimensions === "number" && result.dimensions > 0) {
        metaParts.push(`${result.dimensions} dimensions`);
      }
      if (typeof result.latency_ms === "number" && result.latency_ms >= 0) {
        metaParts.push(`${result.latency_ms} ms`);
      }
      return {
        message: `Embedding connection verified (${metaParts.join(" · ")}).`,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureInstallGoogleBooks: async ({ request }) => {
    const data = await request.formData();
    const apiKey = String(data.get("apiKey") || "").trim();
    const clear = data.get("clear") === "on";
    if (!apiKey && !clear) {
      return fail(400, { message: "Enter a Google Books API key." });
    }
    try {
      const result = await engine<{
        google_books_key_source: "profile" | "install" | "none";
        google_books_install_key_set: boolean;
        validation_warning?: string;
      }>("/admin/google-books-key", {
        method: "PUT",
        body: JSON.stringify({ api_key: clear ? null : apiKey, clear }),
      });
      return {
        message: clear
          ? "Install-wide Google Books key cleared."
          : (result.validation_warning ?? "Install-wide Google Books key saved."),
        delta: {
          profile: {
            google_books_key_source: result.google_books_key_source,
            google_books_install_key_set: result.google_books_install_key_set,
            google_books_install_key_unreadable: false,
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureGoogleBooks: async ({ request }) => {
    const data = await request.formData();
    const apiKey = String(data.get("apiKey") || "").trim();
    const clear = data.get("clear") === "on";
    try {
      const result = await engine<{
        saved: boolean;
        google_books_api_key_set: boolean;
        google_books_key_source?: "profile" | "install" | "none";
        job_ids?: Record<string, string | number | null>;
        validation_status?: "verified" | "deferred";
        validation_warning?: string;
      }>("/api/settings/google-books", {
        method: "PUT",
        body: JSON.stringify({
          api_key: apiKey || null,
          clear,
        }),
      });
      if (!clear && !apiKey && !result.google_books_api_key_set) {
        return fail(400, { message: "Enter a Google Books API key." });
      }
      const delta = {
        profile: {
          google_books_api_key_set: Boolean(result.google_books_api_key_set),
          ...(result.google_books_key_source
            ? { google_books_key_source: result.google_books_key_source }
            : {}),
        },
      };
      if (clear) {
        return { message: "Google Books API key cleared.", delta };
      }
      if (!apiKey) {
        return { message: "Existing Google Books API key kept.", delta };
      }
      const queuedIds = collectQueuedJobIds(
        result.job_ids?.metadata,
        result.job_ids?.read_metadata,
        result.job_ids?.candidate_quality_recovery,
      );
      if (result.validation_status === "deferred") {
        return {
          message: result.validation_warning
            ? `${result.validation_warning} Metadata refresh queued.`
            : "Google Books API key saved (live verification deferred); metadata refresh queued.",
          delta,
          ...(queuedIds.length ? { job_ids: queuedIds } : {}),
        };
      }
      return {
        message: "Google Books API key verified and saved; metadata refresh queued.",
        delta,
        ...(queuedIds.length ? { job_ids: queuedIds } : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  clearNytKey: async () => {
    try {
      const result = await engine<{
        saved: boolean;
        api_key_set: boolean;
      }>("/api/settings/nyt", {
        method: "PUT",
        body: JSON.stringify({ api_key: "" }),
      });
      return {
        message: "New York Times Books API key cleared.",
        reloadWorkspace: false,
        delta: {
          profile: {
            nyt_api_key_set: Boolean(result.api_key_set),
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  clearLibraryThingKey: async () => {
    try {
      const current = await engine<{
        openlibrary_enabled?: boolean;
        openlibrary_contact?: string;
        librarything_enabled?: boolean;
      }>("/api/associations/settings");
      const saved = await engine<{
        saved: boolean;
        associations?: Overview["settings"]["associations"];
      }>("/api/associations/settings", {
        method: "PUT",
        body: JSON.stringify({
          openlibrary_enabled: Boolean(current?.openlibrary_enabled),
          openlibrary_contact: String(current?.openlibrary_contact ?? ""),
          librarything_enabled: false,
          librarything_api_key: "",
          google_books_api_key: null,
        }),
      });
      return {
        message: current?.librarything_enabled
          ? "LibraryThing API key cleared and recommendations provider disabled."
          : "LibraryThing API key cleared.",
        reloadWorkspace: false,
        delta: {
          profile: {
            ...(saved?.associations ? { associations: saved.associations } : {}),
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureLlmRerank: async ({ request }) => {
    const data = await request.formData();
    const enabled = data.get("enabled") === "on";
    const rawMode = data.get("mode");
    const trimmedMode = rawMode !== null ? String(rawMode).trim() : "";
    const parsedMode = trimmedMode ? parseLlmRerankMode(trimmedMode) : null;
    if (trimmedMode && !parsedMode) {
      return fail(400, {
        message: INVALID_LLM_RERANK_MODE_MESSAGE,
      });
    }
    const provider = String(data.get("provider") || "").trim();
    const rawApiUrl = String(data.get("apiUrl") || "").trim();
    const apiUrl =
      parsedMode === "ollama" && !rawApiUrl ? "http://ollama:11434" : rawApiUrl;
    const model = String(data.get("model") || "").trim();
    const apiKey = String(data.get("apiKey") || "").trim();
    const clearApiKey = data.get("clearApiKey") === "on";
    if (enabled && (!apiUrl || !model)) {
      return fail(400, {
        message: "Select or enter both an LLM API URL and model.",
      });
    }
    try {
      const response = await engine<{
        saved?: boolean;
        checked?: boolean;
        llm_rerank?: Overview["settings"]["llm_rerank"];
      }>(
        "/api/settings/llm-rerank",
        {
          method: "PUT",
          body: JSON.stringify({
            enabled,
            ...(rawMode !== null ? { mode: parsedMode ?? "" } : {}),
            provider,
            api_url: apiUrl,
            model,
            api_key: apiKey || null,
            clear_api_key: clearApiKey,
          }),
          ...(request.signal ? { signal: request.signal } : {}),
        },
        60_000,
      );
      const fallbackProvider =
        provider ||
        (parsedMode === "ollama" || parsedMode === "openai-compatible"
          ? parsedMode
          : "");
      return {
        message: response?.checked
          ? "LLM reranker settings saved and verified."
          : "LLM reranker settings saved.",
        delta: {
          profile: {
            llm_rerank: toProfileLlmRerank(response?.llm_rerank, {
              enabled,
              mode: parsedMode ?? "",
              provider: fallbackProvider,
              api_url: apiUrl,
              model,
              api_key_set: clearApiKey ? false : Boolean(apiKey),
              last_status: response?.checked ? "succeeded" : "",
            }),
          },
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  testLlmRerank: async ({ request }) => {
    const data = await request.formData();
    const rawMode = data.get("mode");
    const trimmedMode = rawMode !== null ? String(rawMode).trim() : "";
    const parsedMode = trimmedMode ? parseLlmRerankMode(trimmedMode) : null;
    if (trimmedMode && !parsedMode) {
      return fail(400, {
        message: INVALID_LLM_RERANK_MODE_MESSAGE,
      });
    }
    const provider = String(data.get("provider") || "").trim();
    const rawApiUrl = String(data.get("apiUrl") || "").trim();
    const apiUrl =
      parsedMode === "ollama" && !rawApiUrl ? "http://ollama:11434" : rawApiUrl;
    const model = String(data.get("model") || "").trim();
    const apiKey = String(data.get("apiKey") || "").trim();
    const clearApiKey = data.get("clearApiKey") === "on";
    if (!apiUrl || !model) {
      return fail(400, {
        message: "Select or enter both an LLM API URL and model.",
      });
    }
    try {
      const result = await engine<{
        ok: boolean;
        model?: string;
        llm_rerank?: Overview["settings"]["llm_rerank"];
      }>(
        "/api/settings/llm-rerank/test",
        {
          method: "POST",
          body: JSON.stringify({
            ...(rawMode !== null ? { mode: parsedMode ?? "" } : {}),
            provider,
            api_url: apiUrl,
            model,
            api_key: apiKey || null,
            clear_api_key: clearApiKey,
          }),
          ...(request.signal ? { signal: request.signal } : {}),
        },
        60_000,
      );
      return {
        message: `LLM connection verified (${result.model || model}).`,
        ...(result.llm_rerank
          ? {
              delta: {
                profile: {
                  llm_rerank: toProfileLlmRerank(result.llm_rerank),
                },
              },
            }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  retryLlmScoring: async ({ request }) => {
    try {
      const result = await engine<{
        job_id?: string | null;
        queued?: boolean;
        skipped?: string | null;
        llm_scoring?: Overview["settings"]["llm_scoring"];
      }>("/api/settings/llm-scoring/retry", {
        method: "POST",
        body: "{}",
        ...(request.signal ? { signal: request.signal } : {}),
      });
      let statusMessage = "Claude LLM scoring retry queued.";
      if (result.skipped === "already_running") {
        statusMessage = "Claude LLM scoring is already queued or running.";
      } else if (result.skipped === "monthly_budget_reached") {
        statusMessage =
          "Claude LLM scoring is paused because the monthly budget has been reached.";
      } else if (result.skipped === "nothing_pending") {
        statusMessage =
          "Claude scoring hold cleared. No books currently need scoring.";
      } else if (result.job_id) {
        statusMessage = `Claude LLM scoring retry queued (${result.job_id.slice(0, 8)}).`;
      }
      return {
        message: statusMessage,
        ...(result.llm_scoring
          ? {
              delta: {
                profile: {
                  llm_scoring: toProfileLlmScoring(result.llm_scoring),
                },
              },
            }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  rebuildEmbeddings: async () => {
    try {
      const result = await engine<{ job_id: string }>(
        "/api/embeddings/rebuild",
        { method: "POST", body: "{}" },
      );
      const job = await waitForJob(result.job_id, 20, 500, true);
      if (job.status === "complete") {
        let skipped = false;
        let followupJobId: string | null = null;
        if (job.result) {
          try {
            const parsed = JSON.parse(job.result) as {
              skipped?: unknown;
              followup_job_id?: unknown;
            };
            skipped = Boolean(parsed?.skipped);
            followupJobId = normalizeQueuedJobId(parsed?.followup_job_id);
          } catch {
            // A malformed optional result should not fail a completed rebuild.
          }
        }
        if (skipped) {
          if (followupJobId)
            return {
              message: `Embedding rebuild is still running (${followupJobId.slice(0, 8)}).`,
              job_id: followupJobId,
              pending: true,
              reloadWorkspace: false,
            };
          return {
            message: "Embedding rebuild was superseded by a newer update.",
            reloadWorkspace: false,
          };
        }
        return {
          message: "Embeddings rebuilt and recommendations refreshed.",
          reloadWorkspace: true,
        };
      }
      if (job.status === "failed")
        return fail(502, {
          message: sanitizeJobError(job.error) || "Embedding rebuild failed.",
        });
      return {
        message: `Embedding rebuild is still running (${(job.job_id ?? result.job_id).slice(0, 8)}).`,
        job_id: job.job_id ?? result.job_id,
        pending: true,
        reloadWorkspace: false,
      };
    } catch (error) {
      return fail(502, { message: message(error) });
    }
  },
  runSync: async () => {
    try {
      const result = await engine<{ job_id: string }>("/api/sync", {
        method: "POST",
        body: "{}",
      });
      const job = await waitForJob(result.job_id, 20, 500, true);
      if (job.status === "complete") {
        try {
          const parsed = job.result ? JSON.parse(job.result) as { errors?: unknown[] } : {};
          if (Array.isArray(parsed.errors) && parsed.errors.length)
            return {
              message: `Sources refreshed with ${parsed.errors.length} source${parsed.errors.length === 1 ? "" : "s"} needing attention.`,
              reloadWorkspace: true,
            };
        } catch {
          // A malformed optional result should not turn a completed sync into
          // a failed UI action.
        }
        return {
          message: "Sources scanned and recommendations refreshed.",
          reloadWorkspace: true,
        };
      }
      if (job.status === "failed")
        return fail(502, {
          message: sanitizeJobError(job.error) || "Recommendation refresh failed.",
        });
      return {
        message: `Refresh is still running (${(job.job_id ?? result.job_id).slice(0, 8)}).`,
        job_id: job.job_id ?? result.job_id,
        pending: true,
        reloadWorkspace: false,
      };
    } catch (error) {
      return fail(502, { message: message(error) });
    }
  },
  auditCatalog: async ({ request }) => {
    const data = await request.formData();
    const rawMode = formText(data, "mode") || "incremental";
    const parsedMode = z.enum(["incremental", "full"]).safeParse(rawMode);
    if (!parsedMode.success)
      return fail(400, { message: "Choose a valid catalog audit mode." });
    const mode = parsedMode.data;
    const modeLabel =
      mode === "full" ? "Full catalog audit" : "Incremental catalog audit";
    return runCatalogAudit({
      payload: { mode },
      resolveMode: () => mode,
      failedMessage: `${modeLabel} failed.`,
      batchFinishedMessage: (remaining) =>
        `${modeLabel} batch finished; ${remaining} book${remaining === 1 ? "" : "s"} remaining in the background.`,
      completedMessage: `${modeLabel} complete and recommendations queued for refresh.`,
      pendingMessage: (queued) => {
        const remainingSuffix =
          typeof queued.remaining === "number" && queued.remaining > 0
            ? ` (${queued.remaining} book${queued.remaining === 1 ? "" : "s"} remaining)`
            : "";
        return `${modeLabel} queued in bounded 50-book batches${remainingSuffix}.`;
      },
    });
  },
  retryCatalogAudit: async (event) => {
    try {
      const form = event?.request ? await event.request.formData() : null;
      const retryQuarantined = form?.get("retryQuarantined") === "true";
      return await runCatalogAudit({
        payload: retryQuarantined ? { retry_quarantined: true } : { retry: true },
        resolveMode: (queued) =>
          queued.mode === "full" ? ("full" as const) : ("incremental" as const),
        failedMessage: "Catalog audit retry failed.",
        batchFinishedMessage: (remaining) =>
          `Catalog audit retry batch finished; ${remaining} book${remaining === 1 ? "" : "s"} remaining in the background.`,
        completedMessage:
          "Catalog audit complete and recommendations queued for refresh.",
        pendingMessage: (queued) =>
          retryQuarantined && typeof queued.remaining === "number"
            ? `Quarantined book retry queued in bounded 50-book batches (${queued.remaining} book${queued.remaining === 1 ? "" : "s"} remaining).`
            : `Catalog audit retry queued (${queued.job_id.slice(0, 8)}).`,
        remainingCanRetry: false,
        pendingCanRetry: retryQuarantined ? undefined : false,
      });
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  configureDigest: async ({ request }) => {
    const data = await request.formData();
    const enabled = data.get("enabled") === "on";
    const channels = data
      .getAll("channels")
      .filter((value): value is "discord" | "email" | "webhook" =>
        value === "discord" || value === "email" || value === "webhook",
      );
    const day = z.coerce.number().int().min(1).max(7).safeParse(data.get("day"));
    const time = z
      .string()
      .regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/)
      .safeParse(data.get("time"));
    const timezone = z.string().trim().min(1).max(80).safeParse(data.get("timezone"));
    const minimumScore = z.coerce
      .number()
      .min(0)
      .max(100)
      .safeParse(data.get("minimumScore"));
    const maximumBooks = z.coerce
      .number()
      .int()
      .min(1)
      .max(20)
      .safeParse(data.get("maximumBooks"));
    const appUrl = urlSchema.safeParse(data.get("appUrl"));
    const smtpPort = z.coerce
      .number()
      .int()
      .min(1)
      .max(65535)
      .safeParse(data.get("smtpPort"));
    const smtpSecurity = z
      .enum(["none", "starttls", "ssl"])
      .safeParse(data.get("smtpSecurity"));
    const rawWebhookFormat = data.get("webhookFormat");
    const webhookFormat = z
      .enum(["json", "text"])
      .safeParse(
        rawWebhookFormat === null || String(rawWebhookFormat).trim() === ""
          ? "json"
          : rawWebhookFormat,
      );
    const rawFilterPresetId = data.get("filterPresetId");
    const filterPresetId = z
      .string()
      .trim()
      .max(64)
      .safeParse(rawFilterPresetId === null ? "" : String(rawFilterPresetId));
    const rawDeadlineLookaheadDays = data.get("deadlineLookaheadDays");
    const deadlineLookaheadDays = z.coerce
      .number()
      .int()
      .min(1)
      .max(90)
      .safeParse(
        rawDeadlineLookaheadDays === null ||
          String(rawDeadlineLookaheadDays).trim() === ""
          ? 14
          : rawDeadlineLookaheadDays,
      );
    if (
      !day.success ||
      !time.success ||
      !timezone.success ||
      !minimumScore.success ||
      !maximumBooks.success ||
      !appUrl.success ||
      !smtpPort.success ||
      !smtpSecurity.success ||
      !webhookFormat.success ||
      !filterPresetId.success ||
      !deadlineLookaheadDays.success
    )
      return fail(400, { message: "Choose valid digest timing and delivery settings." });

    const webhook = String(data.get("discordWebhook") || "").trim();
    const emailTo = String(data.get("emailTo") || "").trim();
    const emailFrom = String(data.get("emailFrom") || "").trim();
    const smtpHost = String(data.get("smtpHost") || "").trim();
    const smtpUsername = String(data.get("smtpUsername") || "").trim();
    const smtpPassword = String(data.get("smtpPassword") || "");
    const genericWebhookUrl = String(data.get("webhookUrl") || "").trim();
    const webhookAuthHeader = String(data.get("webhookAuthHeader") || "").trim();
    const webhookSecret = String(data.get("webhookSecret") || "");
    const payload: Record<string, unknown> = {
      enabled,
      channels,
      day: day.data,
      time: time.data,
      timezone: timezone.data,
      minimum_score: minimumScore.data,
      maximum_books: maximumBooks.data,
      only_new: data.get("onlyNew") === "on",
      include_quote_resurface: data.get("includeQuoteResurface") === "on",
      include_deadlines: data.get("includeDeadlines") === "on",
      deadline_lookahead_days: deadlineLookaheadDays.data,
      include_reading_anniversaries: data.get("includeReadingAnniversaries") === "on",
      filter_preset_id: filterPresetId.data,
      app_url: appUrl.data,
      email_to: emailTo,
      email_from: emailFrom,
      smtp_host: smtpHost,
      smtp_port: smtpPort.data,
      smtp_security: smtpSecurity.data,
      webhook_format: webhookFormat.data,
    };
    // Secret inputs are optional on purpose: an empty password/webhook should
    // keep the encrypted value already stored by the engine. Explicit clear
    // controls provide a recoverable way to remove one.
    if (data.get("clearDiscord") === "on") payload.discord_webhook_url = "";
    else if (webhook) payload.discord_webhook_url = webhook;
    if (data.get("clearSmtpCredentials") === "on") {
      payload.smtp_username = "";
      payload.smtp_password = "";
    } else {
      if (smtpUsername) payload.smtp_username = smtpUsername;
      if (smtpPassword) payload.smtp_password = smtpPassword;
    }
    if (data.get("clearWebhook") === "on") payload.webhook_url = "";
    else if (genericWebhookUrl) payload.webhook_url = genericWebhookUrl;
    if (data.get("clearWebhookAuthHeader") === "on") payload.webhook_auth_header = "";
    else if (webhookAuthHeader) payload.webhook_auth_header = webhookAuthHeader;
    if (data.get("clearWebhookSecret") === "on") payload.webhook_secret = "";
    else if (webhookSecret) payload.webhook_secret = webhookSecret;
    try {
      const saved = await engine<{ digest?: DigestSettings }>(
        "/api/digest/settings",
        {
          method: "PUT",
          body: JSON.stringify(payload),
        },
      );
      return {
        message: "Weekly digest settings saved.",
        ...(saved?.digest && typeof saved.digest === "object"
          ? { delta: { profile: { digest: saved.digest } } }
          : {}),
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  sendDigestTest: async ({ request }) => {
    const channel = z.enum(["discord", "email", "webhook"]).safeParse(
      (await request.formData()).get("channel"),
    );
    if (!channel.success) return fail(400, { message: "Choose a digest channel to test." });
    const channelLabel =
      channel.data === "discord"
        ? "Discord"
        : channel.data === "webhook"
          ? "Webhook"
          : "Email";
    try {
      const queued = await engine<{ job_id: string }>("/api/digest/test", {
        method: "POST",
        body: JSON.stringify({ channel: channel.data }),
      });
      const job = await waitForJob(queued.job_id);
      if (job.status === "failed")
        return fail(502, {
          message: sanitizeJobError(job.error) || "Digest test failed.",
        });
      const parsed = parseDigestJobResult(job.result);
      const digestDelta =
        parsed?.digest && typeof parsed.digest === "object"
          ? { delta: { profile: { digest: parsed.digest } } }
          : {};
      const deliveryError = digestJobFailure(job.result);
      if (deliveryError)
        return fail(502, {
          message: sanitizeJobError(deliveryError) || "Digest test failed.",
          ...digestDelta,
        });
      if (job.status !== "complete")
        return {
          message: `${channelLabel} test is still running (${queued.job_id.slice(0, 8)}).`,
          job_id: queued.job_id,
          pending: true,
          ...digestDelta,
        };
      return {
        message: `${channelLabel} test sent.`,
        ...digestDelta,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  runDigest: async () => {
    try {
      const queued = await engine<{ job_id: string }>("/api/digest/run", {
        method: "POST",
        body: "{}",
      });
      const job = await waitForJob(queued.job_id);
      if (job.status === "failed")
        return fail(502, {
          message: sanitizeJobError(job.error) || "Digest could not be delivered.",
        });
      const parsed = parseDigestJobResult(job.result);
      const digestDelta =
        parsed?.digest && typeof parsed.digest === "object"
          ? { delta: { profile: { digest: parsed.digest } } }
          : {};
      const deliveryError = digestJobFailure(job.result);
      if (deliveryError)
        return fail(502, {
          message: sanitizeJobError(deliveryError) || "Digest could not be delivered.",
          ...digestDelta,
        });
      const runMessage = digestRunMessage(job.result, queued.job_id, job.status);
      if (job.status !== "complete") {
        return {
          message: runMessage,
          job_id: queued.job_id,
          pending: true,
          ...digestDelta,
        };
      }
      return {
        message: runMessage,
        ...digestDelta,
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  retryDigest: async ({ request }) => {
    const id = z.uuid().safeParse((await request.formData()).get("id"));
    if (!id.success) return fail(400, { message: "Invalid delivery." });
    try {
      const queued = await engine<{ job_id: string }>(
        `/api/digest/deliveries/${id.data}/retry`,
        { method: "POST", body: "{}" },
      );
      const job = await waitForJob(queued.job_id);
      if (job.status === "failed")
        return fail(502, {
          message: sanitizeJobError(job.error) || "Digest retry failed.",
        });
      const parsed = parseDigestJobResult(job.result);
      const digestDelta =
        parsed?.digest && typeof parsed.digest === "object"
          ? { delta: { profile: { digest: parsed.digest } } }
          : {};
      const deliveryError = digestJobFailure(job.result);
      if (deliveryError)
        return fail(502, {
          message: sanitizeJobError(deliveryError) || "Digest retry failed.",
          ...digestDelta,
        });
      if (job.status !== "complete")
        return {
          message: `Digest retry is still running (${queued.job_id.slice(0, 8)}).`,
          job_id: queued.job_id,
          pending: true,
          ...digestDelta,
        };
      if (parsed?.duplicate)
        return { message: "Digest delivery was already sent.", ...digestDelta };
      return { message: "Digest delivery sent.", ...digestDelta };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
  shortlistBulk: async ({ request }) => {
    const formData = await request.formData();
    const runId = z
      .string()
      .trim()
      .max(128)
      .or(z.literal(""))
      .catch("")
      .parse(formData.get("run_id"));
    const ids = formData
      .getAll("ids")
      .map((value) => idSchema.safeParse(value))
      .filter((result): result is { success: true; data: number } => result.success)
      .map((result) => result.data);
    const uniqueIds = [...new Set(ids)];
    if (!uniqueIds.length) return fail(400, { message: "Select at least one book first." });
    const uniqueIdSet = new Set(uniqueIds);
    const runIds: Record<number, string> = {};
    for (const rawEntry of formData.getAll("run_ids")) {
      if (typeof rawEntry !== "string") continue;
      const separatorIndex = rawEntry.indexOf(":");
      if (separatorIndex <= 0) continue;
      const parsedId = idSchema.safeParse(rawEntry.slice(0, separatorIndex).trim());
      if (!parsedId.success || !uniqueIdSet.has(parsedId.data)) continue;
      const itemRunId = rawEntry.slice(separatorIndex + 1).trim();
      if (itemRunId.length >= 8 && itemRunId.length <= 128) {
        runIds[parsedId.data] = itemRunId;
      }
    }
    try {
      const result = await engine<{
        updated?: number;
        decisions?: Array<{ id: number; decision_id: number }>;
        positions?: unknown;
      }>(
        "/api/recommendations/bulk-feedback",
        {
          method: "POST",
          body: JSON.stringify({
            ids: uniqueIds,
            action: "save",
            ...(runId ? { run_id: runId } : {}),
            ...(Object.keys(runIds).length ? { run_ids: runIds } : {}),
          }),
        },
      );
      const count = result.updated ?? uniqueIds.length;
      const undoDecisions = (result.decisions ?? []).filter(
        (item) =>
          idSchema.safeParse(item?.id).success &&
          idSchema.safeParse(item?.decision_id).success,
      );
      const shortlistPositions = parseShortlistPositions(result?.positions);
      return {
        message: `${count} book${count === 1 ? "" : "s"} added to your shortlist.`,
        ...(undoDecisions.length
          ? {
              undo_decisions: undoDecisions,
              undo_label:
                undoDecisions.length === 1
                  ? "shortlisting this book"
                  : `shortlisting ${undoDecisions.length} books`,
            }
          : {}),
        delta: {
          books: uniqueIds.map((id) => ({ id, status: "saved" })),
          ...(shortlistPositions !== undefined ? { shortlistPositions } : {}),
        },
      };
    } catch (error) {
      return fail(engineStatus(error), { message: message(error) });
    }
  },
};

function parseShortlistPosition(value: unknown): number | null | undefined {
  if (value === undefined) return undefined;
  if (value === null) return null;
  if (typeof value === "number" && Number.isInteger(value) && value >= 1) {
    return value;
  }
  return undefined;
}

function parseShortlistPositions(
  value: unknown,
): Array<{ id: number; shortlist_position: number | null }> | undefined {
  if (!Array.isArray(value)) return undefined;
  return value
    .map((entry) => {
      if (!entry || typeof entry !== "object") return null;
      const raw = entry as { id?: unknown; shortlist_position?: unknown };
      const id = Number(raw.id);
      const pos = parseShortlistPosition(raw.shortlist_position);
      if (!Number.isInteger(id) || id <= 0 || pos === undefined) return null;
      return { id, shortlist_position: pos };
    })
    .filter(
      (entry): entry is { id: number; shortlist_position: number | null } =>
        entry !== null,
    );
}

async function waitForJob(
  jobId: string,
  maxAttempts = 30,
  delayMs = 500,
  followContinuations = false,
) {
  let currentJobId = jobId;
  let latestJob = {
    status: "queued",
    error: null as string | null,
    result: null as string | null,
    job_id: currentJobId,
  };
  const seenJobIds = new Set([jobId]);
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    await new Promise((resolve) => setTimeout(resolve, delayMs));
    const job = await engine<{
      status: string;
      error: string | null;
      result: string | null;
    }>(`/api/jobs/${currentJobId}`);
    latestJob = { ...job, job_id: currentJobId };
    if (job.status === "complete" || job.status === "failed") {
      if (followContinuations && job.status === "complete" && job.result) {
        try {
          const result = JSON.parse(job.result) as {
            followup_job_id?: unknown;
            skipped?: unknown;
          };
          const nextJobId = normalizeQueuedJobId(result?.followup_job_id);
          if (!result?.skipped && nextJobId && !seenJobIds.has(nextJobId)) {
            seenJobIds.add(nextJobId);
            currentJobId = nextJobId;
            continue;
          }
        } catch {
          // Ignore malformed optional continuation metadata.
        }
      }
      return latestJob;
    }
  }
  return latestJob;
}

type DigestJobResult = {
  status?: string;
  reason?: string;
  period?: string;
  items?: number;
  duplicate?: boolean;
  error?: string;
  deliveries?: Array<{ status?: string; error?: string }>;
  digest?: DigestSettings;
};

function parseDigestJobResult(result: string | null): DigestJobResult | null {
  if (!result) return null;
  try {
    const parsed = JSON.parse(result);
    return parsed && typeof parsed === "object" ? (parsed as DigestJobResult) : null;
  } catch {
    return null;
  }
}

function digestRunMessage(result: string | null, jobId: string, jobStatus: string) {
  if (jobStatus !== "complete") {
    return `Digest is still running (${jobId.slice(0, 8)}).`;
  }
  const parsed = parseDigestJobResult(result);
  if (parsed?.status === "skipped") {
    if (parsed.reason === "no_new_recommendations") {
      return "Digest skipped: no new recommendations matched your minimum score. Your weekly schedule stays armed.";
    }
    if (parsed.reason === "already_delivered") {
      return parsed.period
        ? `Digest skipped: ${parsed.period} was already delivered.`
        : "Digest skipped: this week's digest was already delivered.";
    }
    if (parsed.reason === "no_channels") {
      return "Digest skipped: enable and save at least one delivery channel first.";
    }
    return "Digest skipped.";
  }
  if (parsed?.status === "sent") {
    const count = typeof parsed.items === "number" ? parsed.items : 0;
    return `Digest sent with ${count} book${count === 1 ? "" : "s"}.`;
  }
  return "Digest run completed.";
}

function digestJobFailure(result: string | null) {
  const parsed = parseDigestJobResult(result);
  if (!parsed || parsed.status !== "failed") return null;
  if (typeof parsed.error === "string" && parsed.error.trim()) {
    return parsed.error.trim();
  }
  const deliveryError = parsed.deliveries?.find(
    (delivery) =>
      delivery.status === "failed" &&
      typeof delivery.error === "string" &&
      delivery.error.trim(),
  )?.error;
  if (deliveryError) return deliveryError.trim();
  if (parsed.reason === "retry_limit_reached") {
    return "Digest delivery reached the automatic retry limit.";
  }
  return "The digest channel could not deliver the message.";
}

function parseAuditRemaining(result: string | null): number | null {
  if (!result) return null;
  try {
    const parsed = JSON.parse(result) as { remaining?: unknown };
    return typeof parsed.remaining === "number" &&
      Number.isFinite(parsed.remaining) &&
      parsed.remaining >= 0
      ? Math.floor(parsed.remaining)
      : null;
  } catch {
    return null;
  }
}

function parseAuditFollowupJobIds(result: string | null): string[] {
  if (!result) return [];
  try {
    const parsed = JSON.parse(result) as {
      followup_job_id?: unknown;
      score_job_id?: unknown;
    };
    return collectQueuedJobIds(parsed?.followup_job_id, parsed?.score_job_id);
  } catch {
    return [];
  }
}

function extractAuditQualityDelta(
  jobResult: string | null,
  queuedSummary: unknown,
): CatalogQuality | null {
  if (jobResult) {
    try {
      const parsed = JSON.parse(jobResult) as { quality_summary?: unknown };
      if (parsed && typeof parsed === "object" && parsed.quality_summary) {
        return normalizeCatalogQuality(parsed.quality_summary);
      }
    } catch {
      // Ignore malformed optional job JSON and fall back to queued summary.
    }
  }
  if (queuedSummary && typeof queuedSummary === "object") {
    return normalizeCatalogQuality(queuedSummary);
  }
  return null;
}

type CatalogAuditMode = "incremental" | "full";

type CatalogAuditQueuedResponse = {
  job_id: string;
  mode?: string;
  remaining?: number;
  quality_summary?: unknown;
};

type RunCatalogAuditOptions = {
  payload: Record<string, unknown>;
  resolveMode: (queued: CatalogAuditQueuedResponse) => CatalogAuditMode;
  failedMessage: string;
  batchFinishedMessage: (remaining: number) => string;
  completedMessage: string;
  pendingMessage: (queued: CatalogAuditQueuedResponse) => string;
  remainingCanRetry?: boolean;
  pendingCanRetry?: boolean;
};

async function runCatalogAudit({
  payload,
  resolveMode,
  failedMessage,
  batchFinishedMessage,
  completedMessage,
  pendingMessage,
  remainingCanRetry,
  pendingCanRetry,
}: RunCatalogAuditOptions) {
  try {
    const queued = await engine<CatalogAuditQueuedResponse>(
      "/api/candidates/audit",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
    const job = await waitForJob(queued.job_id, 2, 250);
    if (job.status === "failed")
      return fail(502, {
        message: sanitizeJobError(job.error) || failedMessage,
      });
    const qualityDelta = extractAuditQualityDelta(
      job.result,
      queued.quality_summary,
    );
    const mode = resolveMode(queued);
    if (job.status === "complete") {
      const remaining = parseAuditRemaining(job.result);
      const followupJobIds = parseAuditFollowupJobIds(job.result);
      if (remaining !== null && remaining > 0)
        return withQueuedJobIds(
          {
            message: batchFinishedMessage(remaining),
            reloadWorkspace: false,
            delta: qualityDelta
              ? { catalogQuality: qualityDelta }
              : {
                  catalogAuditPatch: {
                    status: "queued" as const,
                    active: true,
                    mode,
                    remaining,
                    job_id: queued.job_id,
                    last_error: null,
                    ...(remainingCanRetry !== undefined
                      ? { can_retry: remainingCanRetry }
                      : {}),
                  },
                },
          },
          followupJobIds,
        );
      return withQueuedJobIds(
        {
          message: completedMessage,
          reloadWorkspace: true,
          ...(qualityDelta ? { delta: { catalogQuality: qualityDelta } } : {}),
        },
        followupJobIds,
      );
    }
    return {
      message: pendingMessage(queued),
      job_id: queued.job_id,
      pending: true,
      reloadWorkspace: false,
      delta: qualityDelta
        ? { catalogQuality: qualityDelta }
        : {
            catalogAuditPatch: {
              status:
                job.status === "running"
                  ? ("running" as const)
                  : ("queued" as const),
              active: true,
              mode,
              ...(typeof queued.remaining === "number"
                ? { remaining: queued.remaining }
                : {}),
              job_id: queued.job_id,
              last_error: null,
              ...(pendingCanRetry !== undefined
                ? { can_retry: pendingCanRetry }
                : {}),
            },
          },
    };
  } catch (error) {
    return fail(engineStatus(error), { message: message(error) });
  }
}
