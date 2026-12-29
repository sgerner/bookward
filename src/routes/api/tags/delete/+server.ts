import type { RequestHandler } from "./$types";
import {
  normalizePersonalTagSummaries,
  parseSinglePersonalTagPayload,
  type TagDeleteResult,
} from "#lib/personal-tags.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Personal tag could not be deleted.";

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
  const parsedTag = parseSinglePersonalTagPayload(
    record.tag,
    "Tag is required.",
  );
  if (!parsedTag.ok) {
    return Response.json({ message: parsedTag.message }, { status: 400 });
  }

  try {
    const result = await engine<TagDeleteResult>("/api/tags/delete", {
      method: "POST",
      body: JSON.stringify({ tag: parsedTag.value }),
    });
    return Response.json({
      tag: result.tag ?? parsedTag.value,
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
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
