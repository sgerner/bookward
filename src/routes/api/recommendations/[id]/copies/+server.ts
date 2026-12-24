import type { RequestHandler } from "./$types";
import {
  normalizeBookCopies,
  normalizeBookCopy,
  parseBookCopyPayload,
  type BookCopy,
  type BookCopySyncSummary,
} from "#lib/book-copies.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateCopiesListResponse = {
  id: number;
  copies: BookCopy[];
  copy_count: number;
  status?: string;
};

type CandidateCopyCreateResponse = BookCopySyncSummary & {
  id: number;
  copy: BookCopy;
  copies: BookCopy[];
  copy_count: number;
  job_id: string | null;
};

const listErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book copies could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book copy could not be saved.";

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const result = await engine<CandidateCopiesListResponse>(
      `/api/recommendations/${parsedId.value}/copies`,
    );
    const copies = normalizeBookCopies(result.copies);
    return Response.json({
      id: result.id ?? parsedId.value,
      copies,
      copy_count: copies.length,
      ...(result.status ? { status: result.status } : {}),
    });
  } catch (error) {
    return Response.json(
      { message: listErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const POST: RequestHandler = async ({ params, request }) => {
  const parsedId = parseReadingHistoryId(params.id);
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

  const parsedPayload = parseBookCopyPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const created = await engine<CandidateCopyCreateResponse>(
      `/api/recommendations/${parsedId.value}/copies`,
      {
        method: "POST",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    const copies = normalizeBookCopies(created.copies);
    return Response.json({
      ...created,
      id: created.id ?? parsedId.value,
      copy: normalizeBookCopy(created.copy),
      copies,
      copy_count: copies.length,
      job_id: created.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
