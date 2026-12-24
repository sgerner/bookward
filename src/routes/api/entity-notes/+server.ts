import type { RequestHandler } from "./$types";
import {
  parseEntityNote,
  parseEntityNoteType,
  type EntityNoteType,
} from "#lib/reading-history-quotes.js";
import { engine, engineStatus } from "#lib/server/engine.js";

export type EntityNoteRecord = {
  entity_type: EntityNoteType;
  entity_key: string;
  display_name: string;
  note: string;
  updated_at: string | null;
};

const loadErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Notes could not be loaded.";

const saveErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Note could not be saved.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Note could not be cleared.";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();
  const rawType = url.searchParams.get("entity_type");
  const rawKey = url.searchParams.get("entity_key");

  if (rawType !== null && rawType.trim() !== "") {
    const parsedType = parseEntityNoteType(rawType);
    if (!parsedType.ok) {
      return Response.json({ message: parsedType.message }, { status: 400 });
    }
    params.set("entity_type", parsedType.value);
  }
  if (rawKey !== null && rawKey.trim() !== "") {
    if (!params.has("entity_type")) {
      return Response.json(
        { message: "entity_type is required when entity_key is provided." },
        { status: 400 },
      );
    }
    params.set("entity_key", rawKey.trim());
  }

  const qs = params.toString();
  const path = qs ? `/api/entity-notes?${qs}` : "/api/entity-notes";

  try {
    const result = await engine<Record<string, unknown>>(path);
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: loadErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const PUT: RequestHandler = async ({ request }) => {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const parsedType = parseEntityNoteType(record.entity_type);
  if (!parsedType.ok) {
    return Response.json({ message: parsedType.message }, { status: 400 });
  }

  const rawKey = typeof record.entity_key === "string" ? record.entity_key.trim() : "";
  const rawDisplay =
    typeof record.display_name === "string" ? record.display_name.trim() : "";
  if (!rawKey && !rawDisplay) {
    return Response.json({ message: "Entity key is required." }, { status: 400 });
  }

  const parsedNote = parseEntityNote(record.note);
  if (!parsedNote.ok) {
    return Response.json({ message: parsedNote.message }, { status: 400 });
  }

  try {
    const saved = await engine<EntityNoteRecord>("/api/entity-notes", {
      method: "PUT",
      body: JSON.stringify({
        entity_type: parsedType.value,
        entity_key: rawKey || rawDisplay,
        display_name: rawDisplay,
        note: parsedNote.value,
      }),
    });
    return Response.json(saved);
  } catch (error) {
    return Response.json(
      { message: saveErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ url }) => {
  const parsedType = parseEntityNoteType(url.searchParams.get("entity_type"));
  if (!parsedType.ok) {
    return Response.json({ message: parsedType.message }, { status: 400 });
  }
  const rawKey = url.searchParams.get("entity_key")?.trim() ?? "";
  if (!rawKey) {
    return Response.json({ message: "Entity key is required." }, { status: 400 });
  }

  const params = new URLSearchParams({
    entity_type: parsedType.value,
    entity_key: rawKey,
  });

  try {
    const cleared = await engine<EntityNoteRecord & { deleted: boolean }>(
      `/api/entity-notes?${params.toString()}`,
      { method: "DELETE" },
    );
    return Response.json(cleared);
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
