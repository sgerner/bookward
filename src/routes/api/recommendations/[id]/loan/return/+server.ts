import type { RequestHandler } from "./$types";
import { normalizeBookLoan, type BookLoan } from "#lib/book-loans.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateLoanReturnResponse = {
  id: number;
  active_loan: null;
  returned_loan: BookLoan | null;
  status: string;
  job_id: string | null;
};

const returnErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book loan could not be marked returned.";

export const POST: RequestHandler = async ({ params }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const updated = await engine<CandidateLoanReturnResponse>(
      `/api/recommendations/${parsedId.value}/loan/return`,
      {
        method: "POST",
      },
    );
    return Response.json({
      id: updated.id,
      active_loan: null,
      returned_loan: normalizeBookLoan(updated.returned_loan),
      status: updated.status,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: returnErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
