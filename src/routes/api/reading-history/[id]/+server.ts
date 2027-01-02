import type { RequestHandler } from "./$types";
import {
  parseReadingHistoryDeleteTarget,
  type ReadingHistoryDeleteTarget,
  type RestoredCandidateSummary,
} from "#lib/reading-history-delete.js";
import {
  RATING_VALIDATION_MESSAGE,
  parseReadingHistoryId,
  parseStarRating,
} from "#lib/reading-history-ratings.js";
import {
  normalizeIanaTimeZone,
  parseReadAtUpdatePayload,
} from "#lib/reading-history-dates.js";
import { parseReadReviewPayload } from "#lib/reading-history-reviews.js";
import { parseAudioMinutesPayload } from "#lib/audio-duration.js";
import {
  parseBookFormatPayload,
  type BookFormat,
} from "#lib/book-format.js";
import {
  parseAcquiredAtPayload,
  parseAcquisitionSourcePayload,
  parseCopyConditionPayload,
  parseInventoryStatusPayload,
  parseLastVerifiedAtPayload,
  parsePurchasePricePayload,
  parseRecommendedByPayload,
  parseShelfLocationPayload,
  type CopyCondition,
  type InventoryStatus,
} from "#lib/shelf-acquisition.js";
import { parseContentWarningsPayload } from "#lib/content-warnings.js";
import { parseContributorCreditPayload } from "#lib/reading-history-metadata.js";
import {
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "#lib/world-coverage.js";
import {
  parseImprintPayload,
  parsePublisherPayload,
} from "#lib/publisher-metadata.js";
import {
  parseMoodsPayload,
  parsePacePayload,
  type BookMood,
  type BookPace,
} from "#lib/mood-pace.js";
import { parsePersonalTagsPayload } from "#lib/personal-tags.js";
import { parseCoverUrlPayload } from "#lib/cover-url.js";
import {
  parseReviewDimensionsPayload,
  type ReviewDimensions,
} from "#lib/review-dimensions.js";
import {
  normalizeBookCopies,
  type BookCopy,
} from "#lib/book-copies.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { ReadCompletion } from "#lib/components/reader/types.js";

type ReadingHistoryRatingResponse = {
  id: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
  review?: string;
  review_dimensions?: ReviewDimensions;
  exclude_from_recommendations?: boolean;
  is_favorite?: boolean;
  tags?: string[];
  owned?: boolean;
  book_format?: BookFormat | null;
  narrator?: string | null;
  translator?: string | null;
  original_language?: string | null;
  country?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  audio_minutes?: number | null;
  shelf_location?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  recommended_by?: string | null;
  moods?: BookMood[];
  pace?: BookPace | null;
  content_warnings?: string | null;
  cover_url?: string | null;
  completions?: ReadCompletion[];
  copies?: BookCopy[];
  copy_count?: number;
  job_id: string | null;
};

type ReadingHistoryDeleteResponse = {
  deleted_id: number;
  id: number;
  target_status: ReadingHistoryDeleteTarget;
  updated_candidate_ids: number[];
  restored_candidates: RestoredCandidateSummary[];
  still_suppressed_by_other_read: boolean;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Reading history could not be saved.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Read entry could not be removed.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }

  const record = body as Record<string, unknown>;
  const timezone = normalizeIanaTimeZone(record.timezone);
  const hasRating = Object.prototype.hasOwnProperty.call(record, "rating");
  const hasReadAt = Object.prototype.hasOwnProperty.call(record, "read_at");
  const hasReview = Object.prototype.hasOwnProperty.call(record, "review");
  const hasReviewDimensions = Object.prototype.hasOwnProperty.call(
    record,
    "review_dimensions",
  );
  const hasExclude = Object.prototype.hasOwnProperty.call(
    record,
    "exclude_from_recommendations",
  );
  const hasFavorite = Object.prototype.hasOwnProperty.call(record, "is_favorite");
  const hasTags = Object.prototype.hasOwnProperty.call(record, "tags");
  const hasOwned = Object.prototype.hasOwnProperty.call(record, "owned");
  const hasBookFormat = Object.prototype.hasOwnProperty.call(
    record,
    "book_format",
  );
  const hasShelfLocation = Object.prototype.hasOwnProperty.call(
    record,
    "shelf_location",
  );
  const hasAcquisitionSource = Object.prototype.hasOwnProperty.call(
    record,
    "acquisition_source",
  );
  const hasAcquiredAt = Object.prototype.hasOwnProperty.call(
    record,
    "acquired_at",
  );
  const hasPurchasePrice = Object.prototype.hasOwnProperty.call(
    record,
    "purchase_price",
  );
  const hasCopyCondition = Object.prototype.hasOwnProperty.call(
    record,
    "copy_condition",
  );
  const hasInventoryStatus = Object.prototype.hasOwnProperty.call(
    record,
    "inventory_status",
  );
  const hasLastVerifiedAt = Object.prototype.hasOwnProperty.call(
    record,
    "last_verified_at",
  );
  const hasRecommendedBy = Object.prototype.hasOwnProperty.call(
    record,
    "recommended_by",
  );
  const hasContentWarnings = Object.prototype.hasOwnProperty.call(
    record,
    "content_warnings",
  );
  const hasNarrator = Object.prototype.hasOwnProperty.call(record, "narrator");
  const hasTranslator = Object.prototype.hasOwnProperty.call(
    record,
    "translator",
  );
  const hasOriginalLanguage = Object.prototype.hasOwnProperty.call(
    record,
    "original_language",
  );
  const hasCountry = Object.prototype.hasOwnProperty.call(record, "country");
  const hasPublisher = Object.prototype.hasOwnProperty.call(
    record,
    "publisher",
  );
  const hasImprint = Object.prototype.hasOwnProperty.call(record, "imprint");
  const hasAudioMinutes = Object.prototype.hasOwnProperty.call(
    record,
    "audio_minutes",
  );
  const hasMoods = Object.prototype.hasOwnProperty.call(record, "moods");
  const hasPace = Object.prototype.hasOwnProperty.call(record, "pace");
  const hasCoverUrl = Object.prototype.hasOwnProperty.call(record, "cover_url");
  if (
    !hasRating &&
    !hasReadAt &&
    !hasReview &&
    !hasReviewDimensions &&
    !hasExclude &&
    !hasFavorite &&
    !hasTags &&
    !hasOwned &&
    !hasBookFormat &&
    !hasShelfLocation &&
    !hasAcquisitionSource &&
    !hasAcquiredAt &&
    !hasPurchasePrice &&
    !hasCopyCondition &&
    !hasInventoryStatus &&
    !hasLastVerifiedAt &&
    !hasRecommendedBy &&
    !hasContentWarnings &&
    !hasNarrator &&
    !hasTranslator &&
    !hasOriginalLanguage &&
    !hasCountry &&
    !hasPublisher &&
    !hasImprint &&
    !hasAudioMinutes &&
    !hasMoods &&
    !hasPace &&
    !hasCoverUrl
  ) {
    return Response.json({ message: RATING_VALIDATION_MESSAGE }, { status: 400 });
  }

  const payload: {
    rating?: number | null;
    read_at?: string | null;
    review?: string;
    review_dimensions?: ReviewDimensions;
    exclude_from_recommendations?: boolean;
    is_favorite?: boolean;
    tags?: string[];
    owned?: boolean;
    book_format?: BookFormat | null;
    shelf_location?: string | null;
    acquisition_source?: string | null;
    acquired_at?: string | null;
    purchase_price?: string | null;
    copy_condition?: CopyCondition | null;
    inventory_status?: InventoryStatus | null;
    last_verified_at?: string | null;
    recommended_by?: string | null;
    content_warnings?: string | null;
    narrator?: string | null;
    translator?: string | null;
    original_language?: string | null;
    country?: string | null;
    publisher?: string | null;
    imprint?: string | null;
    audio_minutes?: number | null;
    moods?: BookMood[];
    pace?: BookPace | null;
    cover_url?: string | null;
    timezone?: string;
  } = {};
  if (hasRating) {
    const parsedRating = parseStarRating(record.rating);
    if (!parsedRating.ok) {
      return Response.json({ message: parsedRating.message }, { status: 400 });
    }
    payload.rating = parsedRating.value;
  }
  if (hasReadAt) {
    const parsedReadAt = parseReadAtUpdatePayload(record.read_at, timezone);
    if (!parsedReadAt.ok) {
      return Response.json({ message: parsedReadAt.message }, { status: 400 });
    }
    payload.read_at = parsedReadAt.value;
  }
  if (hasReview) {
    const parsedReview = parseReadReviewPayload(record.review);
    if (!parsedReview.ok) {
      return Response.json({ message: parsedReview.message }, { status: 400 });
    }
    payload.review = parsedReview.value;
  }
  if (hasReviewDimensions) {
    const parsedDimensions = parseReviewDimensionsPayload(
      record.review_dimensions,
    );
    if (!parsedDimensions.ok) {
      return Response.json(
        { message: parsedDimensions.message },
        { status: 400 },
      );
    }
    payload.review_dimensions = parsedDimensions.value;
  }
  if (hasExclude) {
    if (typeof record.exclude_from_recommendations !== "boolean") {
      return Response.json(
        { message: "exclude_from_recommendations must be a boolean." },
        { status: 400 },
      );
    }
    payload.exclude_from_recommendations = record.exclude_from_recommendations;
  }
  if (hasFavorite) {
    if (typeof record.is_favorite !== "boolean") {
      return Response.json(
        { message: "is_favorite must be a boolean." },
        { status: 400 },
      );
    }
    payload.is_favorite = record.is_favorite;
  }
  if (hasTags) {
    const parsedTags = parsePersonalTagsPayload(record.tags);
    if (!parsedTags.ok) {
      return Response.json({ message: parsedTags.message }, { status: 400 });
    }
    payload.tags = parsedTags.value;
  }
  if (hasOwned) {
    if (typeof record.owned !== "boolean") {
      return Response.json(
        { message: "owned must be a boolean." },
        { status: 400 },
      );
    }
    payload.owned = record.owned;
  }
  if (hasBookFormat) {
    const parsedFormat = parseBookFormatPayload(record.book_format);
    if (!parsedFormat.ok) {
      return Response.json({ message: parsedFormat.message }, { status: 400 });
    }
    payload.book_format = parsedFormat.value;
  }
  if (hasShelfLocation) {
    const parsedShelf = parseShelfLocationPayload(record.shelf_location);
    if (!parsedShelf.ok) {
      return Response.json({ message: parsedShelf.message }, { status: 400 });
    }
    payload.shelf_location = parsedShelf.value;
  }
  if (hasAcquisitionSource) {
    const parsedSource = parseAcquisitionSourcePayload(
      record.acquisition_source,
    );
    if (!parsedSource.ok) {
      return Response.json({ message: parsedSource.message }, { status: 400 });
    }
    payload.acquisition_source = parsedSource.value;
  }
  if (hasAcquiredAt) {
    const parsedAcquiredAt = parseAcquiredAtPayload(record.acquired_at);
    if (!parsedAcquiredAt.ok) {
      return Response.json(
        { message: parsedAcquiredAt.message },
        { status: 400 },
      );
    }
    payload.acquired_at = parsedAcquiredAt.value;
  }
  if (hasPurchasePrice) {
    const parsedPrice = parsePurchasePricePayload(record.purchase_price);
    if (!parsedPrice.ok) {
      return Response.json({ message: parsedPrice.message }, { status: 400 });
    }
    payload.purchase_price = parsedPrice.value;
  }
  if (hasCopyCondition) {
    const parsedCondition = parseCopyConditionPayload(record.copy_condition);
    if (!parsedCondition.ok) {
      return Response.json(
        { message: parsedCondition.message },
        { status: 400 },
      );
    }
    payload.copy_condition = parsedCondition.value;
  }
  if (hasInventoryStatus) {
    const parsedStatus = parseInventoryStatusPayload(record.inventory_status);
    if (!parsedStatus.ok) {
      return Response.json({ message: parsedStatus.message }, { status: 400 });
    }
    payload.inventory_status = parsedStatus.value;
  }
  if (hasLastVerifiedAt) {
    const parsedVerifiedAt = parseLastVerifiedAtPayload(
      record.last_verified_at,
    );
    if (!parsedVerifiedAt.ok) {
      return Response.json(
        { message: parsedVerifiedAt.message },
        { status: 400 },
      );
    }
    payload.last_verified_at = parsedVerifiedAt.value;
  }
  if (hasRecommendedBy) {
    const parsedRecommendedBy = parseRecommendedByPayload(
      record.recommended_by,
    );
    if (!parsedRecommendedBy.ok) {
      return Response.json(
        { message: parsedRecommendedBy.message },
        { status: 400 },
      );
    }
    payload.recommended_by = parsedRecommendedBy.value;
  }
  if (hasContentWarnings) {
    const parsedWarnings = parseContentWarningsPayload(record.content_warnings);
    if (!parsedWarnings.ok) {
      return Response.json({ message: parsedWarnings.message }, { status: 400 });
    }
    payload.content_warnings = parsedWarnings.value;
  }
  if (hasNarrator) {
    const parsedNarrator = parseContributorCreditPayload(
      record.narrator,
      "Narrator",
    );
    if (!parsedNarrator.ok) {
      return Response.json({ message: parsedNarrator.message }, { status: 400 });
    }
    payload.narrator = parsedNarrator.value;
  }
  if (hasTranslator) {
    const parsedTranslator = parseContributorCreditPayload(
      record.translator,
      "Translator",
    );
    if (!parsedTranslator.ok) {
      return Response.json(
        { message: parsedTranslator.message },
        { status: 400 },
      );
    }
    payload.translator = parsedTranslator.value;
  }
  if (hasOriginalLanguage) {
    const parsedOriginalLanguage = parseOriginalLanguagePayload(
      record.original_language,
    );
    if (!parsedOriginalLanguage.ok) {
      return Response.json(
        { message: parsedOriginalLanguage.message },
        { status: 400 },
      );
    }
    payload.original_language = parsedOriginalLanguage.value;
  }
  if (hasCountry) {
    const parsedCountry = parseCountryPayload(record.country);
    if (!parsedCountry.ok) {
      return Response.json(
        { message: parsedCountry.message },
        { status: 400 },
      );
    }
    payload.country = parsedCountry.value;
  }
  if (hasPublisher) {
    const parsedPublisher = parsePublisherPayload(record.publisher);
    if (!parsedPublisher.ok) {
      return Response.json(
        { message: parsedPublisher.message },
        { status: 400 },
      );
    }
    payload.publisher = parsedPublisher.value;
  }
  if (hasImprint) {
    const parsedImprint = parseImprintPayload(record.imprint);
    if (!parsedImprint.ok) {
      return Response.json(
        { message: parsedImprint.message },
        { status: 400 },
      );
    }
    payload.imprint = parsedImprint.value;
  }
  if (hasAudioMinutes) {
    const parsedAudioMinutes = parseAudioMinutesPayload(record.audio_minutes);
    if (!parsedAudioMinutes.ok) {
      return Response.json(
        { message: parsedAudioMinutes.message },
        { status: 400 },
      );
    }
    payload.audio_minutes = parsedAudioMinutes.value;
  }
  if (hasMoods) {
    const parsedMoods = parseMoodsPayload(record.moods);
    if (!parsedMoods.ok) {
      return Response.json({ message: parsedMoods.message }, { status: 400 });
    }
    payload.moods = parsedMoods.value;
  }
  if (hasPace) {
    const parsedPace = parsePacePayload(record.pace);
    if (!parsedPace.ok) {
      return Response.json({ message: parsedPace.message }, { status: 400 });
    }
    payload.pace = parsedPace.value;
  }
  if (hasCoverUrl) {
    const parsedCoverUrl = parseCoverUrlPayload(record.cover_url);
    if (!parsedCoverUrl.ok) {
      return Response.json({ message: parsedCoverUrl.message }, { status: 400 });
    }
    payload.cover_url = parsedCoverUrl.value;
  }
  if (timezone) payload.timezone = timezone;

  try {
    const updated = await engine<ReadingHistoryRatingResponse>(
      `/api/reading-history/${parsedId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    const { job_id = null, ...rawItem } = updated;
    const item =
      "copies" in rawItem
        ? (() => {
            const copies = normalizeBookCopies(rawItem.copies);
            return {
              ...rawItem,
              copies,
              copy_count: copies.length,
            };
          })()
        : rawItem;
    return Response.json({ item, job_id });
  } catch (error) {
    return Response.json({ message: updateErrorMessage(error) }, { status: engineStatus(error) });
  }
};

export const PATCH = PUT;

export const DELETE: RequestHandler = async ({ params, request, url }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  const queryTargetRaw = url.searchParams.get("target_status");
  let queryTarget: ReadingHistoryDeleteTarget | undefined;
  if (queryTargetRaw !== null) {
    const parsedQueryTarget = parseReadingHistoryDeleteTarget(queryTargetRaw);
    if (!parsedQueryTarget.ok) {
      return Response.json({ message: parsedQueryTarget.message }, { status: 400 });
    }
    queryTarget = parsedQueryTarget.value;
  }

  let bodyTarget: ReadingHistoryDeleteTarget | undefined;
  let rawBodyText = "";
  try {
    rawBodyText = await request.text();
  } catch {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }
  if (rawBodyText.trim().length > 0) {
    let parsedBody: unknown;
    try {
      parsedBody = JSON.parse(rawBodyText);
    } catch {
      return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
    }
    if (!parsedBody || typeof parsedBody !== "object" || Array.isArray(parsedBody)) {
      return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
    }
    const record = parsedBody as Record<string, unknown>;
    if (Object.prototype.hasOwnProperty.call(record, "target_status")) {
      const parsedBodyTarget = parseReadingHistoryDeleteTarget(record.target_status);
      if (!parsedBodyTarget.ok) {
        return Response.json({ message: parsedBodyTarget.message }, { status: 400 });
      }
      bodyTarget = parsedBodyTarget.value;
    }
  }

  if (queryTarget !== undefined && bodyTarget !== undefined && queryTarget !== bodyTarget) {
    return Response.json(
      { message: "Conflicting target_status values in query and request body." },
      { status: 400 },
    );
  }

  const targetStatus: ReadingHistoryDeleteTarget = queryTarget ?? bodyTarget ?? "discover";

  try {
    const deleted = await engine<ReadingHistoryDeleteResponse>(
      `/api/reading-history/${parsedId.value}`,
      {
        method: "DELETE",
        body: JSON.stringify({ target_status: targetStatus }),
      },
    );
    return Response.json({
      deleted_id: deleted.deleted_id,
      id: deleted.id,
      target_status: deleted.target_status,
      updated_candidate_ids: deleted.updated_candidate_ids ?? [],
      restored_candidates: deleted.restored_candidates ?? [],
      still_suppressed_by_other_read: Boolean(deleted.still_suppressed_by_other_read),
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json({ message: deleteErrorMessage(error) }, { status: engineStatus(error) });
  }
};
