import type { RequestHandler } from "./$types";
import {
  MAX_OPENLIBRARY_AVAILABILITY_BATCH,
  type OpenLibraryAvailabilityResponse,
} from "#lib/openlibrary-availability.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const availabilityErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Open Library availability could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const singleIsbn = (url.searchParams.get("isbn") ?? "").trim();
  const rawBatch = (url.searchParams.get("isbns") ?? "").trim();

  const collected: string[] = [];
  if (singleIsbn) {
    collected.push(singleIsbn);
  }
  if (rawBatch) {
    for (const entry of rawBatch.split(",")) {
      const cleaned = entry.trim();
      if (cleaned) collected.push(cleaned);
      if (collected.length >= MAX_OPENLIBRARY_AVAILABILITY_BATCH) break;
    }
  }

  if (collected.length === 0) {
    return Response.json({ items: {}, truncated: false });
  }

  const params = new URLSearchParams();
  if (collected.length === 1) {
    params.set("isbn", collected[0]);
  } else {
    params.set(
      "isbns",
      collected.slice(0, MAX_OPENLIBRARY_AVAILABILITY_BATCH).join(","),
    );
  }

  try {
    const payload = await engine<OpenLibraryAvailabilityResponse>(
      `/api/books/openlibrary-availability?${params.toString()}`,
    );
    return Response.json({
      items:
        payload && typeof payload.items === "object" && payload.items !== null
          ? payload.items
          : {},
      truncated: Boolean(payload?.truncated),
    });
  } catch (error) {
    return Response.json(
      { message: availabilityErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
