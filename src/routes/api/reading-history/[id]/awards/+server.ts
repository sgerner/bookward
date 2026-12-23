import type { RequestHandler } from "./$types";
import {
  normalizeBookAward,
  normalizeBookAwards,
  parseBookAwardPayload,
  type BookAward,
} from "#lib/book-awards.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadAwardsListResponse = {
  id: number;
  awards: BookAward[];
};

type ReadAwardCreateResponse = {
  id: number;
  award: BookAward;
  awards: BookAward[];
  job_id: string | null;
};

const listErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book awards could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book award could not be saved.";

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const result = await engine<ReadAwardsListResponse>(
      `/api/reading-history/${parsedId.value}/awards`,
    );
    return Response.json({
      id: result.id ?? parsedId.value,
      awards: normalizeBookAwards(result.awards),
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

  const parsedPayload = parseBookAwardPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const created = await engine<ReadAwardCreateResponse>(
      `/api/reading-history/${parsedId.value}/awards`,
      {
        method: "POST",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: created.id ?? parsedId.value,
      award: normalizeBookAward(created.award),
      awards: normalizeBookAwards(created.awards),
      job_id: created.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
