import type { RequestHandler } from "./$types";
import type { LinkableBookOption } from "#lib/book-relationships.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export const GET: RequestHandler = async () => {
  try {
    return Response.json(
      await engine<{ books: LinkableBookOption[] }>("/api/relationships/books"),
    );
  } catch (error) {
    return Response.json(
      {
        message:
          error instanceof Error ? error.message : "Books could not be loaded.",
      },
      { status: engineStatus(error) },
    );
  }
};
