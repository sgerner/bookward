import type { RequestHandler } from "./$types";
import {
  normalizeBookCompanionLink,
  normalizeBookCompanionLinks,
  parseBookCompanionLinkPayload,
  type BookCompanionLink,
} from "#lib/book-companion-links.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateCompanionLinksListResponse = {
  id: number;
  companion_links: BookCompanionLink[];
  status?: string;
};

type CandidateCompanionLinkCreateResponse = {
  id: number;
  companion_link: BookCompanionLink;
  companion_links: BookCompanionLink[];
  status?: string;
  job_id: string | null;
};

const listErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Companion links could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Companion link could not be saved.";

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const result = await engine<CandidateCompanionLinksListResponse>(
      `/api/recommendations/${parsedId.value}/companion-links`,
    );
    return Response.json({
      id: result.id ?? parsedId.value,
      companion_links: normalizeBookCompanionLinks(result.companion_links),
      ...(result.status ? { status: result.status } : {}),
    });
  } catch (error) {
    return Response.json(
      { message: listErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const POST: RequestHandler = async ({ params, request }) => {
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

  const parsedPayload = parseBookCompanionLinkPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const created = await engine<CandidateCompanionLinkCreateResponse>(
      `/api/recommendations/${parsedId.value}/companion-links`,
      {
        method: "POST",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: created.id ?? parsedId.value,
      companion_link: normalizeBookCompanionLink(created.companion_link),
      companion_links: normalizeBookCompanionLinks(created.companion_links),
      ...(created.status ? { status: created.status } : {}),
      job_id: created.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
