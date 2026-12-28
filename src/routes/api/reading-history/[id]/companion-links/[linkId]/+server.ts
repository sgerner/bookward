import type { RequestHandler } from "./$types";
import {
  normalizeBookCompanionLink,
  normalizeBookCompanionLinks,
  parseBookCompanionLinkPatchPayload,
  type BookCompanionLink,
} from "#lib/book-companion-links.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadCompanionLinkUpdateResponse = {
  id: number;
  companion_link: BookCompanionLink;
  companion_links: BookCompanionLink[];
  job_id: string | null;
};

type ReadCompanionLinkDeleteResponse = {
  id: number;
  deleted_id: number;
  companion_links: BookCompanionLink[];
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Companion link could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Companion link could not be deleted.";

export const PATCH: RequestHandler = async ({ params, request }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedLinkId = parseReadingHistoryId(params.linkId);
  if (!parsedLinkId.ok) {
    return Response.json({ message: parsedLinkId.message }, { status: 400 });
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

  const parsedPayload = parseBookCompanionLinkPatchPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const updated = await engine<ReadCompanionLinkUpdateResponse>(
      `/api/reading-history/${parsedReadId.value}/companion-links/${parsedLinkId.value}`,
      {
        method: "PATCH",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id ?? parsedReadId.value,
      companion_link: normalizeBookCompanionLink(updated.companion_link),
      companion_links: normalizeBookCompanionLinks(updated.companion_links),
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedLinkId = parseReadingHistoryId(params.linkId);
  if (!parsedLinkId.ok) {
    return Response.json({ message: parsedLinkId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<ReadCompanionLinkDeleteResponse>(
      `/api/reading-history/${parsedReadId.value}/companion-links/${parsedLinkId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: deleted.id ?? parsedReadId.value,
      deleted_id: deleted.deleted_id ?? parsedLinkId.value,
      companion_links: normalizeBookCompanionLinks(deleted.companion_links),
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
