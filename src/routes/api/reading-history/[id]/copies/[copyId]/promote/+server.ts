import type { RequestHandler } from "./$types";
import {
  normalizeBookCopies,
  normalizeBookCopy,
  type BookCopy,
  type BookCopySyncSummary,
} from "#lib/book-copies.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadCopyPromoteResponse = BookCopySyncSummary & {
  id: number;
  copy: BookCopy;
  copies: BookCopy[];
  copy_count: number;
  job_id: string | null;
};

const promoteErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book copy could not be promoted to primary.";

export const POST: RequestHandler = async ({ params }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedCopyId = parseReadingHistoryId(params.copyId);
  if (!parsedCopyId.ok) {
    return Response.json({ message: parsedCopyId.message }, { status: 400 });
  }

  try {
    const promoted = await engine<ReadCopyPromoteResponse>(
      `/api/reading-history/${parsedReadId.value}/copies/${parsedCopyId.value}/promote`,
      {
        method: "POST",
      },
    );
    const copies = normalizeBookCopies(promoted.copies);
    return Response.json({
      ...promoted,
      id: promoted.id ?? parsedReadId.value,
      copy: normalizeBookCopy(promoted.copy),
      copies,
      copy_count: copies.length,
      job_id: promoted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: promoteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
