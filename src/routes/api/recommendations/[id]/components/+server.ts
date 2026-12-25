import type { RequestHandler } from "./$types";
import {
  normalizeBookComponent,
  normalizeBookComponents,
  parseBookComponentPayload,
  type BookComponent,
} from "#lib/book-components.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateComponentsListResponse = {
  id: number;
  components: BookComponent[];
  status?: string;
};

type CandidateComponentCreateResponse = {
  id: number;
  component: BookComponent;
  components: BookComponent[];
  status?: string;
  job_id: string | null;
};

const listErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book contents could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book component could not be saved.";

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const result = await engine<CandidateComponentsListResponse>(
      `/api/recommendations/${parsedId.value}/components`,
    );
    return Response.json({
      id: result.id ?? parsedId.value,
      components: normalizeBookComponents(result.components),
      status: result.status ?? "",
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

  const parsedPayload = parseBookComponentPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const created = await engine<CandidateComponentCreateResponse>(
      `/api/recommendations/${parsedId.value}/components`,
      {
        method: "POST",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: created.id ?? parsedId.value,
      component: normalizeBookComponent(created.component),
      components: normalizeBookComponents(created.components),
      status: created.status ?? "",
      job_id: created.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
