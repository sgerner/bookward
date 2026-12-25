import type { RequestHandler } from "./$types";
import {
  normalizeBookComponent,
  normalizeBookComponents,
  parseBookComponentPayload,
  type BookComponent,
} from "#lib/book-components.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type CandidateComponentUpdateResponse = {
  id: number;
  component: BookComponent;
  components: BookComponent[];
  status?: string;
  job_id: string | null;
};

type CandidateComponentDeleteResponse = {
  id: number;
  deleted_id: number;
  components: BookComponent[];
  status?: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book component could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book component could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json(
      { message: parsedCandidateId.message },
      { status: 400 },
    );
  }
  const parsedComponentId = parseReadingHistoryId(params.componentId);
  if (!parsedComponentId.ok) {
    return Response.json(
      { message: parsedComponentId.message },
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

  const parsedPayload = parseBookComponentPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const updated = await engine<CandidateComponentUpdateResponse>(
      `/api/recommendations/${parsedCandidateId.value}/components/${parsedComponentId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id ?? parsedCandidateId.value,
      component: normalizeBookComponent(updated.component),
      components: normalizeBookComponents(updated.components),
      status: updated.status ?? "",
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
  const parsedCandidateId = parseReadingHistoryId(params.id);
  if (!parsedCandidateId.ok) {
    return Response.json(
      { message: parsedCandidateId.message },
      { status: 400 },
    );
  }
  const parsedComponentId = parseReadingHistoryId(params.componentId);
  if (!parsedComponentId.ok) {
    return Response.json(
      { message: parsedComponentId.message },
      { status: 400 },
    );
  }

  try {
    const deleted = await engine<CandidateComponentDeleteResponse>(
      `/api/recommendations/${parsedCandidateId.value}/components/${parsedComponentId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: deleted.id ?? parsedCandidateId.value,
      deleted_id: deleted.deleted_id ?? parsedComponentId.value,
      components: normalizeBookComponents(deleted.components),
      status: deleted.status ?? "",
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
