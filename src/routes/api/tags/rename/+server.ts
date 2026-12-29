import type { RequestHandler } from "./$types";
import {
  normalizePersonalTagSummaries,
  parseSinglePersonalTagPayload,
  type TagRenameResult,
} from "#lib/personal-tags.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const renameErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Personal tag could not be renamed.";

export const POST: RequestHandler = async ({ request }) => {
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
  const parsedFrom = parseSinglePersonalTagPayload(
    record.from_tag,
    "Source tag is required.",
  );
  if (!parsedFrom.ok) {
    return Response.json({ message: parsedFrom.message }, { status: 400 });
  }

  const parsedTo = parseSinglePersonalTagPayload(
    record.to_tag,
    "New tag name is required.",
  );
  if (!parsedTo.ok) {
    return Response.json({ message: parsedTo.message }, { status: 400 });
  }

  if (parsedFrom.value === parsedTo.value) {
    return Response.json(
      { message: "New tag name must be different from the current tag." },
      { status: 400 },
    );
  }

  try {
    const result = await engine<TagRenameResult>("/api/tags/rename", {
      method: "POST",
      body: JSON.stringify({
        from_tag: parsedFrom.value,
        to_tag: parsedTo.value,
      }),
    });
    return Response.json({
      from_tag: result.from_tag ?? parsedFrom.value,
      to_tag: result.to_tag ?? parsedTo.value,
      merged: Boolean(result.merged),
      updated_reads: Number(result.updated_reads ?? 0),
      updated_candidates: Number(result.updated_candidates ?? 0),
      updated_shortlist: Number(result.updated_shortlist ?? 0),
      updated_presets: Number(result.updated_presets ?? 0),
      updated_smart_lists: Number(result.updated_smart_lists ?? 0),
      saved_filter_presets: Array.isArray(result.saved_filter_presets)
        ? result.saved_filter_presets
        : [],
      tags: normalizePersonalTagSummaries(result.tags),
    });
  } catch (error) {
    return Response.json(
      { message: renameErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
