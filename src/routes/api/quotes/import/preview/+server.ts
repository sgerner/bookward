import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { QuoteImportPreviewResponse } from "#lib/components/reader/types.js";

const MAX_QUOTE_IMPORT_BYTES = 10_000_000;
const QUOTE_IMPORT_LIMIT_MESSAGE =
  "Highlights file is larger than 10 MB.";

const previewErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Highlights file could not be previewed.";

export const POST: RequestHandler = async ({ request }) => {
  let incoming: FormData;
  try {
    incoming = await request.formData();
  } catch (error) {
    const status =
      typeof error === "object" &&
      error !== null &&
      "status" in error &&
      (error as { status?: unknown }).status === 413
        ? 413
        : 400;
    return Response.json(
      {
        message:
          status === 413
            ? QUOTE_IMPORT_LIMIT_MESSAGE
            : "Upload a Kindle My Clippings.txt, Readwise CSV, or Kobo (.sqlite, .db, .txt, .json) file.",
      },
      { status },
    );
  }

  const file = incoming.get("file");
  if (!(file instanceof File) || file.size === 0) {
    return Response.json(
      {
        message:
          "Choose a Kindle My Clippings.txt, Readwise CSV, or Kobo (.sqlite, .db, .txt, .json) file.",
      },
      { status: 400 },
    );
  }
  if (file.size > MAX_QUOTE_IMPORT_BYTES) {
    return Response.json(
      { message: QUOTE_IMPORT_LIMIT_MESSAGE },
      { status: 413 },
    );
  }

  const body = new FormData();
  body.set("file", file, file.name);

  try {
    const result = await engine<QuoteImportPreviewResponse>(
      "/api/quotes/import/preview",
      { method: "POST", body, signal: request.signal },
      120_000,
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: previewErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
