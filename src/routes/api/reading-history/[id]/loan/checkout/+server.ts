import type { RequestHandler } from "./$types";
import {
  normalizeBookLoan,
  parseBookHoldCheckoutPayload,
  type BookLoan,
} from "#lib/book-loans.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadHoldCheckoutResponse = {
  id: number;
  active_loan: BookLoan | null;
  job_id: string | null;
};

const checkoutErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Library hold could not be checked out.";

export const POST: RequestHandler = async ({ params, request }) => {
  const parsedId = parseReadingHistoryId(params.id);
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
    const updated = await engine<ReadHoldCheckoutResponse>(
      `/api/reading-history/${parsedId.value}/loan/checkout`,
      {
        method: "POST",
        ...(hasPayload ? { body: JSON.stringify(parsedPayload.value) } : {}),
      },
    );
    return Response.json({
      id: updated.id,
      active_loan: normalizeBookLoan(updated.active_loan),
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: checkoutErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
