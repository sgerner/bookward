import type { RequestHandler } from "./$types";
import { parsePositiveRouteId } from "#lib/book-relationships.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const errorMessage = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedId = parsePositiveRouteId(params.id, "Relationship ID");
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }
  try {
    const deleted = await engine<{ deleted: boolean; id: number }>(
      `/api/relationships/${parsedId.value}`,
      { method: "DELETE" },
    );
    return Response.json(deleted);
  } catch (error) {
    return Response.json(
      {
        message: errorMessage(
          error,
          "Book relationship could not be deleted.",
        ),
      },
      { status: engineStatus(error) },
    );
  }
};
