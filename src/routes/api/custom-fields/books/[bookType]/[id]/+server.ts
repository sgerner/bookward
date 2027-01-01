import type { RequestHandler } from "./$types";
import { normalizeCustomFieldValues } from "#lib/custom-fields.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type BookCustomFieldsResponse = {
  book_type?: string;
  book_id?: number;
  values?: unknown;
};

function parseBookType(raw: string): "candidate" | "read" | null {
  const normalized = raw.trim().toLowerCase();
  if (normalized === "candidate" || normalized === "read") {
    return normalized;
  }
  return null;
}

function parseBookId(raw: string): number | null {
  if (!/^\d+$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export const GET: RequestHandler = async ({ params }) => {
  const bookType = parseBookType(params.bookType);
  const bookId = parseBookId(params.id);
  if (!bookType || bookId === null) {
    return Response.json(
      { message: "Invalid book target for custom fields." },
      { status: 400 },
    );
  }
  try {
    const result = await engine<BookCustomFieldsResponse>(
      `/api/custom-fields/books/${bookType}/${bookId}`,
    );
    return Response.json({
      book_type: bookType,
      book_id: bookId,
      values: normalizeCustomFieldValues(result?.values),
    });
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error
            ? error.message
            : "Book custom fields could not be loaded.",
      },
      { status: engineStatus(error) },
    );
  }
};

export const PUT: RequestHandler = async ({ params, request }) => {
  const bookType = parseBookType(params.bookType);
  const bookId = parseBookId(params.id);
  if (!bookType || bookId === null) {
    return Response.json(
      { message: "Invalid book target for custom fields." },
      { status: 400 },
    );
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
  if (
    !record.values ||
    typeof record.values !== "object" ||
    Array.isArray(record.values)
  ) {
    return Response.json(
      { message: "values must be an object mapping custom field slugs to values." },
      { status: 422 },
    );
  }
  try {
    const result = await engine<BookCustomFieldsResponse>(
      `/api/custom-fields/books/${bookType}/${bookId}`,
      {
        method: "PUT",
        body: JSON.stringify({ values: record.values }),
      },
    );
    return Response.json({
      book_type: bookType,
      book_id: bookId,
      values: normalizeCustomFieldValues(result?.values),
    });
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error
            ? error.message
            : "Book custom fields could not be saved.",
      },
      { status: engineStatus(error) },
    );
  }
};
