import type { RequestHandler } from "./$types";
import {
  normalizeBookComponent,
  normalizeBookComponents,
  parseBookComponentPayload,
  type BookComponent,
} from "#lib/book-components.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadComponentUpdateResponse = {
  id: number;
  component: BookComponent;
  components: BookComponent[];
  job_id: string | null;
};

type ReadComponentDeleteResponse = {
  id: number;
  deleted_id: number;
  components: BookComponent[];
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
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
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
    const updated = await engine<ReadComponentUpdateResponse>(
      `/api/reading-history/${parsedReadId.value}/components/${parsedComponentId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: updated.id ?? parsedReadId.value,
      component: normalizeBookComponent(updated.component),
      components: normalizeBookComponents(updated.components),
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
  const parsedComponentId = parseReadingHistoryId(params.componentId);
  if (!parsedComponentId.ok) {
    return Response.json(
      { message: parsedComponentId.message },
      { status: 400 },
    );
  }

  try {
    const deleted = await engine<ReadComponentDeleteResponse>(
      `/api/reading-history/${parsedReadId.value}/components/${parsedComponentId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      id: deleted.id ?? parsedReadId.value,
      deleted_id: deleted.deleted_id ?? parsedComponentId.value,
      components: normalizeBookComponents(deleted.components),
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
