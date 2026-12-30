import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { QuoteImportPreviewResponse } from "#lib/components/reader/types.js";

const MAX_QUOTE_IMPORT_BYTES = 10_000_000;
const MAX_QUOTE_IMPORT_FILES = 2;
const QUOTE_IMPORT_LIMIT_MESSAGE =
  "Highlights file is larger than 10 MB.";
const QUOTE_IMPORT_FORMATS_MESSAGE =
  "Upload a Kindle My Clippings.txt, Readwise CSV, Kobo (.sqlite, .db, .txt, .json), Apple Books (AEAnnotation + BKLibrary .sqlite), or KOReader (.json, .md) file.";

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
            : QUOTE_IMPORT_FORMATS_MESSAGE,
      },
      { status },
    );
  }

  const uploadedFiles = [
    ...incoming.getAll("file"),
    ...incoming.getAll("files"),
  ].filter((entry): entry is File => entry instanceof File);

  if (uploadedFiles.length === 0 || uploadedFiles.some((f) => f.size === 0)) {
    return Response.json(
      {
        message: QUOTE_IMPORT_FORMATS_MESSAGE,
      },
      { status: 400 },
    );
  }
  if (uploadedFiles.length > MAX_QUOTE_IMPORT_FILES) {
    return Response.json(
      {
        message:
          "Select at most two files (for example, paired Apple Books AEAnnotation and BKLibrary SQLite files).",
      },
      { status: 400 },
    );
  }
  const totalBytes = uploadedFiles.reduce((sum, f) => sum + f.size, 0);
  if (totalBytes > MAX_QUOTE_IMPORT_BYTES) {
    return Response.json(
      { message: QUOTE_IMPORT_LIMIT_MESSAGE },
      { status: 413 },
    );
  }

  const body = new FormData();
  if (uploadedFiles.length === 1) {
    body.set("file", uploadedFiles[0], uploadedFiles[0].name);
  } else {
    for (const file of uploadedFiles) {
      body.append("files", file, file.name);
    }
  }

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
