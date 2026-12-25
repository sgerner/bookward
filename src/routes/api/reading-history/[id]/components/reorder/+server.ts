import type { RequestHandler } from "./$types";
import {
  normalizeBookComponents,
  parseBookComponentReorderPayload,
  type BookComponent,
} from "#lib/book-components.js";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadComponentsReorderResponse = {
  id: number;
  components: BookComponent[];
  job_id: string | null;
};

const reorderErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Book contents could not be reordered.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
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

  const parsedPayload = parseBookComponentReorderPayload(body);
  if (!parsedPayload.ok) {
    return Response.json({ message: parsedPayload.message }, { status: 400 });
  }

  try {
    const result = await engine<ReadComponentsReorderResponse>(
      `/api/reading-history/${parsedReadId.value}/components/reorder`,
      {
        method: "PUT",
        body: JSON.stringify(parsedPayload.value),
      },
    );
    return Response.json({
      id: result.id ?? parsedReadId.value,
      components: normalizeBookComponents(result.components),
      job_id: result.job_id ?? null,
    });
  } catch (error) {
    return Response.json(
      { message: reorderErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
