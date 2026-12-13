import type { RequestHandler } from "./$types";
import { engine, engineStatus } from "#lib/server/engine.js";
import { z } from "zod";

export type ShelfItem = {
  id: number;
  shelf: "did-not-finish" | "currently-reading" | "to-read";
  source: string;
  source_label: string;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  openlibrary_work_id?: string | null;
  added_at?: string | null;
  updated_at?: string | null;
};

const querySchema = z.object({
  shelf: z.enum(["did-not-finish", "currently-reading", "to-read"]).optional(),
});

const RESPONSE_HEADERS = {
  "cache-control": "private, no-store",
} as const;

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Imported shelf items could not be loaded.";

export const GET: RequestHandler = async ({ url }) => {
  const parsed = querySchema.safeParse(Object.fromEntries(url.searchParams));
  if (!parsed.success) {
    return Response.json(
      { message: "Choose a valid shelf filter." },
      { status: 400, headers: RESPONSE_HEADERS },
    );
  }
  const params = new URLSearchParams();
  if (parsed.data.shelf) {
    params.set("shelf", parsed.data.shelf);
  }
  const query = params.toString();
  const path = query ? `/api/shelves?${query}` : "/api/shelves";
  try {
    const items = await engine<ShelfItem[]>(path);
    return Response.json({ items }, { headers: RESPONSE_HEADERS });
  } catch (error) {
    return Response.json(
      { message: errorMessage(error) },
      { status: engineStatus(error), headers: RESPONSE_HEADERS },
    );
  }
};
