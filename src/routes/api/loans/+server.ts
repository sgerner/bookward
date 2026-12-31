import type { RequestHandler } from "./$types";
import {
  MAX_LOAN_COUNTERPARTY_LENGTH,
  normalizeLoanLedgerResponse,
  parseLoanDirectionFilter,
  parseLoanStatusFilter,
  parseOverdueOnlyQuery,
  type LoanLedgerResponse,
} from "#lib/book-loans.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const loansErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Book loans could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();

  const statusParam = url.searchParams.get("status");
  if (statusParam !== null && statusParam.trim() !== "") {
    const parsedStatus = parseLoanStatusFilter(statusParam);
    if (!parsedStatus.ok) {
      return Response.json({ message: parsedStatus.message }, { status: 400 });
    }
    params.set("status", parsedStatus.value);
  }

  const directionParam = url.searchParams.get("direction");
  if (directionParam !== null && directionParam.trim() !== "") {
    const parsedDirection = parseLoanDirectionFilter(directionParam);
    if (!parsedDirection.ok) {
      return Response.json(
        { message: parsedDirection.message },
        { status: 400 },
      );
    }
    if (parsedDirection.value !== null) {
      params.set("direction", parsedDirection.value);
    }
  }

  const counterpartyParam = url.searchParams.get("counterparty");
  if (counterpartyParam !== null && counterpartyParam.trim() !== "") {
    const cleaned = counterpartyParam.trim();
    if (cleaned.length > MAX_LOAN_COUNTERPARTY_LENGTH) {
      return Response.json(
        {
          message: `counterparty must be ${MAX_LOAN_COUNTERPARTY_LENGTH} characters or fewer.`,
        },
        { status: 400 },
      );
    }
    params.set("counterparty", cleaned);
  }

  const overdueOnlyParam = url.searchParams.get("overdue_only");
  if (overdueOnlyParam !== null && overdueOnlyParam.trim() !== "") {
    const parsedOverdue = parseOverdueOnlyQuery(overdueOnlyParam);
    if (!parsedOverdue.ok) {
      return Response.json(
        { message: parsedOverdue.message },
        { status: 400 },
      );
    }
    if (parsedOverdue.value) {
      params.set("overdue_only", "true");
    }
  }

  const queryString = params.toString();
  const path = queryString ? `/api/loans?${queryString}` : "/api/loans";

  try {
    const result = await engine<LoanLedgerResponse>(path);
    return Response.json(normalizeLoanLedgerResponse(result));
  } catch (error) {
    return Response.json(
      { message: loansErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
