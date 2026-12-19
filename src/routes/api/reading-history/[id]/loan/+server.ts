import type { RequestHandler } from "./$types";
import {
  normalizeBookLoan,
  parseBookLoanPayload,
  type BookLoan,
} from "#lib/book-loans.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadLoanResponse = {
  id: number;
  active_loan: BookLoan | null;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book loan could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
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

  const parsedPayload = parseBookLoanPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const updated = await engine<ReadLoanResponse>(
      `/api/reading-history/${parsedId.value}/loan`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id,
      active_loan: normalizeBookLoan(updated.active_loan),
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
