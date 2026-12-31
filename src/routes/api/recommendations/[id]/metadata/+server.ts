import type { RequestHandler } from "./$types";
import {
  normalizeAudioMinutes,
  parseAudioMinutesPayload,
} from "#lib/audio-duration.js";
import {
  normalizeBookCopies,
  type BookCopy,
} from "#lib/book-copies.js";
import {
  normalizeBookFormat,
  parseBookFormatPayload,
  type BookFormat,
} from "#lib/book-format.js";
import {
  normalizeAcquiredAt,
  normalizeAcquisitionSource,
  normalizeCopyCondition,
  normalizeInventoryStatus,
  normalizeLastVerifiedAt,
  normalizePurchasePrice,
  normalizeRecommendedBy,
  normalizeShelfLocation,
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
import {
  normalizeContributorCredit,
  parseContributorCreditPayload,
} from "#lib/reading-history-metadata.js";
import {
  normalizeCountry,
  normalizeOriginalLanguage,
  parseCountryPayload,
  parseOriginalLanguagePayload,
} from "#lib/world-coverage.js";
import {
  normalizeImprint,
  normalizePublisher,
  parseImprintPayload,
  parsePublisherPayload,
} from "#lib/publisher-metadata.js";
import {
  normalizeMoods,
  normalizePace,
  parseMoodsPayload,
  parsePacePayload,
  type BookMood,
  type BookPace,
} from "#lib/mood-pace.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { parseCoverUrlPayload } from "#lib/cover-url.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateMetadataResponse = {
  id: number;
  owned: boolean;
  book_format: BookFormat | null;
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
  copies?: BookCopy[];
  copy_count?: number;
  cover_url?: string | null;
  status: string;
  job_id: string | null;
};

const METADATA_VALIDATION_MESSAGE =
  "Provide at least one metadata field (owned, book_format, moods, pace, narrator, translator, original_language, country, publisher, imprint, audio_minutes, shelf_location, acquisition_source, acquired_at, purchase_price, copy_condition, inventory_status, last_verified_at, recommended_by, or cover_url).";

const updateErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book metadata could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const hasOwned = Object.prototype.hasOwnProperty.call(record, "owned");
  const hasBookFormat = Object.prototype.hasOwnProperty.call(
    record,
    "book_format",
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
  const hasMoods = Object.prototype.hasOwnProperty.call(record, "moods");
  const hasPace = Object.prototype.hasOwnProperty.call(record, "pace");
  const hasCoverUrl = Object.prototype.hasOwnProperty.call(record, "cover_url");
  if (
    !hasOwned &&
    !hasBookFormat &&
    !hasNarrator &&
    !hasTranslator &&
    !hasOriginalLanguage &&
    !hasCountry &&
    !hasPublisher &&
    !hasImprint &&
    !hasAudioMinutes &&
    !hasShelfLocation &&
    !hasAcquisitionSource &&
    !hasAcquiredAt &&
    !hasPurchasePrice &&
    !hasCopyCondition &&
    !hasInventoryStatus &&
    !hasLastVerifiedAt &&
    !hasRecommendedBy &&
    !hasMoods &&
    !hasPace &&
    !hasCoverUrl
  ) {
    return Response.json(
      { message: METADATA_VALIDATION_MESSAGE },
      { status: 400 },
    );
  }

  const payload: {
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
    cover_url?: string | null;
  } = {};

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
    const parsedRecommendedBy = parseRecommendedByPayload(record.recommended_by);
    if (!parsedRecommendedBy.ok) {
      return Response.json(
        { message: parsedRecommendedBy.message },
        { status: 400 },
      );
    }
    payload.recommended_by = parsedRecommendedBy.value;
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

  try {
    const updated = await engine<CandidateMetadataResponse>(
      `/api/recommendations/${parsedId.value}/metadata`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    const copies = normalizeBookCopies(updated.copies);
    return Response.json({
      id: updated.id,
      owned: Boolean(updated.owned),
      book_format: normalizeBookFormat(updated.book_format),
      narrator: normalizeContributorCredit(updated.narrator),
      translator: normalizeContributorCredit(updated.translator),
      original_language: normalizeOriginalLanguage(updated.original_language),
      country: normalizeCountry(updated.country),
      publisher: normalizePublisher(updated.publisher),
      imprint: normalizeImprint(updated.imprint),
      audio_minutes: normalizeAudioMinutes(updated.audio_minutes),
      shelf_location: normalizeShelfLocation(updated.shelf_location),
      acquisition_source: normalizeAcquisitionSource(updated.acquisition_source),
      acquired_at: normalizeAcquiredAt(updated.acquired_at),
      purchase_price: normalizePurchasePrice(updated.purchase_price),
      copy_condition: normalizeCopyCondition(updated.copy_condition),
      inventory_status: normalizeInventoryStatus(updated.inventory_status),
      last_verified_at: normalizeLastVerifiedAt(updated.last_verified_at),
      recommended_by: normalizeRecommendedBy(updated.recommended_by),
      moods: normalizeMoods(updated.moods),
      pace: normalizePace(updated.pace),
      copies,
      copy_count: copies.length,
      ...(Object.prototype.hasOwnProperty.call(updated, "cover_url")
        ? { cover_url: updated.cover_url ?? null }
        : {}),
      status: updated.status,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const PATCH = PUT;
