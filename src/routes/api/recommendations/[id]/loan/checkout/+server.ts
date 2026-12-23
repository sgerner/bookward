import type { RequestHandler } from "./$types";
import {
  normalizeBookLoan,
  parseBookHoldCheckoutPayload,
  type BookLoan,
} from "#lib/book-loans.js";
import { parseCandidateId } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateHoldCheckoutResponse = {
  id: number;
  active_loan: BookLoan | null;
  status: string;
  job_id: string | null;
};

const checkoutErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Library hold could not be checked out.";

export const POST: RequestHandler = async ({ params, request }) => {
  const parsedId = parseCandidateId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  let body: unknown = undefined;
  const rawText = await request.text();
  if (rawText.trim()) {
    try {
      body = JSON.parse(rawText);
    } catch {
      return Response.json(
        { message: "Send a valid JSON request body." },
        { status: 400 },
      );
    }
  }

  const parsedPayload = parseBookHoldCheckoutPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const hasPayload = Object.keys(parsedPayload.value).length > 0;
    const updated = await engine<CandidateHoldCheckoutResponse>(
      `/api/recommendations/${parsedId.value}/loan/checkout`,
      {
        method: "POST",
        ...(hasPayload ? { body: JSON.stringify(parsedPayload.value) } : {}),
      },
    );
    return Response.json({
      id: updated.id,
      active_loan: normalizeBookLoan(updated.active_loan),
      status: updated.status,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: checkoutErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
