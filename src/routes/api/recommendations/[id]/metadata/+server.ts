import type { RequestHandler } from "./$types";
import {
  normalizeBookFormat,
  parseBookFormatPayload,
  type BookFormat,
} from "#lib/book-format.js";
import {
  normalizeContributorCredit,
  parseContributorCreditPayload,
} from "#lib/reading-history-metadata.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateMetadataResponse = {
  id: number;
  owned: boolean;
  book_format: BookFormat | null;
  narrator?: string | null;
  translator?: string | null;
  status: string;
  job_id: string | null;
};

const METADATA_VALIDATION_MESSAGE =
  "Provide owned (boolean), book_format ('print', 'ebook', 'audiobook', or null), narrator, and/or translator.";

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
  if (!hasOwned && !hasBookFormat && !hasNarrator && !hasTranslator) {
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

  try {
    const updated = await engine<CandidateMetadataResponse>(
      `/api/recommendations/${parsedId.value}/metadata`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    return Response.json({
      id: updated.id,
      owned: Boolean(updated.owned),
      book_format: normalizeBookFormat(updated.book_format),
      narrator: normalizeContributorCredit(updated.narrator),
      translator: normalizeContributorCredit(updated.translator),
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
