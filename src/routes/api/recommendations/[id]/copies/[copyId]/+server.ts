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

type CandidateCopyUpdateResponse = BookCopySyncSummary & {
  id: number;
  copy: BookCopy;
  copies: BookCopy[];
  copy_count: number;
  job_id: string | null;
};

type CandidateCopyDeleteResponse = BookCopySyncSummary & {
  id: number;
  deleted_id: number;
  copies: BookCopy[];
  copy_count: number;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book copy could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book copy could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json({ message: parsedCandidateId.message }, { status: 400 });
  }
  const parsedCopyId = parseReadingHistoryId(params.copyId);
  if (!parsedCopyId.ok) {
    return Response.json({ message: parsedCopyId.message }, { status: 400 });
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
    const updated = await engine<CandidateCopyUpdateResponse>(
      `/api/recommendations/${parsedCandidateId.value}/copies/${parsedCopyId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    const copies = normalizeBookCopies(updated.copies);
    return Response.json({
      ...updated,
      id: updated.id ?? parsedCandidateId.value,
      copy: normalizeBookCopy(updated.copy),
      copies,
      copy_count: copies.length,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json({ message: parsedCandidateId.message }, { status: 400 });
  }
  const parsedCopyId = parseReadingHistoryId(params.copyId);
  if (!parsedCopyId.ok) {
    return Response.json({ message: parsedCopyId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<CandidateCopyDeleteResponse>(
      `/api/recommendations/${parsedCandidateId.value}/copies/${parsedCopyId.value}`,
      {
        method: "DELETE",
      },
    );
    const copies = normalizeBookCopies(deleted.copies);
    return Response.json({
      ...deleted,
      id: deleted.id ?? parsedCandidateId.value,
      deleted_id: deleted.deleted_id ?? parsedCopyId.value,
      copies,
      copy_count: copies.length,
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
